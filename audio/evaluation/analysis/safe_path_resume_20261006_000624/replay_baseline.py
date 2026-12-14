"""Read-only baseline diagnosis using captured raw NLLB units, not new inference."""
import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.test_field_semantics_regression import ENGINE
from src.translation import safety_guard

records = json.loads((ROOT / 'benchmark/comparison/20261006_000926/semantic_candidates.json').read_text())
original = safety_guard.validate_translation
validations = []
def validate(source, zh, vi):
    result = original(source, zh, vi)
    validations.append({'source': source, 'zh': zh, 'vi': vi, 'validation': result})
    return result

results = []
with patch.object(safety_guard, 'validate_translation', validate):
    for record in records:
        p = record['pipeline']
        iterator = iter(p['translation']['unit_results'])
        def raw(unit):
            captured = next(iterator)
            assert unit == captured['ko'], (record['id'], unit, captured['ko'])
            return {'zh': captured['raw_zh'], 'vi': captured['raw_vi'], 'translation_time': 0.0}
        validations.clear()
        with patch.object(ENGINE, 'translate_dual_batch', raw):
            result = ENGINE.translate_dual_safe(p['corrected'])
        assert next(iterator, None) is None
        final = validations[-2]
        assert final['validation'] == result['safety_validation']
        results.append({'id': record['id'], 'final_candidate': final, 'translation': result})
        if record['id'] in ('N04', 'N10', 'N13', 'N14', 'N16', 'J20', 'J28'):
            print(record['id'], json.dumps(final, ensure_ascii=False))
(Path(__file__).parent / 'baseline_candidate_replay.json').write_text(json.dumps(results, ensure_ascii=False, indent=2))
