import csv
from datetime import datetime
import json
from pathlib import Path
import queue
import statistics
import threading
import time
import uuid
from zoneinfo import ZoneInfo

KST = ZoneInfo('Asia/Seoul')
TIMING_FIELDS = [
    'camera_id', 'frame_seq', 'capture_ns', 'inference_start_ns', 'inference_end_ns', 'result_ns',
    'preprocess_ms', 'inference_ms', 'postprocess_ms', 'predict_call_ms', 'extract_ms', 'detector_ms',
    'queue_age_ms', 'capture_to_result_ms', 'zone_ms', 'homography_ms', 'risk_ms',
    'camera_skew_ms', 'result_stale', 'detections_count', 'skipped_capture_frames',
    'decision_ns','site_ms','capture_to_decision_ms','camera_risk','site_state','final_risk',
    'hazard_latched','risk_episode_id','risk_revision','person_count','danger_person_count','risk_details_json',
    'ground_details_json',
    'input_shape_json', 'input_dtype',
    'scheduler_mode', 'scheduler_reason', 'scheduler_priority_reason', 'scheduler_weight',
    'scheduled_ns', 'scheduler_deadline_ns', 'scheduler_deadline_missed', 'scheduler_wait_ms',
    'dispatch_gap_ms', 'completion_gap_ms', 'camera_processing_wait_ms', 'publication_status', 'decision_stale',
]
RESOURCE_FIELDS = [
    'timestamp_ns', 'cpu_system_percent', 'cpu_process_percent', 'ram_used_bytes', 'ram_total_bytes',
    'process_rss_bytes', 'gpu_percent', 'gpu_allocator_bytes', 'temperatures_json', 'power_json',
    'tegrastats_age_ms', 'tegrastats_raw',
]


def wall_time():
    return datetime.now(KST).isoformat(timespec='milliseconds')


def write_json(path, value):
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    temporary.replace(path)


def distribution(values):
    values = sorted(values)
    if not values:
        return {'count': 0, 'mean': None, 'p50': None, 'p95': None}

    def percentile(fraction):
        position = (len(values) - 1) * fraction
        low = int(position)
        high = min(low + 1, len(values) - 1)
        return values[low] + (values[high] - values[low]) * (position - low)

    return {'count': len(values), 'mean': statistics.fmean(values),
            'p50': percentile(0.5), 'p95': percentile(0.95)}


def summarize_run(directory):
    directory = Path(directory)
    metadata = json.loads((directory / 'metadata.json').read_text())
    metrics = {key: [] for key in ['preprocess_ms', 'inference_ms', 'postprocess_ms', 'detector_ms',
                                  'queue_age_ms', 'capture_to_result_ms', 'camera_skew_ms',
                                  'zone_ms','site_ms','risk_ms','capture_to_decision_ms',
                                  'homography_ms',
                                  'scheduler_wait_ms', 'camera_processing_wait_ms', 'dispatch_gap_ms', 'completion_gap_ms']}
    cameras = {}
    camera_timings = {}
    scheduler_modes = {}
    risk_counts={}
    stale_count = 0
    with (directory / 'timing.csv').open(newline='') as stream:
        for row in csv.DictReader(stream):
            camera = cameras.setdefault(row['camera_id'], {'processed_frames': 0, 'skipped_capture_frames': 0})
            camera['processed_frames'] += 1
            camera['skipped_capture_frames'] += int(row['skipped_capture_frames'] or 0)
            stale_count += int(row['result_stale'] or 0)
            local = camera_timings.setdefault(row['camera_id'], {key: [] for key in [
                'inference_ms', 'capture_to_decision_ms', 'dispatch_gap_ms', 'completion_gap_ms']})
            for key in local:
                if row.get(key, '') != '':
                    local[key].append(float(row[key]))
            camera['scheduler_deadline_misses'] = camera.get('scheduler_deadline_misses', 0) + int(row.get('scheduler_deadline_missed') or 0)
            mode = row.get('scheduler_mode')
            if mode:
                counts = scheduler_modes.setdefault(mode, {})
                counts[row['camera_id']] = counts.get(row['camera_id'], 0) + 1
            for key in metrics:
                if row.get(key,'') != '':
                    metrics[key].append(float(row[key]))
            if row.get('final_risk'):
                risk_counts[row['final_risk']]=risk_counts.get(row['final_risk'],0)+1
    elapsed = metadata.get('measurement_duration_s')
    for cid, counts in cameras.items():
        counts['inference_fps'] = counts['processed_frames'] / elapsed if elapsed else None
    for cid, health in metadata.get('final_cameras', {}).items():
        counts = cameras.setdefault(cid, {'processed_frames': 0, 'skipped_capture_frames': 0, 'inference_fps': 0.0 if elapsed else None})
        counts.update(captured_frames=health['capture_count'], capture_errors=health['capture_errors'],
                      capture_fps=health['capture_count']/elapsed if elapsed else None, actual=health['actual'])
    resources = {key: [] for key in ['cpu_system_percent', 'cpu_process_percent', 'ram_used_bytes',
                                    'process_rss_bytes', 'gpu_percent', 'gpu_allocator_bytes']}
    with (directory / 'resources.csv').open(newline='') as stream:
        for row in csv.DictReader(stream):
            for key in resources:
                if row.get(key, '') != '':
                    resources[key].append(float(row[key]))
    total = sum(c['processed_frames'] for c in cameras.values())
    for cid, counts in cameras.items():
        counts['recorded_execution_share'] = counts['processed_frames'] / total if total else None
        counts['timing_ms'] = {key: distribution(values) for key, values in camera_timings.get(cid, {}).items()}
        gaps = camera_timings.get(cid, {}).get('completion_gap_ms', [])
        counts['max_completion_gap_ms'] = max(gaps) if gaps else None
    return {
        'run_id': metadata['run_id'], 'project': 'SAYFE', 'mode': metadata['mode'],
        'scenario': metadata.get('scenario'), 'measurement_duration_s': elapsed,
        'processed_frames_recorded': total, 'total_inference_fps_recorded': total/elapsed if elapsed else None,
        'cameras': cameras, 'timing_ms': {k: distribution(v) for k, v in metrics.items()},
        'resources': {k: distribution(v) for k, v in resources.items()},
        'stale_results_recorded': stale_count,
        'risk_states_recorded':risk_counts,'risk_implemented':metadata.get('risk_implemented',False),
        'final_risk_state':metadata.get('final_risk_state'),
        'scheduler': metadata.get('scheduler'), 'scheduler_mode_counts': scheduler_modes,
        'recording': metadata.get('recording'), 'run_status': metadata.get('run_status', 'in_progress'),
        'measurement_limits': [
            '시작 시 모델 워밍업은 제외; 캡처 열기 대기는 포함',
            'capture_ns는 노출 시각이 아닌 OpenCV read 반환 시각',
            '프레임별 detector_ms는 전처리·추론·후처리·검출 추출을 포함',
            '추론 FPS 분자는 저장된 고유 결과 수; 기록 손실이 있으면 불완전한 값',
            '카메라 시각 차이는 비동기 최신 결과 간 소프트웨어 시각 차이',
            '굴착기 확장 박스 판정 지연은 활성화된 실행에서만 측정; 위험 정확도·실제 제어·방송 지연은 미측정',
            'GPU allocator 값은 TensorRT 전체 메모리가 아니며 엔진 모드에서는 미수집',
            '스케줄러 갱신 예산은 목표이며 FPS 보장이 아님; 단일 모델 실행은 선점 불가',
        ],
        'unmeasured': {k: None for k in ['person_precision', 'person_recall', 'false_alarm_rate', 'missed_danger_rate', 'risk_latency_ms',
            'control_applied_latency_ms', 'auracast_receiver_latency_ms']},
    }


class RunRecorder:
    def __init__(self, root, mode, metadata, queue_size=4096):
        self.mode = mode
        self.run_id = datetime.now(KST).strftime('%Y%m%dT%H%M%S%z') + '_' + uuid.uuid4().hex[:8]
        self.directory = Path(root) / self.run_id
        self.metadata = {**metadata, 'run_id': self.run_id, 'mode': mode, 'started_at_kst': wall_time()}
        self.queue = queue.Queue(maxsize=queue_size)
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.dropped = 0
        self.written = 0
        self.failures = 0
        self.last_error = None
        self.thread = None
        self.files = {}
        self.writers = {}
        self.closed = False
        try:
            self.directory.mkdir(parents=True, exist_ok=False)
            write_json(self.directory / 'metadata.json', self.metadata)
            for name, fields in [('timing', TIMING_FIELDS), ('resources', RESOURCE_FIELDS)]:
                stream = (self.directory / (name + '.csv')).open('w', newline='', encoding='utf-8')
                self.files[name] = stream
                writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
                writer.writeheader()
                stream.flush()
                self.writers[name] = writer
            self.files['events'] = (self.directory / 'events.jsonl').open('w', encoding='utf-8')
            self.thread = threading.Thread(target=self._run, name='record-writer', daemon=True)
            self.thread.start()
        except Exception as exc:
            self._fail(exc)
            for stream in self.files.values():
                stream.close()

    def _fail(self, exc):
        with self.lock:
            self.failures += 1
            self.last_error = f'{type(exc).__name__}: {exc}'

    def submit(self, kind, value):
        if self.closed or not self.thread or not self.thread.is_alive():
            with self.lock:
                self.dropped += 1
            return False
        try:
            self.queue.put_nowait((kind, dict(value)))
            return True
        except queue.Full:
            with self.lock:
                self.dropped += 1
            return False

    def event(self, kind, **fields):
        value = {'record_id':uuid.uuid4().hex,'event_id': uuid.uuid4().hex, 'kind': kind, 'time_kst': wall_time(),
                 'timestamp_ns': time.monotonic_ns(), **fields}
        self.submit('events', value)
        return value

    def _write_item(self, kind, value):
        if kind == 'events':
            self.files[kind].write(json.dumps(value, ensure_ascii=False, allow_nan=False) + '\n')
        else:
            self.writers[kind].writerow(value)

    def _run(self):
        last_flush = time.monotonic()
        try:
            while not self.stop_event.is_set() or not self.queue.empty():
                try:
                    kind, value = self.queue.get(timeout=0.1)
                except queue.Empty:
                    kind = None
                if kind:
                    try:
                        self._write_item(kind, value)
                        with self.lock:
                            self.written += 1
                    except Exception as exc:
                        self._fail(exc)
                    finally:
                        self.queue.task_done()
                if time.monotonic() - last_flush >= 1:
                    for stream in self.files.values():
                        try:
                            stream.flush()
                        except Exception as exc:
                            self._fail(exc)
                    last_flush = time.monotonic()
        finally:
            for stream in self.files.values():
                try:
                    stream.close()
                except Exception as exc:
                    self._fail(exc)

    def health(self):
        with self.lock:
            return {'directory': str(self.directory), 'dropped': self.dropped, 'written': self.written,
                    'failures': self.failures, 'last_error': self.last_error,
                    'degraded': bool(self.failures or self.dropped), 'queue_size': self.queue.qsize()}

    def close(self, **metadata):
        self.closed = True
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)
            if self.thread.is_alive():
                self._fail(RuntimeError('기록 스레드 종료 대기 초과; 요약 미생성'))
                return None
        self.metadata.update(metadata, ended_at_kst=wall_time(), recording=self.health())
        try:
            write_json(self.directory / 'metadata.json', self.metadata)
            summary = summarize_run(self.directory)
            write_json(self.directory / 'summary.json', summary)
            return summary
        except Exception as exc:
            self._fail(exc)
            return None


class ResourceMonitor:
    def __init__(self, recorder, interval=1.0):
        self.recorder = recorder
        self.interval = interval
        self.stop_event = threading.Event()
        self.process = None
        self.thread = None
        self.reader = None
        self.latest = None
        self.lock = threading.Lock()

    def start(self):
        self.thread = threading.Thread(target=self._run, name='resource-monitor', daemon=True)
        self.thread.start()

    def _read(self):
        for line in self.process.stdout:
            with self.lock:
                self.latest = (time.monotonic_ns(), line.strip())

    def _run(self):
        import re
        import subprocess
        try:
            import psutil
            own = psutil.Process()
            psutil.cpu_percent()
            own.cpu_percent()
            try:
                self.process = subprocess.Popen(['tegrastats', '--interval', str(int(self.interval * 1000))],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                self.reader = threading.Thread(target=self._read, name='tegrastats-reader', daemon=True)
                self.reader.start()
            except OSError as exc:
                self.recorder.event('resource_source_unavailable', source='tegrastats', error=str(exc))
            while not self.stop_event.wait(self.interval):
                now = time.monotonic_ns()
                with self.lock:
                    latest = self.latest
                age = (now-latest[0])/1e6 if latest else None
                raw = latest[1] if latest and age < max(2500, self.interval*2500) else ''
                gpu = re.search(r'GR3D_FREQ\s+(\d+)%', raw)
                memory = psutil.virtual_memory()
                self.recorder.submit('resources', {
                    'timestamp_ns': now, 'cpu_system_percent': psutil.cpu_percent(),
                    'cpu_process_percent': own.cpu_percent(), 'ram_used_bytes': memory.used,
                    'ram_total_bytes': memory.total, 'process_rss_bytes': own.memory_info().rss,
                    'gpu_percent': int(gpu.group(1)) if gpu else None, 'gpu_allocator_bytes': None,
                    'temperatures_json': json.dumps(dict(re.findall(r'([\w-]+)@(-?[\d.]+)C', raw))),
                    'power_json': json.dumps({m[0]: {'current_mw': int(m[1]), 'average_mw': int(m[2])}
                        for m in re.findall(r'([\w]+)\s+(\d+)mW/(\d+)mW', raw)}),
                    'tegrastats_age_ms': age, 'tegrastats_raw': raw,
                })
        except Exception as exc:
            self.recorder.event('resource_monitor_failed', error=str(exc))
        finally:
            if self.process:
                self.process.terminate()  # 이 모니터가 생성한 프로세스만 종료
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=2)
                if self.reader:
                    self.reader.join(timeout=2)
                self.process.stdout.close()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)
