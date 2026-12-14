"""2카메라 테스트 전용 최신 프레임 캡처. 기존 시스템은 변경하지 않는다."""
import threading
import time
import cv2


class LatestCapture:
    def __init__(self, source, width=640, height=480, fps=30, fourcc='YUYV'):
        self.source = source
        self.width, self.height, self.fps, self.fourcc = width, height, fps, fourcc
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.frame = None
        self.seq = 0
        self.timestamp = 0.
        self.error = '캡처 준비 중'
        self.actual = {}
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        cap = None
        try:
            cap = cv2.VideoCapture(self.source, cv2.CAP_V4L2)
            if not cap.isOpened():
                raise RuntimeError('카메라 열기 실패: ' + str(self.source))
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*self.fourcc))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            cap.set(cv2.CAP_PROP_FPS, self.fps)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            code = int(cap.get(cv2.CAP_PROP_FOURCC))
            with self.lock:
                self.actual = dict(fourcc=''.join(chr(code >> (8*i) & 255) for i in range(4)),
                                   fps=cap.get(cv2.CAP_PROP_FPS))
            while not self.stop_event.is_set():
                ok, frame = cap.read()
                timestamp = time.monotonic()
                if not ok:
                    with self.lock:
                        self.error = '프레임 읽기 실패'
                    self.stop_event.wait(.05)
                    continue
                h, w = frame.shape[:2]
                if (w, h) != (self.width, self.height):
                    raise RuntimeError(f'요청 해상도와 다름: {w}x{h}')
                with self.lock:
                    self.frame, self.timestamp = frame, timestamp
                    self.seq += 1
                    self.error = ''
                    self.actual.update(width=w, height=h)
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
        finally:
            if cap is not None:
                cap.release()

    def latest(self):
        with self.lock:
            return (None if self.frame is None else self.frame.copy(), self.seq,
                    self.timestamp, self.error, dict(self.actual))

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=3)
