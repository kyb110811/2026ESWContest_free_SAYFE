"""Offline NLLB inference only. Never imports or starts UI/TTS/audio workers."""
import json
from pathlib import Path
from src.translation.nllb_engine import (
    BEAM_SIZE, CT2_MODEL_DIR, TRANSLATION_DEVICE, translate_dual_batch,
    translate_text_batch,
)


def main():
    output = Path(__file__).resolve().parents[1] / 'output/th_replacement'
    baseline = json.loads((output / 'baseline_nllb.json').read_text())
    assert TRANSLATION_DEVICE == 'cuda'
    assert BEAM_SIZE == 1
    comparisons = []
    for before in baseline:
        after = translate_dual_batch(before['source'])
        comparisons.append({
            'source': before['source'], 'before': before, 'after': after,
            'identical': all(before[key] == after[key] for key in ('zh', 'vi')),
        })
    smoke = [translate_text_batch(row['source']) for row in baseline[:3]]
    report = {
        'model': str(CT2_MODEL_DIR), 'device': TRANSLATION_DEVICE,
        'compute_type': 'int8_float16', 'beam_size': BEAM_SIZE,
        'legacy_regression': comparisons, 'text_smoke': smoke,
        'quality_verified': False,
    }
    (output / 'smoke_results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    assert all(item['identical'] for item in comparisons), 'Legacy ZH/VI output changed'
    for result in smoke:
        assert all(result['translations'][key].strip() for key in ('zh', 'vi', 'ru', 'th'))
        assert result['all_safe'] is False
        assert result['verified_translation_used'] is False
    print('PASS: legacy 8/8 outputs identical; smoke 12/12 outputs nonempty (quality unverified).')


if __name__ == '__main__':
    main()
