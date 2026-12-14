"""Phase 1 suites plus slot regressions, with no hardware/model startup."""
import sys
from test_translation_candidates_model_free import main

if __name__ == '__main__':
    sys.exit(main(extra_test_files=('test_foreign_slots.py',)))
