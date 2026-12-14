from collections import deque
import subprocess
import threading
import time
from pathlib import Path


def check_sources(specs):
    resolved = set()
    for spec in specs:
        source = Path(spec['source'])
        if not source.exists():
            raise RuntimeError(f"카메라 장치 없음: {source}")
        real = str(source.resolve())
        if real in resolved:
            raise ValueError('두 카메라가 같은 영상 노드를 가리킵니다')
        resolved.add(real)
        check = subprocess.run(['fuser', real], capture_output=True, text=True, timeout=5)
        if check.returncode == 0:
            raise RuntimeError(f"카메라 사용 중: {real}, PID {check.stdout.strip()}. 기존 프로세스를 유지합니다")
        if check.returncode != 1 or check.stderr.strip():
            raise RuntimeError(f"카메라 점유 확인 실패: {real}: {check.stderr.strip()}")


class LatestFrameCamera:
    def __init__(self, spec, stale_seconds, capture_factory=None):
        self.spec = spec
        self.stale_seconds = stale_seconds
        self.capture_factory = capture_factory
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread = None
        self.frame = None
        self.seq = 0
        self.timestamp_ns = None
        self.started_ns = None
        self.opened = False
        self.error = '캡처 준비 중'
        self.actual = {}
        self.capture_errors = 0
        self.ticks = deque()

    def start(self):
        self.started_ns = time.monotonic_ns()
        self.thread = threading.Thread(target=self._run, daemon=True, name='capture-' + self.spec['id'])
        self.thread.start()

    def _run(self):
        import cv2
        cap = None
        try:
            factory = self.capture_factory or cv2.VideoCapture
            cap = factory(self.spec['source'], cv2.CAP_V4L2)
            if not cap.isOpened():
                raise RuntimeError('카메라 열기 실패')
            settings = [
                ('fourcc', cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*self.spec['fourcc'])),
                ('width', cv2.CAP_PROP_FRAME_WIDTH, self.spec['width']),
                ('height', cv2.CAP_PROP_FRAME_HEIGHT, self.spec['height']),
                ('fps', cv2.CAP_PROP_FPS, self.spec['fps']),
                ('buffer_size', cv2.CAP_PROP_BUFFERSIZE, 1),
            ]
            accepted = {name: bool(cap.set(prop, value)) for name, prop, value in settings}
            code = int(cap.get(cv2.CAP_PROP_FOURCC))
            with self.lock:
                self.opened = True
                self.actual = {
                    'width': int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                    'height': int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                    'configured_fps': float(cap.get(cv2.CAP_PROP_FPS)),
                    'fourcc': ''.join(chr((code >> (8*i)) & 255) for i in range(4)),
                    'property_set_accepted': accepted,
                }
            while not self.stop_event.is_set():
                ok, frame = cap.read()
                stamp = time.monotonic_ns()  # 노출 시각이 아닌 read 반환 시각
                if not ok or frame is None:
                    with self.lock:
                        self.capture_errors += 1
                        self.error = '프레임 읽기 실패'
                    self.stop_event.wait(0.05)
                    continue
                height, width = frame.shape[:2]
                if (width, height) != (self.spec['width'], self.spec['height']):
                    raise RuntimeError(f'요청 해상도 불일치: {width}x{height}')
                with self.lock:
                    self.frame = frame
                    self.seq += 1
                    self.timestamp_ns = stamp
                    self.error = None
                    self.ticks.append(stamp)
                    while self.ticks and stamp - self.ticks[0] > 2_000_000_000:
                        self.ticks.popleft()
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
        finally:
            if cap is not None:
                cap.release()
            with self.lock:
                self.opened = False

    def latest(self, after_seq):
        with self.lock:
            if self.seq == after_seq or self.frame is None or self.error:
                return None
            # 캡처는 매번 새 배열을 게시한다. 추론에는 불변 참조를 전달하고 그리기는 복사본에만 한다.
            return self.frame, self.seq, self.timestamp_ns

    def health(self, now_ns=None):
        now_ns = now_ns or time.monotonic_ns()
        with self.lock:
            age = None if self.timestamp_ns is None else (now_ns - self.timestamp_ns) / 1e9
            if self.stop_event.is_set():
                status = 'STOPPED'
            elif self.error and self.error != '캡처 준비 중':
                status = 'FAULT'
            elif age is not None and age > self.stale_seconds:
                status = 'STALE'
            elif self.opened and age is not None:
                status = 'OBSERVING'
            else:
                status = 'WAITING'
            recent = sum(now_ns - t <= 2_000_000_000 for t in self.ticks)
            elapsed = max((now_ns - (self.started_ns or now_ns)) / 1e9, 0.001)
            return {
                'health': status, 'opened': self.opened, 'error': self.error,
                'capture_count': self.seq, 'capture_errors': self.capture_errors,
                'capture_ns': self.timestamp_ns, 'capture_age_ms': None if age is None else age * 1000,
                'capture_fps': round(recent / min(elapsed, 2.0), 2),
                'capture_elapsed_s': elapsed, 'actual': dict(self.actual),
                'thread_alive': bool(self.thread and self.thread.is_alive()),
            }

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=3)
