from __future__ import annotations

import audioop
import collections
import queue
import time
import subprocess
import threading
import wave
from pathlib import Path


DEVICE = "plughw:CARD=B700,DEV=0"

TARGET_RATE = 48000
CHANNELS = 2
SAMPLE_WIDTH = 2

CHUNK_MS = 10

FRAMES_PER_CHUNK = (
    TARGET_RATE * CHUNK_MS // 1000
)

CHUNK_BYTES = (
    FRAMES_PER_CHUNK
    * CHANNELS
    * SAMPLE_WIDTH
)

SILENCE = b"\x00" * CHUNK_BYTES


class KoreanAuracastPlayback:
    """
    BTD 700 전용 한국어 Auracast 출력.

    프로그램 실행 중 aplay를 계속 유지하고,
    음성이 없을 때는 silence PCM을 보낸다.

    한국어 WAV가 들어오면 48 kHz / stereo / S16_LE로
    변환하여 BTD 700으로 출력한다.
    """

    def __init__(
        self,
        device: str = DEVICE,
        max_queue_seconds: float = 30.0,
    ):
        max_chunks = int(
            max_queue_seconds * 1000 / CHUNK_MS
        )

        self._queue: queue.Queue[bytes] = (
            queue.Queue(maxsize=max_chunks)
        )

        self._stopping = threading.Event()

        # Fast Path emergency audio is kept apart from the general queue so
        # preempt() can discard general speech without ever discarding an
        # earlier emergency.  _consume() always serves this deque first.
        self._emergency: collections.deque[bytes] = collections.deque()
        self._emergency_lock = threading.Lock()
        self._max_emergency_chunks = max_chunks
        self._last_emergency: tuple[Path, float, str, str] | None = None
        # (wav name, wall time queued, was another emergency already pending) - observation only
        self._first_write_marks: collections.deque[tuple[str, float, bool, int, str, str, str]] = collections.deque()
        self._emergency_pushed = 0      # emergency chunks ever queued (for the marks above)
        self._emergency_popped = 0      # emergency chunks ever handed to aplay

        self._process = subprocess.Popen(
            [
                "aplay",
                "-q",
                "-D",
                device,
                "-t",
                "raw",
                "-f",
                "S16_LE",
                "-r",
                str(TARGET_RATE),
                "-c",
                str(CHANNELS),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

        if self._process.stdin is None:
            raise RuntimeError(
                "BTD 700 aplay stdin unavailable"
            )

        self._thread = threading.Thread(
            target=self._consume,
            name="korean-auracast-playback",
            daemon=True,
        )

        self._thread.start()

        print(
            "[KO AURACAST] BTD 700 READY "
            f"device={device}",
            flush=True,
        )

    def enqueue_wav(
        self,
        wav_path: Path,
        emergency: bool = False,
        *,
        request_id: str = "",
        language: str = "ko",
        zone: str = "",
    ) -> int:
        """Queue a WAV.  emergency=True is the Fast Path (see preempt())."""

        wav_path = Path(wav_path)

        with wave.open(
            str(wav_path),
            "rb",
        ) as wf:
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            rate = wf.getframerate()
            raw = wf.readframes(
                wf.getnframes()
            )

        # -------------------------------------------------
        # sample width -> S16_LE
        # -------------------------------------------------
        if width != SAMPLE_WIDTH:
            raw = audioop.lin2lin(
                raw,
                width,
                SAMPLE_WIDTH,
            )

        # -------------------------------------------------
        # mono/stereo 정규화
        # -------------------------------------------------
        if channels == 2:
            raw = audioop.tomono(
                raw,
                SAMPLE_WIDTH,
                0.5,
                0.5,
            )

        elif channels != 1:
            raise RuntimeError(
                "KO WAV는 mono 또는 stereo만 지원: "
                f"{channels} channels"
            )

        # -------------------------------------------------
        # sample rate -> 48 kHz
        # -------------------------------------------------
        if rate != TARGET_RATE:
            raw, _ = audioop.ratecv(
                raw,
                SAMPLE_WIDTH,
                1,
                rate,
                TARGET_RATE,
                None,
            )

        # -------------------------------------------------
        # mono -> stereo
        # -------------------------------------------------
        raw = audioop.tostereo(
            raw,
            SAMPLE_WIDTH,
            1.0,
            1.0,
        )

        # -------------------------------------------------
        # fixed 10 ms chunks
        # -------------------------------------------------
        chunks = []

        for offset in range(
            0,
            len(raw),
            CHUNK_BYTES,
        ):
            chunk = raw[
                offset:
                offset + CHUNK_BYTES
            ]

            if len(chunk) < CHUNK_BYTES:
                chunk += (
                    b"\x00"
                    * (CHUNK_BYTES - len(chunk))
                )

            chunks.append(chunk)

        if emergency:
            if language not in {"ko", "zh"}:
                raise ValueError(f"BTD700 emergency language unsupported: {language}")
            return self._enqueue_emergency(
                wav_path, chunks, request_id=request_id, language=language, zone=zone
            )

        if (
            self._queue.qsize()
            + len(chunks)
            > self._queue.maxsize
        ):
            raise RuntimeError(
                "KO Auracast PCM queue full"
            )

        for chunk in chunks:
            self._queue.put_nowait(chunk)

        print(
            "[KO AURACAST] "
            f"QUEUED {wav_path.name} "
            f"chunks={len(chunks)}",
            flush=True,
        )

        return len(chunks)

    def _enqueue_emergency(
        self,
        wav_path: Path,
        chunks: list[bytes],
        *,
        request_id: str = "",
        language: str = "ko",
        zone: str = "",
    ) -> int:
        with self._emergency_lock:
            now = time.monotonic()
            last = self._last_emergency
            if (last is not None and last[0] == wav_path and last[2:] == (language, zone)
                    and now < last[1]):
                # The same emergency is still pending/playing: a repeat must
                # not delete or double it.
                print(
                    "[KO AURACAST] EMERGENCY already pending, "
                    f"duplicate ignored {wav_path.name}",
                    flush=True,
                )
                return 0

            if len(self._emergency) + len(chunks) > self._max_emergency_chunks:
                raise RuntimeError("KO emergency PCM queue full")

            # Preserve pending microphone speech. The consumer drains this
            # emergency deque first and resumes the general queue afterward.
            cleared = 0
            self._first_write_marks.append(
                (wav_path.name, time.time(), len(self._emergency) > 0,
                 self._emergency_pushed, request_id, language, zone))
            self._emergency.extend(chunks)
            self._emergency_pushed += len(chunks)
            self._last_emergency = (
                wav_path, now + len(self._emergency) * CHUNK_MS / 1000.0,
                language, zone,
            )

        print(
            "[KO AURACAST] EMERGENCY "
            f"QUEUED {wav_path.name} chunks={len(chunks)} "
            f"cleared_general={cleared}",
            flush=True,
        )
        return len(chunks)

    def _record_first_write(self, mark: tuple[str, float, bool, int, str, str, str]) -> None:
        """Timing log only: the first emergency PCM of a WAV reached the BTD700 aplay pipe."""
        try:
            from src.events import fast_path_timing

            name, queued_at, behind_other, _, request_id, language, zone = mark
            now = time.time()
            fast_path_timing.record(
                request_id, "KO_FIRST_WRITE" if language == "ko" else "BTD700_PCM_WRITE",
                channel="BTD700", language=language,
                zone=zone, wav=name,
                queued_at=fast_path_timing.iso(queued_at),
                queue_to_write_ms=round((now - queued_at) * 1000.0, 1),
                behind_other_emergency=behind_other,
                note="BTD700 ALSA pipe에 PCM을 쓴 시각 · 수신기 재생 시각 아님")
        except Exception:  # noqa: BLE001
            pass

    def preempt(self) -> int:
        """Discard queued general KO PCM; emergency PCM is never touched.

        PCM already handed to aplay (pipe + ALSA buffer) cannot be recalled.
        """
        cleared = 0
        while True:
            try:
                self._queue.get_nowait()
                cleared += 1
            except queue.Empty:
                break
        return cleared

    def emergency_active(self) -> bool:
        """True while an emergency WAV is queued or its window has not ended."""
        with self._emergency_lock:
            if self._emergency:
                return True
            last = self._last_emergency
            return last is not None and time.monotonic() < last[1]

    def pending_chunks(self) -> int:
        return self._queue.qsize() + len(self._emergency)

    def stop(self):
        self._stopping.set()

        self._thread.join(
            timeout=2.0,
        )

        try:
            if self._process.stdin:
                self._process.stdin.close()
        except Exception:
            pass

        if self._process.poll() is None:
            self._process.terminate()

            try:
                self._process.wait(
                    timeout=1.0
                )
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()

        print(
            "[KO AURACAST] STOPPED",
            flush=True,
        )

    def _consume(self):
        stdin = self._process.stdin

        if stdin is None:
            return

        while not self._stopping.is_set():

            chunk = None
            mark = None
            with self._emergency_lock:
                if self._emergency:
                    chunk = self._emergency.popleft()
                    # first chunk of the oldest not-yet-started emergency WAV (observation only)
                    if self._first_write_marks and self._first_write_marks[0][3] == self._emergency_popped:
                        mark = self._first_write_marks.popleft()
                    self._emergency_popped += 1

            if chunk is None:
                try:
                    chunk = self._queue.get(
                        timeout=CHUNK_MS / 1000.0
                    )

                except queue.Empty:
                    # 음성이 없어도 USB audio stream을
                    # 유지하여 BTD700 Auracast 방송이
                    # 사라지지 않게 한다.
                    chunk = SILENCE

            try:
                stdin.write(chunk)
                stdin.flush()

            except (
                BrokenPipeError,
                OSError,
            ):
                if mark is not None:
                    try:
                        from src.events import fast_path_timing
                        fast_path_timing.record(
                            mark[4], "BTD700_PCM_WRITE_FAILED", channel="BTD700",
                            language=mark[5], zone=mark[6], wav=mark[0],
                            error="BTD700 aplay pipe write failed",
                        )
                    except Exception:  # noqa: BLE001 - logging cannot change playback shutdown
                        pass
                break

            if mark is not None:
                self._record_first_write(mark)


_shared_playback = None
_shared_lock = threading.Lock()


def get_korean_auracast_playback():
    global _shared_playback

    with _shared_lock:
        if _shared_playback is None:
            _shared_playback = (
                KoreanAuracastPlayback()
            )

        return _shared_playback


def stop_korean_auracast_playback():
    global _shared_playback

    with _shared_lock:
        if _shared_playback is not None:
            _shared_playback.stop()
            _shared_playback = None
