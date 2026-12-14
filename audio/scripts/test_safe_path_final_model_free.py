"""Run focused or complete existing model-free safety suites; no model startup."""
import sys
import unittest
from test_translation_candidates_model_free import main, load_test

FOCUSED = ('test_safe_path_final_semantics.py', 'test_phase3a_production_integration.py',
           'test_unchecked_fail_closed.py')
EXTRA = FOCUSED + (
    'test_foreign_slots.py', 'test_piper_wav.py', 'test_thai_persistent_worker.py',
    'test_ru_th_nrf_routing.py', 'test_safety_guard_phase1_roles.py',
    'test_safety_fallback_phase2_roles.py', 'test_safety_guard_phase3_b1_conditions.py',
    'test_phase3b2_full_sentence_fallback.py', 'test_safety_guard_phase4a_semantics.py',
    'test_safety_fallback_phase4b_roles.py',
)

if __name__ == '__main__':
    if '--focused' in sys.argv:
        # Reuse the established model-free dependency stubs before loading
        # integration tests, which import the production worker.
        load_test('test_field_semantics_regression.py')
        suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(load_test(f)) for f in FOCUSED)
        sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
    sys.exit(main(extra_test_files=EXTRA))
