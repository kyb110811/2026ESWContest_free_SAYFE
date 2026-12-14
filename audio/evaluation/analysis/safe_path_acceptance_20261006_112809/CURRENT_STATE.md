# CURRENT_ACTIVE preservation

CURRENT_ACTIVE
= 이전 미채택 candidate + N14 후속 수정이 남아 있는 상태
= 이번 acceptance baseline으로 사용하지 않음

The active production tree was inspected read-only and was not restored or patched.
The three active files that differ from the designated backup, plus the active
candidate test and regression runner, are preserved under `entry/`.

## SHA state

- Designated reference: `backup/safe_path_final_before_20261005_235541/source_sha256_before.txt`
- Matching files: 176/179
- Different files:
  - `src/stt/construction_stt_recovery.py`
  - `src/translation/safety_guard.py`
  - `src/translation/safety_fallback.py`
- Full active manifest: `current_active_source_sha256.txt`
- Reference check log: `current_active_backup_check.txt`
- Unified backup-to-active patch, including the two extra candidate files:
  `current_active_vs_backup.patch`

## Regression state

- Command: `PYTHONPATH=. PYTHONDONTWRITEBYTECODE=1 venv_gpu/bin/python scripts/test_safe_path_final_model_free.py`
- Result: 525/529 PASS; 4 FAIL
- Machine-readable result: `current_active_regression.json`
- Full log: `current_active_regression.log`

The four failures are the same known historical identity/general-policy failures
reported by the prior run. No active production file was changed while producing
these preservation artifacts.
