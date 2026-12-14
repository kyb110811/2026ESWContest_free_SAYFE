"""Unchanged canonical benchmark, plus diagnostic copies of guard candidates.

No translation decisions are changed. Diagnostic writes occur after the timed
benchmark. This wrapper never imports a playback device or sends audio.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from benchmark import new_jetson_production_comparison_50 as benchmark
from src.translation import safety_guard

records = []
validations = []
result_dirs = []
original_validate = safety_guard.validate_translation
original_pipeline = benchmark.run_text_pipeline
original_directory = benchmark.make_result_dir

def validate(source, zh, vi):
    result = original_validate(source, zh, vi)
    validations.append({'source': source, 'zh': zh, 'vi': vi, 'validation': result})
    return result

def pipeline(*args, **kwargs):
    validations.clear()
    result = original_pipeline(*args, **kwargs)
    records.append({'id': benchmark.CASE_IDS[len(records)], 'pipeline': result,
                    'validations': list(validations)})
    return result

def directory():
    result = original_directory()
    result_dirs.append(result)
    return result

safety_guard.validate_translation = validate
benchmark.run_text_pipeline = pipeline
benchmark.make_result_dir = directory
try:
    code = benchmark.main()
finally:
    if result_dirs:
        with (result_dirs[-1] / 'semantic_candidates.json').open('x') as f:
            json.dump(records, f, ensure_ascii=False, indent=2)
sys.exit(code)
