import queue
import threading
import time

from camera import LatestFrameCamera
from detector import is_oversized_person
from risk import assess_camera, expanded_excavator_boxes
from scheduler import InferenceScheduler


class VisionPipeline:
    def __init__(self, config, state, detector, camera_factory=LatestFrameCamera):
        self.config, self.state, self.detector = config, state, detector
        self.stop_event = threading.Event()
        self.processing_stop = threading.Event()
        self.cameras = {c['id']: camera_factory(c, config['observation']['stale_seconds']) for c in config['cameras']}
        self.state.cameras = self.cameras
        self.scheduler = InferenceScheduler(self.cameras, config.get('scheduler', {}),
                                            config['observation']['stale_seconds'])
        self.state.scheduler = self.scheduler
        self.work_lock = threading.Lock()
        self.result_queues = {cid: queue.Queue(maxsize=1) for cid in self.cameras}
        self.camera_threads = {}
        self.seen = {cid: 0 for cid in self.cameras}
        self.attempted = {cid: 0 for cid in self.cameras}
        self.completed = {cid: 0 for cid in self.cameras}
        self.errors = {cid: 0 for cid in self.cameras}
        self.health_cache = {}
        self.thread = None
        self.measurement_start_ns = None
        self.measurement_end_ns = None
        self.health_thread = None
        self.health_probe = None
        self.heartbeat_error = None

    def _heartbeat_update(self, method, *args):
        if self.health_probe is not None:
            try:
                getattr(self.health_probe, method)(*args)
            except Exception as exc:
                # Observability must not change successful inference/risk processing.
                self.heartbeat_error = str(exc)

    def start(self):
        if self.measurement_start_ns is not None:
            raise RuntimeError('Pipeline has already been started')
        self.measurement_start_ns = time.monotonic_ns()
        self.state.started_ns = self.measurement_start_ns
        for camera in self.cameras.values():
            camera.start()
        self.camera_threads = {cid: threading.Thread(target=self._camera_loop, args=(cid,),
                               name='process-' + cid, daemon=True) for cid in self.cameras}
        for worker in self.camera_threads.values():
            worker.start()
        self.thread = threading.Thread(target=self._run, name='scheduled-yolo-worker', daemon=True)
        self.health_thread = threading.Thread(target=self._health_loop, name='observation-health', daemon=True)
        self.thread.start()
        self.health_thread.start()

    def _health_loop(self):
        while not self.stop_event.wait(0.1):
            self.state.refresh_risk()
            for cid, row in self.state.observation_health().items():
                signature = (row['health'], row['valid'], row['error'])
                if self.health_cache.get(cid) != signature:
                    self.health_cache[cid] = signature
                    self.state.event('observation_changed', camera_id=cid, health=row['health'],
                                     valid=row['valid'], error=row['error'])

    def _latest(self, cid):
        latest = self.cameras[cid].latest(self.seen[cid])
        if latest is None:
            return None
        if not 0 <= time.monotonic_ns() - latest[2] <= self.config['observation']['stale_seconds'] * 1e9:
            self.seen[cid] = latest[1]
            return None
        return latest

    def _choose(self, candidates):
        if not candidates:
            return None
        now = time.monotonic_ns()
        ready = {cid: {'frame_seq': value[1], 'capture_ns': value[2]} for cid, value in candidates.items()}
        return self.scheduler.choose(ready, self.state.scheduling_observations(now), now)

    def process_one(self, cid):
        if self.thread is not None and self.thread.is_alive():
            raise RuntimeError('The scheduled worker owns model inference')
        latest = self._latest(cid)
        if latest is None:
            return False
        ticket = self._choose({cid: latest})
        if ticket is None:
            return False
        previous = self.seen[cid]
        self.seen[cid] = latest[1]
        result = self._infer(cid, latest, previous, ticket)
        if result is not None:
            self._process_result(cid, latest[0], result, ticket)
        return True

    def _infer(self, cid, latest, previous, ticket):
        frame, seq, stamp = latest
        with self.work_lock:
            self.attempted[cid] += 1
        self.scheduler.started(cid)
        try:
            try:
                result = self.detector.detect(frame)
            except Exception as exc:
                self._heartbeat_update('mark_inference_fault', cid, exc)
                raise
            self._heartbeat_update('mark_inference_complete', cid, seq, result)
            now = time.monotonic_ns()
            with self.state.lock:
                other_times = [r['capture_ns'] for key, r in self.state.results.items()
                               if key != cid and not r.get('error') and
                               (now-r['capture_ns'])/1e9 <= self.config['observation']['stale_seconds'] and
                               self.cameras[key].health(now)['health'] == 'OBSERVING']
            skew = abs(stamp-other_times[0])/1e6 if other_times else None
            result.update(ticket)
            result.update(camera_id=cid, frame_seq=seq, capture_ns=stamp, result_ns=now,
                scheduler_wait_ms=(result['inference_start_ns']-ticket['scheduled_ns'])/1e6,
                queue_age_ms=(result['inference_start_ns']-stamp)/1e6,
                capture_to_result_ms=(now-stamp)/1e6,
                camera_skew_ms=skew,
                result_stale=int((now-stamp)/1e9 > self.config['observation']['stale_seconds']),
                skipped_capture_frames=max(0, seq-previous-1), detections_count=len(result['detections']),
                zone_ms=None, homography_ms=None, risk_ms=None)
            return result
        except Exception as exc:
            self._failed(cid, seq, stamp, ticket, exc)
            return None

    def _process_result(self, cid, frame, result, ticket):
        try:
            started = time.monotonic_ns()
            result['camera_processing_wait_ms'] = (started - result['result_ns']) / 1e6
            for detection in result['detections']:
                if is_oversized_person(detection, (frame.shape[1], frame.shape[0]),
                                       self.config['risk'].get('max_person_height_ratio', .33),
                                       self.config['risk'].get('max_person_area_ratio', .025)):
                    detection['risk_ignored'] = True
            boxes = expanded_excavator_boxes(result['detections'], (frame.shape[1], frame.shape[0]),
                                             self.config['risk'].get('excavator_box_offset_px', 23.))
            ground = self.state.calibrations.project(cid, result['detections'], result['frame_seq'],
                result['capture_ns'], (frame.shape[1], frame.shape[0]), danger_boxes=boxes)
            result['homography_ms'] = (time.monotonic_ns()-started)/1e6
            started_risk = time.monotonic_ns()
            assessment = assess_camera(ground, boxes)
            result.update(ground=ground, risk_assessment=assessment,
                zone_ms=(time.monotonic_ns()-started_risk)/1e6,
                camera_risk=assessment['state'], person_count=len(assessment['persons']),
                danger_person_count=sum(p['state']=='DANGER' for p in assessment['persons']))
            decision = self.state.publish(cid, frame, result)
            with self.state.lock:
                if decision is not None:
                    result.update(decision_ns=decision['decision_ns'], site_ms=decision['site_ms'],
                        risk_ms=result['homography_ms']+result['zone_ms']+decision['site_ms'],
                        capture_to_decision_ms=(decision['decision_ns']-result['capture_ns'])/1e6,
                        site_state=decision['site_state'],
                        final_risk=decision['risk'], hazard_latched=int(decision['hazard_latched']),
                        risk_episode_id=decision['episode_id'], risk_revision=decision['revision'],
                        decision_stale=int(decision['decision_ns'] - result['capture_ns'] >
                                           self.config['observation']['stale_seconds'] * 1e9))
                finished = decision['decision_ns'] if decision is not None else time.monotonic_ns()
                result.update(self.scheduler.finished(ticket, finished, True,
                              published=result['publication_status'] == 'PUBLISHED'))
            with self.work_lock:
                self.completed[cid] += 1
            self.state.recorder.submit('timing', result)
        except Exception as exc:
            self._failed(cid, result['frame_seq'], result['capture_ns'], ticket, exc)

    def _failed(self, cid, seq, stamp, ticket, error):
        with self.work_lock:
            self.errors[cid] += 1
        completion = self.scheduler.finished(ticket, time.monotonic_ns(), False)
        with self.state.lock:
            current = self.state.results.get(cid)
            if current is None or current['frame_seq'] <= seq:
                self.state.results[cid] = {'camera_id': cid, 'frame_seq': seq, 'capture_ns': stamp,
                                          'result_ns': time.monotonic_ns(), 'error': str(error)}
                self.state.frame_observations.pop(cid, None)
        self.state.refresh_risk()
        self.state.event('inference_failed', camera_id=cid, frame_seq=seq, error=str(error),
                         scheduling={**ticket, **completion})

    def _camera_loop(self, cid):
        jobs = self.result_queues[cid]
        while not self.processing_stop.is_set() or not jobs.empty():
            try:
                frame, result, ticket, accepted = jobs.get(timeout=.05)
            except queue.Empty:
                continue
            try:
                accepted.set()
                self._process_result(cid, frame, result, ticket)
            finally:
                jobs.task_done()

    def _run(self):
        with self.state.lock:
            self.state.inference_alive = True
        try:
            while not self.stop_event.is_set():
                if any(not worker.is_alive() for worker in self.camera_threads.values()):
                    raise RuntimeError('Camera processing worker stopped unexpectedly')
                available = [cid for cid in self.cameras if not self.result_queues[cid].full()]
                candidates = {cid: value for cid in available if (value := self._latest(cid)) is not None}
                ticket = self._choose(candidates)
                if ticket is None:
                    self.stop_event.wait(.002)
                    continue
                cid = ticket['camera_id']
                latest = candidates[cid]
                previous = self.seen[cid]
                self.seen[cid] = latest[1]
                result = self._infer(cid, latest, previous, ticket)
                if result is not None and not self.processing_stop.is_set():
                    accepted = threading.Event()
                    self.result_queues[cid].put_nowait((latest[0], result, ticket, accepted))
                    # Give the receiver a bounded handoff before evaluating its next slot.
                    accepted.wait(.002)
                elif result is not None:
                    self.scheduler.finished(ticket, time.monotonic_ns(), False)
        except Exception as exc:
            with self.state.lock:
                self.state.pipeline_error = str(exc)
            self.state.event('pipeline_failed', error=str(exc))
        finally:
            with self.state.lock:
                self.state.inference_alive = False

    def stop(self):
        self.stop_event.set()
        for camera in self.cameras.values():
            camera.stop_event.set()
        if self.thread:
            self.thread.join(timeout=10)
        self.processing_stop.set()
        for worker in self.camera_threads.values():
            worker.join(timeout=3)
        for camera in self.cameras.values():
            camera.stop()
        if self.health_thread:
            self.health_thread.join(timeout=2)
        self.measurement_end_ns = time.monotonic_ns()
        with self.state.changed:
            self.state.running = False
            self.state.changed.notify_all()
        self.state.refresh_risk()

    def final_metadata(self):
        elapsed = ((self.measurement_end_ns or time.monotonic_ns()) - self.measurement_start_ns)/1e9
        workers = [*(cam.thread for cam in self.cameras.values()), self.thread, self.health_thread,
                   *self.camera_threads.values()]
        with self.work_lock:
            return {
                'measurement_start_ns': self.measurement_start_ns, 'measurement_duration_s': elapsed,
                'final_cameras': {cid: cam.health(self.measurement_end_ns) for cid, cam in self.cameras.items()},
                'inference_attempted': dict(self.attempted), 'inference_completed': dict(self.completed),
                'inference_errors': dict(self.errors), 'scheduler': self.scheduler.snapshot(),
                'workers_stopped': not any(worker and worker.is_alive() for worker in workers),
            }
