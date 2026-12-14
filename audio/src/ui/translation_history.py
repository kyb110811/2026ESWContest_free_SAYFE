"""Read-only, bounded view of the real SAFE-path CSV archive.

No broadcast, TTS, hardware, BLE, or event consumption occurs here.
Past sessions are intentionally included for an operator-requested history view.
"""
from __future__ import annotations

import csv
from collections import deque
from pathlib import Path

_FIELDS = (
    'timestamp', 'stt_raw', 'stt_corrected', 'zh', 'vi',
    'status', 'stt_sec', 'translation_sec', 'tts_wall_sec',
    'post_utterance_total_sec', 'fallback_used', 'all_safe',
)


def read_translation_archive(csv_path: Path, limit: int = 30) -> list[dict]:
    """Newest records, bounded in memory; tolerate unavailable/corrupt log."""
    try:
        limit = max(1, min(int(limit), 50))
        with Path(csv_path).open('r', encoding='utf-8-sig', newline='') as handle:
            history = deque(maxlen=limit)
            for record in csv.DictReader(handle):
                if isinstance(record, dict) and record.get('timestamp'):
                    history.append({key: str(record.get(key) or '')[:1000] for key in _FIELDS})
            return list(reversed(history))
    except (OSError, UnicodeError, csv.Error, ValueError):
        return []
