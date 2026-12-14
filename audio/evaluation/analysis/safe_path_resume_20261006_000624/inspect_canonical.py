import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
folder = ROOT / 'benchmark/comparison/20261006_000926'
old = {r['id']: r for r in csv.DictReader((ROOT / 'benchmark/comparison/20261004_230109/new_jetson_results.csv').open(encoding='utf-8-sig'))}
records = json.loads((folder / 'semantic_candidates.json').read_text())
rows = list(csv.DictReader((folder / 'new_jetson_results.csv').open(encoding='utf-8-sig')))
assert len(records) == len(rows) == 50
for row, record in zip(rows, records):
    assert row['id'] == record['id']
    # translate_dual_safe checks the joined final candidate immediately before
    # rechecking the raw candidate. Retain the exact final pre-withholding text.
    final = record['validations'][-2]
    t = record['pipeline']['translation']
    assert final['validation'] == t['safety_validation']
    print(row['id'], 'BLOCK' if row['blocked'] == 'True' else 'PASS',
          'guards=' + row['zh_safe'] + '/' + row['vi_safe'],
          'changed=' + str(any(row[k] != old[row['id']][k] for k in ('translation_zh', 'translation_vi', 'blocked', 'stt_raw'))))
    print('KO:', row['reference_ko'])
    print('STT:', row['stt_raw'], '=>', row['processed_ko'])
    print('ZH:', final['zh'])
    print('VI:', final['vi'])
    print('MISSING:', final['validation']['zh_missing'], final['validation']['vi_missing'])
