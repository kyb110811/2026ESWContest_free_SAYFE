"""BTD700 Fast Path IPC request parsing (no audio, model or device imports).

Two wire formats are accepted, one request per line:

* legacy Korean: a bare WAV path (``/path/ko.wav``);
* extended: a JSON object ``{"wav_path", "language", "zone", "request_id"}``
  where ``language`` is ``ko`` or ``zh`` and ``zone`` is empty, ``A``, ``B`` or ``ALL``.

This module only decodes/validates and hands the WAV to an already created playback
object, so the contract can be tested with a mock playback.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_LANGUAGES = frozenset({"ko", "zh"})
SUPPORTED_ZONES = frozenset({"", "A", "B", "ALL"})   # ALL = global emergency (explosion/gas)


@dataclass(frozen=True)
class FastPathRequest:
    wav_path: Path
    language: str = "ko"
    zone: str = ""
    request_id: str = ""
    general: bool = False     # admin PTT speech (normal priority, dropped while an emergency is active)


def parse_fast_path_request_line(line: str) -> FastPathRequest | None:
    """Decode one IPC line; ``None`` for an empty line, ``ValueError`` for an invalid one."""
    text = line.strip()
    if not text:
        return None
    if not text.startswith("{"):
        return FastPathRequest(Path(text))
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid BTD700 Fast Path JSON: {error}") from error
    if not isinstance(payload, dict) or not isinstance(payload.get("wav_path"), str) \
            or not payload["wav_path"].strip():
        raise ValueError("BTD700 Fast Path request needs a non-empty wav_path")
    language = str(payload.get("language", "ko"))
    if language not in SUPPORTED_LANGUAGES:
        raise ValueError(f"unsupported BTD700 Fast Path language: {language}")
    zone = str(payload.get("zone") or "").strip().upper()
    if zone not in SUPPORTED_ZONES:
        raise ValueError(f"unsupported BTD700 Fast Path zone: {payload.get('zone')!r}")
    return FastPathRequest(Path(payload["wav_path"]), language, zone,
                           str(payload.get("request_id") or ""), payload.get("general") is True)


def handle_fast_path_request_line(line: str, playback) -> dict[str, object]:
    """Decode the legacy path-only or extended JSON IPC and enqueue on BTD700."""
    from src.events import fast_path_timing

    request = parse_fast_path_request_line(line)
    if request is None:
        return {"status": "empty"}
    wav_path, language, zone, request_id = (
        request.wav_path, request.language, request.zone, request.request_id)

    if request.general:
        # Keep admin speech queued during emergencies; the playback consumer
        # prioritizes emergency chunks and resumes this queue afterward.
        chunks = playback.enqueue_wav(wav_path)
        return {"status": "queued_general", "language": language, "wav": wav_path.name,
                "pcm_chunks": chunks}

    fast_path_timing.record(
        request_id, "BTD700_IPC_RECEIVED", output="BTD700", language=language,
        zone=zone or None, wav=wav_path.name,
    )
    try:
        chunks = playback.enqueue_wav(
            wav_path, emergency=True, request_id=request_id,
            language=language, zone=zone,
        )
    except Exception as error:
        fast_path_timing.record(
            request_id, "BTD700_QUEUE_FAILED", output="BTD700", language=language,
            zone=zone or None, wav=wav_path.name,
            error=f"{type(error).__name__}: {error}",
        )
        raise
    fast_path_timing.record(
        request_id, "BTD700_QUEUE_ACCEPTED", output="BTD700", language=language,
        zone=zone or None, wav=wav_path.name, pcm_chunks=chunks,
    )
    return {"status": "queued", "request_id": request_id, "language": language,
            "zone": zone or None, "wav": wav_path.name, "pcm_chunks": chunks}
