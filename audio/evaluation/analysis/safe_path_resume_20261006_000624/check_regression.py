import json
import re
from pathlib import Path

root = Path(__file__).resolve().parent
def failures(name):
    return set(re.findall(r'^(?:FAIL|ERROR): (.+)$', (root / name).read_text(), re.M))
baseline = failures('baseline_model_free.log')
candidate = failures('candidate_model_free.log')
expected = {
    'test_legacy_nllb_functions_and_runtime_configuration_unchanged (test_translation_candidates.RemovedLanguageTests)',
    'test_default_process_gold_and_general_results_match_backup (test_foreign_slots.RuntimeSlotTests)',
    'test_ko_source_and_setup_commands_unchanged (test_foreign_slots.SlotDefinitionTests)',
    'test_nllb_pcm_safety_and_ko_files_unchanged (test_piper_wav.PiperWavTests)',
}
result = {'baseline_failures': sorted(baseline), 'candidate_failures': sorted(candidate),
          'new_failures': sorted(candidate - baseline),
          'functional_safety_failures': sorted(candidate - expected),
          'gate_pass': candidate <= baseline and baseline <= expected}
(root / 'regression_gate.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result, indent=2))
assert result['gate_pass']
