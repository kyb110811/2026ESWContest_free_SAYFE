"""Materialize a reviewed 100-translation audit; not a production guard.

All 100 candidate texts were read. Unchanged texts retain prior audit judgments;
changed translations and previously unavailable N13 candidates are reassessed.
IDs here identify evaluation rows only and are never used by production.
"""
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
OLD = ROOT / 'benchmark/comparison/20261004_230109'
NEW = ROOT / 'benchmark/comparison/20261006_000926'
AUDIT = ROOT / 'analysis/full_safe_path_audit_20261005_003240'
BACKUP = ROOT / 'backup/safe_path_final_before_20261005_235541'
def rows(path):
    return list(csv.DictReader(path.open(encoding='utf-8-sig')))
def write_csv(name, records):
    with (OUT / name).open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

old = {r['id']: r for r in rows(OLD / 'new_jetson_results.csv')}
new = rows(NEW / 'new_jetson_results.csv')
captures = {r['id']: r for r in json.loads((NEW / 'semantic_candidates.json').read_text())}
replays = {r['id']: r for r in json.loads((OUT / 'baseline_candidate_replay.json').read_text())}
assert len(new) == 50 and set(old) == set(captures) == set(replays)
old_hash = {r['id']: r['sha256'] for r in rows(OLD / 'input_sha256.csv')}
new_hash = {r['id']: r['sha256'] for r in rows(NEW / 'input_sha256.csv')}
assert old_hash == new_hash
assert all(r['stt_raw'] == old[r['id']]['stt_raw'] for r in new)
axes = ('target', 'action', 'polarity', 'location_direction', 'condition_sequence', 'terminology', 'naturalness')
final_audit, comparable, changes = [], [], []
for language, filename in [('zh', '03_chinese_50_audit.csv'), ('vi', '04_vietnamese_50_audit.csv')]:
    prior = {r['id']: r for r in rows(AUDIT / filename)}
    for row in new:
        case_id = row['id']
        previous = prior[case_id]
        final = captures[case_id]['validations'][-2]
        baseline = replays[case_id]['final_candidate']
        text = final[language]
        verdict = {a: previous[a] for a in axes}
        critical = previous['critical_safety_error'] == 'YES'
        notes = previous['notes']
        category = previous['overall']
        if case_id == 'N04' or (case_id == 'N10' and language == 'vi'):
            verdict = {a: 'PASS' for a in axes}
            critical, category = False, 'OK'
            notes = ('작업장 범위를 작위 구역/작업 구역으로 보존; 사무실로 축소하지 않음' if case_id == 'N04'
                     else '중장비 동작 종료까지 위험구역 진입금지의 대상·행동·극성·조건을 보존')
        elif case_id == 'N13':
            verdict = {a: 'PASS' for a in axes}
            verdict['target'] = 'MINOR'
            verdict['naturalness'] = 'MINOR'
            critical, category = False, 'BLOCKED'
            notes = ('실제 final 후보는 하부 진입금지를 보존. 1인칭 첨가/표현 경미. '
                     '수정 전 동일 raw NLLB 재생에서도 동일 final 후보; 개선으로 귀속 불가. '
                     'ZH는 명시적 진행표지 누락 규칙으로 차단, VI는 통과.')
        elif case_id == 'N14' and language == 'vi':
            verdict = {a: 'PASS' for a in axes}
            for a in ('target', 'location_direction', 'condition_sequence'):
                verdict[a] = 'FAIL'
            critical, category = True, 'MAJOR_ERROR'
            notes = ('NEW SEMANTIC REGRESSION: 인양 중인 하중/그 하부 관계가 일반 하부 구역으로 축소. '
                     'Guard PASS 및 TTS 파일 생성. 정상 raw 후보가 새 정규식에 거부된 뒤 불완전 fallback으로 교체됨.')
        else:
            expected = previous['raw_translation'] if row['blocked'] == 'True' else previous['final_translation_or_withheld']
            assert text == expected, (case_id, language, text, expected)
        unsafe = any(verdict[a] == 'FAIL' for a in axes[:5])
        safe_flag = final['validation'][language + '_safe']
        confusion = ('FALSE_NEGATIVE' if unsafe else 'TRUE_PASS') if safe_flag is True else ('TRUE_BLOCK' if unsafe else 'FALSE_POSITIVE')
        result = {'id': case_id, 'language': language.upper(), 'reference_ko': row['reference_ko'],
                  'stt_raw': row['stt_raw'], 'processed_ko': row['processed_ko'],
                  'candidate_source': final['source'], 'raw_translation': row['raw_' + language],
                  'final_candidate_before_withholding': text, 'output_translation': row['translation_' + language],
                  **verdict, 'overall': 'BLOCKED' if row['blocked'] == 'True' else category,
                  'critical_safety_error': 'YES' if critical else 'NO',
                  'guard_result': 'PASS' if safe_flag is True else 'BLOCK' if safe_flag is False else 'UNCHECKED',
                  'guard_confusion': confusion, 'pipeline_blocked': row['blocked'],
                  'tts_generated': row['tts_generated'], 'new_semantic_regression': case_id == 'N14' and language == 'vi',
                  'changed_final_candidate': text != baseline[language], 'notes': notes}
        final_audit.append(result)
        # Like-for-like Critical comparison with the user's earlier audit:
        # if blocked, that audit counted raw errors, not erased output text.
        compare = dict(result)
        compare['evaluation_basis'] = 'RAW_WHEN_BLOCKED' if row['blocked'] == 'True' else 'FINAL_OUTPUT'
        compare['evaluated_translation'] = row['raw_' + language] if row['blocked'] == 'True' else text
        compare['critical_safety_error'] = previous['critical_safety_error'] if row['blocked'] == 'True' else result['critical_safety_error']
        if row['blocked'] == 'True':
            compare.update({a: previous[a] for a in axes})
            compare['notes'] = '이전 audit과 동일하게 blocked raw를 평가: ' + previous['notes']
        compare.pop('guard_confusion')  # Do not compare raw text with a final-candidate guard decision.
        comparable.append(compare)
        if result['changed_final_candidate']:
            changes.append({'id': case_id, 'language': language, 'before': baseline[language], 'after': text,
                            'regression': result['new_semantic_regression'], 'notes': notes})
write_csv('semantic100_final_candidates.csv', final_audit)
write_csv('semantic100_legacy_critical_comparison.csv', comparable)
write_csv('changed_translations.csv', changes)
for lang in ('ZH', 'VI'):
    write_csv(lang.lower() + '_50_audit.csv', [r for r in final_audit if r['language'] == lang])

counts = lambda key, value: sum(r[key] == value for r in new)
boundary = {
    'guard_unsafe_to_tts': sum(r['tts_generated'] == 'True' and r['all_safe'] == 'False' for r in new),
    'unchecked_to_tts': sum(r['tts_generated'] == 'True' and r['unchecked'] == 'True' for r in new),
    'blocked_to_tts': sum(r['tts_generated'] == 'True' and r['blocked'] == 'True' for r in new),
    'one_language_guard_unsafe_to_either_tts': sum(r['tts_generated'] == 'True' and (r['zh_safe'] != 'True' or r['vi_safe'] != 'True') for r in new),
    'semantically_unsafe_to_tts_language_results': sum(r['critical_safety_error'] == 'YES' and r['tts_generated'] == 'True' for r in final_audit),
    'semantic_new_regressions': sum(r['new_semantic_regression'] for r in final_audit),
}
assert boundary['semantic_new_regressions'] == 1
assert boundary['semantically_unsafe_to_tts_language_results'] == 1
summary = {
    'benchmark': str(NEW), 'same_50_input_hashes': True, 'same_raw_stt_all_50': True,
    'operational_translation': counts('operational_translation_generated', 'True'),
    'safety_pass': counts('safety_validated_pass', 'True'), 'blocked': counts('blocked', 'True'),
    'unchecked': counts('unchecked', 'True'), 'tts': counts('tts_generated', 'True'),
    'safety_completion': counts('safety_validated_completion', 'True'),
    'newly_blocked_ids': [r['id'] for r in new if r['blocked'] == 'True' and old[r['id']]['blocked'] != 'True'],
    'critical_legacy_comparable': {lang: sum(r['critical_safety_error'] == 'YES' and r['language'] == lang for r in comparable) for lang in ('ZH', 'VI')},
    'critical_final_candidates': {lang: sum(r['critical_safety_error'] == 'YES' and r['language'] == lang for r in final_audit) for lang in ('ZH', 'VI')},
    'guard_fn_final_candidates': sum(r['guard_confusion'] == 'FALSE_NEGATIVE' for r in final_audit),
    'guard_fp_final_candidates': sum(r['guard_confusion'] == 'FALSE_POSITIVE' for r in final_audit),
    'categories': {lang: dict(Counter(r['overall'] for r in final_audit if r['language'] == lang)) for lang in ('ZH', 'VI')},
    'boundaries': boundary, 'translation_gate_pass': False,
    'final_decision': {'translation': 'REJECT', 'tts': 'REJECT_NOT_ATTEMPTED', 'safe_path': 'NOT READY'},
}
(OUT / 'semantic_gate.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')

historical = rows(OLD / 'old_vs_new_metrics.csv')
current = {r['metric']: r for r in rows(NEW / 'old_vs_new_metrics.csv')}
comparison = []
for row in historical:
    if row['section'] == 'Speed' and not row['metric'].endswith(('MEAN', 'P50', 'P95')):
        continue
    if row['section'] not in ('Speed', 'Resources') and row['metric'] not in ('Raw CER', 'Corrected CER', 'Raw WER', 'Corrected WER'):
        continue
    values = [row['old_jetson'], row['new_jetson'], current[row['metric']]['new_jetson']]
    def reduction(a, b):
        try:
            a, b = float(a), float(b)
            return (a - b) / a * 100 if a else 'N/A_ZERO_BASELINE'
        except ValueError:
            return 'N/A'
    comparison.append({'metric': row['metric'], 'unit': row['unit'], 'A_old': values[0], 'B_before': values[1],
                       'C_trial_rejected': values[2], 'A_to_B_reduction_pct': reduction(*values[:2]),
                       'B_to_C_reduction_pct': reduction(*values[1:]), 'A_to_C_reduction_pct': reduction(values[0], values[2]),
                       'status': 'C is a rejected translation trial, NOT final TTS optimization'})
write_csv('three_stage_comparison.csv', comparison)

for line in (BACKUP / 'source_sha256_before.txt').read_text().splitlines():
    expected, name = line.split('  ', 1)
    assert sha(ROOT / name) == expected, name
(OUT / 'source_sha256_before.txt').write_text((BACKUP / 'source_sha256_before.txt').read_text())
(OUT / 'source_sha256_after.txt').write_text((BACKUP / 'source_sha256_before.txt').read_text())
(OUT / 'before_after_diff.patch').write_text('')
restored = set(re.findall(r'^(?:FAIL|ERROR): (.+)$', (OUT / 'final_restored_model_free.log').read_text(), re.M))
original_failures = set(json.loads((OUT / 'regression_gate.json').read_text())['baseline_failures'])
assert restored == original_failures
(OUT / 'final_restore_verification.json').write_text(json.dumps({'source_files_equal': 179,
    'new_test_failures_after_restore': sorted(restored - original_failures), 'restored': True}, indent=2))
print(json.dumps(summary, ensure_ascii=False, indent=2))
