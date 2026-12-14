"""Existing safety/slot suites plus standalone Piper contracts."""
import sys
from test_translation_candidates_model_free import main

if __name__ == '__main__':
    sys.exit(main(extra_test_files=(
        'test_foreign_slots.py',
        'test_piper_wav.py',
        'test_thai_persistent_worker.py',
        'test_ru_th_nrf_routing.py',
    )))
