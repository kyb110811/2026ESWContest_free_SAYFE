"""Dual-camera tracked-person excavator danger monitoring."""
import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import json
import math
from pathlib import Path
import re
import signal
import sys
import threading
import time

from camera import check_sources
from metrics import ResourceMonitor, RunRecorder
from state import RuntimeState
from ground import validate_settings as validate_ground
from detector import validate_model_config
from scheduler import validate_settings as validate_scheduler
from vision_heartbeat import make_sender, validate_settings as validate_heartbeat
from ble_excavator import make_sender as make_ble_sender, validate_settings as validate_ble
from tools.check_environment import EXPECTED_VENV, inventory, source_version

ROOT = Path(__file__).resolve().parent


def load_config(path):
    config = json.loads(path.read_text())
    cameras = config['cameras']
    if len(cameras) != 2 or len({c['id'] for c in cameras}) != 2:
        raise ValueError('서로 다른 ID를 가진 카메라 2대가 필요합니다')
    if len({str(Path(c['source']).resolve()) for c in cameras}) != 2:
        raise ValueError('서로 다른 카메라 소스가 필요합니다')
    for camera in cameras:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', camera['id']):
            raise ValueError('카메라 ID는 영문·숫자·밑줄·하이픈만 허용합니다')
        for key in ['width', 'height', 'fps']:
            if not isinstance(camera[key], int) or isinstance(camera[key], bool) or camera[key] <= 0:
                raise ValueError('카메라 해상도·FPS는 양의 정수여야 합니다')
        if len(camera['fourcc']) != 4 or not Path(camera['source']).is_absolute():
            raise ValueError('FourCC 4문자와 절대 장치 경로가 필요합니다')
    model = config['model']
    validate_model_config(model)
    model['path'] = str((path.parent/Path(model['path'])).resolve())
    web = config['web']
    if not isinstance(web['port'], int) or not 1 <= web['port'] <= 65535:
        raise ValueError('웹 포트 범위 오류')
    if not 1 <= web['jpeg_quality'] <= 100:
        raise ValueError('JPEG 품질 범위 오류')
    for value in [web['stream_fps'], config['observation']['stale_seconds'],
                  config['recording']['resource_interval_seconds']]:
        if not math.isfinite(value) or value <= 0:
            raise ValueError('시간·FPS 설정은 유한한 양수여야 합니다')
    if not isinstance(config['recording']['queue_size'], int) or config['recording']['queue_size'] < 16:
        raise ValueError('기록 큐는 최소 16개 항목이 필요합니다')
    risk = config['risk']
    frames = risk.setdefault('enter_confirm_frames', 1)
    if isinstance(frames, bool) or not isinstance(frames, int) or frames < 1:
        raise ValueError('enter_confirm_frames는 1 이상의 정수여야 합니다')
    offset = risk.setdefault('excavator_box_offset_px', 23.)
    if isinstance(offset, bool) or not isinstance(offset, (int, float)) or not math.isfinite(offset) or offset < 0:
        raise ValueError('risk.excavator_box_offset_px는 0 이상의 유한한 값이어야 합니다')
    camera_hold = risk.setdefault('camera_state_hold_seconds', 1.)
    if (isinstance(camera_hold, bool) or not isinstance(camera_hold, (int, float))
            or not math.isfinite(camera_hold) or camera_hold < 0):
        raise ValueError('risk.camera_state_hold_seconds는 0 이상의 유한한 값이어야 합니다')
    for key, default in [('max_person_height_ratio', .33), ('max_person_area_ratio', .025)]:
        value = risk.setdefault(key, default)
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0 < value <= 1):
            raise ValueError('risk.' + key + '는 0 초과 1 이하의 비율이어야 합니다')
    tracking = config.setdefault('tracking', {})
    for key, default in [('max_distance_m', .15), ('ttl_seconds', 2.), ('fallback_distance_px', 80.)]:
        value = tracking.setdefault(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError('tracking.' + key + '은 유한한 양수여야 합니다')
    if set(tracking) != {'max_distance_m', 'ttl_seconds', 'fallback_distance_px'}:
        raise ValueError('알 수 없는 tracking 설정입니다')
    if set(model['class_roles'].values()) != {'person', 'excavator'}:
        raise ValueError('사람과 굴착기 class_roles가 필요합니다')
    validate_ground(config.get('homography', {}), cameras)
    validate_scheduler(config.get('scheduler', {}), config['observation']['stale_seconds'])
    config['heartbeat'] = validate_heartbeat(config.get('heartbeat', {}))
    config['excavator_ble'] = validate_ble(config.get('excavator_ble', {}))
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT/'config.json')
    parser.add_argument('--mode', choices=['normal', 'benchmark'], default='normal')
    parser.add_argument('--duration', type=float, help='워밍업 후 관측 실행 초. 생략하면 Ctrl+C까지 실행')
    parser.add_argument('--scenario', default='기본 2카메라 관측')
    parser.add_argument('--no-web', action='store_true', help='웹과 JPEG 인코딩을 비활성화한 비교 실행')
    parser.add_argument('--no-audio', action='store_true', help='AudioDetection 실행 없이 Vision만 시작')
    parser.add_argument('--output-dir', type=Path)
    args = parser.parse_args()
    if Path(sys.prefix) != EXPECTED_VENV or not sys.flags.no_user_site:
        parser.error('sayfe_vision/bin/python -s 로 실행하세요. 기존 환경을 자동 변경하지 않습니다')
    if args.duration is not None and (not math.isfinite(args.duration) or args.duration <= 0):
        parser.error('duration은 유한한 양수여야 합니다')
    try:
        config = load_config(args.config.resolve())
        if not args.no_audio:
            from AudioDetection.settings import load_config as load_audio_config
            audio_config = load_audio_config(ROOT / 'AudioDetection' / 'config.json')
            if not args.no_web and config['web']['port'] in {audio_config['port'], audio_config['zone_port'], audio_config['expanded_zone_port']}:
                raise ValueError('Vision, AudioDetection, 구역 웹 포트는 서로 달라야 합니다')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    output = (args.output_dir or ROOT/config['recording']['directory']).resolve()
    if not output.is_relative_to(ROOT):
        parser.error('실험 기록은 SAYFE_yeongjun 내부에 저장해야 합니다')
    stop_event = threading.Event()
    for sig in [signal.SIGINT, signal.SIGTERM]:
        signal.signal(sig, lambda *_: stop_event.set())
    recorder = RunRecorder(output, args.mode, {
        'project': 'SAYFE', 'project_version': config['project_version'], 'code': source_version(),
        'config': config, 'scenario': args.scenario, 'web_enabled': not args.no_web,
        'risk_implemented': True, 'control_connected': False, 'audio_connected': False,
        'timing_schema_version':6,'risk_method':'expanded_excavator_bbox',
        'inference_execution': 'single_model_owner_with_camera_workers',
        'ground_projection_enabled': config.get('homography', {}).get('enabled', False),
        'clock': {'interval': 'time.monotonic_ns', 'wall': 'Asia/Seoul',
                  'capture_timestamp': 'OpenCV read 반환; 노출 시각 아님', 'cross_device_sync': '미구현'},
        'resources_enabled': args.mode == 'benchmark', 'run_status': 'starting',
    }, queue_size=config['recording']['queue_size'])
    state = RuntimeState(config, recorder)
    pipeline = encoder = monitor = server = server_thread = heartbeat = audio = None
    status, exit_code = 'failed', 1
    locks = ExitStack()
    print(f'[SAYFE] run_id={recorder.run_id} / {recorder.directory}', flush=True)
    try:
        lock_root = ROOT/'.locks'
        lock_root.mkdir(exist_ok=True)
        for spec in config['cameras']:
            key = hashlib.sha256(str(Path(spec['source']).resolve()).encode()).hexdigest()[:16]
            lock = locks.enter_context((lock_root/key).open('a'))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('다른 인스턴스가 카메라를 사용 중입니다')
        check_sources(config['cameras'])
        state.event('startup', mode=args.mode, scenario=args.scenario)
        recorder.metadata['environment'] = inventory()
        if not recorder.metadata['environment']['cuda_available']:
            raise RuntimeError('CUDA 장치 접근 실패')
        missing = [k for k, v in recorder.metadata['environment']['modules'].items() if 'error' in v]
        if missing:
            raise RuntimeError('필수 모듈 import 실패: ' + ', '.join(missing))
        from detector import JetsonYOLODetector
        from pipeline import VisionPipeline
        from web_app import FrameEncoder, make_app
        if not args.no_web:
            from werkzeug.serving import make_server
            server = make_server(config['web']['host'], config['web']['port'], make_app(state), threaded=True)
            server.daemon_threads = True
        print('[SAYFE] 기존 모델 로드 및 워밍업', flush=True)
        detector = JetsonYOLODetector(config['model'])
        detector.warmup()
        recorder.metadata['model'] = detector.metadata
        state.event('warmup_completed', warmup_ms=detector.metadata['warmup_ms'])
        if stop_event.is_set():
            status, exit_code = 'cancelled', 0
        else:
            pipeline = VisionPipeline(config, state, detector)
            heartbeat = make_sender(config['heartbeat'], pipeline)
            if heartbeat:
                heartbeat.telemetry_provider = state.heartbeat_telemetry
                state.heartbeat_danger_notify = heartbeat.notify_danger
            state.excavator_ble = make_ble_sender(config['excavator_ble'], recorder)
            if state.excavator_ble:
                state.excavator_ble.reset_guard = state.reset_send_allowed
                state.excavator_ble.reset_result = state.reset_write_result
                state.excavator_ble.start()
            pipeline.start()
            if not args.no_audio:
                from AudioDetection.embedded import EmbeddedAudio
                audio = EmbeddedAudio(audio_config, state, web_enabled=not args.no_web)
                audio.start()
                state.audio_state = audio.state
                recorder.metadata['audio_connected'] = True
            if heartbeat:
                heartbeat.start()
                print(f'[SAYFE] Heartbeat {heartbeat.target_host}:{heartbeat.target_port} / 위험·구역별 사이렌·폭발음 데이터 포함', flush=True)
            if server:
                encoder = FrameEncoder(state, config['web'])
                encoder.start()
                server_thread = threading.Thread(target=server.serve_forever, name='web-server', daemon=True)
                server_thread.start()
                print(f"[SAYFE] http://<Jetson-IP>:{config['web']['port']} / Person tracking", flush=True)
            if args.mode == 'benchmark':
                monitor = ResourceMonitor(recorder, config['recording']['resource_interval_seconds'])
                monitor.start()
            recorder.metadata['run_status'] = 'running'
            from metrics import write_json
            try:
                write_json(recorder.directory/'metadata.json', recorder.metadata)
            except Exception as exc:
                recorder._fail(exc)
            print('[SAYFE] 관측 시작; 굴착기 BLE ' + ('사용' if state.excavator_ble else '사용 안 함'), flush=True)
            while not stop_event.wait(0.1):
                if args.duration and (time.monotonic_ns()-pipeline.measurement_start_ns)/1e9 >= args.duration:
                    break
                if not pipeline.thread.is_alive():
                    raise RuntimeError(state.pipeline_error or '추론 작업자 종료')
            status, exit_code = 'completed', 0
    except (Exception, SystemExit) as exc:
        state.event('run_failed', error=str(exc))
        print(f'[SAYFE] 실행 실패: {exc}', file=sys.stderr, flush=True)
    finally:
        if heartbeat and not heartbeat.stop():
            print('[SAYFE] Heartbeat 작업자 종료 대기 초과', file=sys.stderr, flush=True)
        if audio:
            audio.stop()
        if pipeline:
            pipeline.stop()
        else:
            state.running = False
        if encoder:
            encoder.stop()
        if monitor:
            monitor.stop()
        if server:
            if server_thread:
                server.shutdown()
                server_thread.join(timeout=3)
            server.server_close()
        if state.excavator_ble and not state.excavator_ble.stop():
            print('[SAYFE] 굴착기 BLE 작업자 종료 대기 초과', file=sys.stderr, flush=True)
        final = pipeline.final_metadata() if pipeline else {}
        final['final_risk_state']=state.snapshot()
        if pipeline and (not final['workers_stopped'] or sum(final['inference_errors'].values()) or
                         any(not h['capture_count'] or h['capture_errors'] for h in final['final_cameras'].values())):
            status = 'degraded' if status == 'completed' else status
        state.event('run_ended', status=status, risk=final['final_risk_state']['risk'],
                    hazard_latched=final['final_risk_state'].get('hazard_latched',False))
        summary = recorder.close(run_status=status, **final)
        locks.close()
        print(f'[SAYFE] 종료: {status}; 기록 상태: {recorder.health()}', flush=True)
        if summary:
            print(f"[SAYFE] 기록된 처리 프레임 {summary['processed_frames_recorded']}, 전체 추론 FPS {summary['total_inference_fps_recorded']}", flush=True)
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
