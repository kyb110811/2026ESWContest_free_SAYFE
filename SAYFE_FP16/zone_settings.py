"""Persistent A/B routing selected from the administrator page."""
import json
import os
from pathlib import Path
import threading

DEFAULT_ZONES = {'excavator': 'A', 'CAM1': 'A', 'CAM2': 'A', 'CAM3': 'B'}


class ZoneSettings:
    def __init__(self, path=None):
        self.path = Path(path or Path(__file__).with_name('zone_settings.json'))
        self.lock = threading.RLock()
        self.zones = dict(DEFAULT_ZONES)
        if self.path.exists():
            self.zones = self.validate(json.loads(self.path.read_text(encoding='utf-8')))

    @staticmethod
    def validate(value):
        if not isinstance(value, dict) or set(value) != set(DEFAULT_ZONES) or any(
                zone not in ('A', 'B') for zone in value.values()):
            raise ValueError('굴착기와 CAM1/CAM2/CAM3의 zone은 A 또는 B여야 합니다.')
        return dict(value)

    def snapshot(self):
        with self.lock:
            return dict(self.zones)

    def update(self, value):
        zones = self.validate(value)
        with self.lock:
            temporary = self.path.with_name(self.path.name + '.tmp')
            try:
                temporary.write_text(json.dumps(zones, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
            self.zones = zones
            return dict(self.zones)
