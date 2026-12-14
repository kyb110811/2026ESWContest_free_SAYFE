# SAYFE Phase 3B — Thai isolated runtime compatibility

1. Backup: `/home/user/construction_safety/backup/th_tts_isolated_before_20260930_142542/`. Source/scripts/tests/docs copied before edits; SHA-256 baseline recorded before runtime changes. Pre-existing isolated venv also copied before the successful dependency installation.
2. Architecture: `aarch64` (`uname -m`). System Python 3.10.12 reused as interpreter, not modified.
3. Method: independent Python venv and subprocess `python -I -B -m piper`, CPUExecutionProvider. PYTHONPATH/PYTHONHOME/LD_LIBRARY_PATH/LD_PRELOAD removed for Thai subprocess. ZH/VI/RU remain legacy CLI calls.
4. Runtime: `/home/user/construction_safety/third_party/piper_th_new/venv/`. It already existed at task start; not newly recreated. `include-system-site-packages=false`; native wheel tags include cp39-abi3-manylinux2014_aarch64. No system/venv_gpu/apt/CUDA changes required.
5. Versions: Piper 1.8.0, ONNX Runtime 1.23.2, TLTK 1.10. Initial Thai attempts failed due to undeclared TLTK dependency `requests`. Installed only requests 2.34.2 and its dependencies certifi 2026.7.22, charset-normalizer 3.5.2, idna 3.20, urllib3 2.8.0 into this isolated venv. `pip check`: No broken requirements found. Exact full versions: `third_party/piper_th_new/requirements.lock.txt`.
6. Legacy Piper: `/home/user/construction_safety/piper_linux/piper/piper`, version 1.2.0, SHA-256 unchanged. Bundled legacy libraries, voice files/configs, worker source and ZH/VI/RU command construction unchanged. Only Thai dispatch added to independent WAV API.
7. Final independent Thai smoke: 5/5 PASS, mean process-start-inclusive wall time **7.281345 s**. Five initial failed probes are preserved separately in `thai_smoke.json`; successful rerun in `retry/results.json`. All texts are unverified synthesis fixtures, not safety translations.
8. WAV: all 22050 Hz, mono, PCM16, nonzero samples.

| Probe | Success | Wall s | Duration s | Bytes |
|---|---|---:|---:|---:|
| TH 1 | PASS | 7.348154 | 3.088254 | 136236 |
| TH 2 | PASS | 7.320057 | 3.959002 | 174636 |
| TH 3 | PASS | 7.201904 | 3.181134 | 140332 |
| TH 4 | PASS | 7.062970 | 2.101406 | 92716 |
| TH 5 | PASS | 7.473639 | 1.602177 | 70700 |

Successful probes exit 0. stderr contains an ONNX Runtime GPU-discovery warning about `/sys/class/drm/card0/device/vendor`; CPU synthesis succeeds. No CUDA provider requested. Full stderr is in results.json. Native-language pronunciation was not reviewed; WAV validity does not establish safety or pronunciation quality.

9. TH capability: translation_supported=True, tts_supported=True. Dedicated `src/tts/piper_th_wav.py` called from `src/tts/piper_wav.py` only for TH. Additional real dispatch smoke PASS.
10. TH broadcast_supported=False. RU/TH broadcast gates return broadcast_pending, all_safe=False. FOREIGN_A/B assignments, LEFT/RIGHT queues and Fast Path remain blocked for TH. No Thai Verified entry or Fast Path asset created.
11. Legacy ZH/VI/RU WAV smoke passed both before and after dispatch integration. Final results:

| Language | Result | Wall s | Rate Hz | Duration s |
|---|---|---:|---:|---:|
| ZH | PASS | 0.705625 | 22050 | 2.080816 |
| VI | PASS | 0.687267 | 22050 | 1.860227 |
| RU | PASS | 0.718846 | 22050 | 2.162086 |

12. Full model-free regression: baseline **385/385 PASS**, final **388/388 PASS**. The existing 385 cases remain, with Thai capability/block-status expectations updated. Three added tests exercise subprocess isolation, failure containment, and no-overwrite/input validation. Existing zero-TTS/zero-PCM-put and all_safe=False assertions retained. Run: `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. venv_gpu/bin/python scripts/test_ru_th_tts_model_free.py`. Logs: `baseline_model_free.log`, `model_free.log`. Any broadcast banner in these logs comes from mocked process tests; no real broadcast was started.
13. Invariance: SHA-256 checked **29270** existing files. Exactly 5 expected source/test files changed, no missing files (see `invariance.json`). NLLB model/tokenizer and engine, Whisper model/server, existing Piper tree, ZH/VI/RU/TH model/config files, venv_gpu, system Python executable, dpkg package database, Guard, Verified, STT Recovery, KO->BTD700, foreign-slot and LEFT/RIGHT PCM code, nRF setup and BIG/BIS/LC3 code, existing assets/data unchanged. CUDA symlink remains /usr/local/cuda-12.6; Jetson release recorded in environment_before.txt. No firmware command or hardware state probe was run, so nRF invariance is based on no hardware actions and unchanged host setup/code, not a live firmware readback.

## Files changed or added

- Added: `src/tts/piper_th_wav.py`, `scripts/test_th_isolated_standalone.py`, this report, runtime README and requirements lock.
- Modified: `src/tts/piper_wav.py` (Thai dispatch only), `src/translation/language_support.py` (standalone Thai capability), `tests/test_piper_wav.py`, `tests/test_foreign_slots.py`, `tests/test_translation_candidates.py`, `docs/LANGUAGE_CONFIGURATION.md`.
- Installed new packages only inside `third_party/piper_th_new/venv`; existing runtime files in the baseline hash remained unchanged.
- Artifacts: `/home/user/construction_safety/output/th_tts_isolated_20260930_142542/`.

UI, playback, microphone, actual Auracast, nRF setup and firmware operations were not executed. No TH audio was routed to FOREIGN_A/B or LEFT/RIGHT. No Thai Fast Path or Verified translation was generated.

## Runtime research

Official [Piper v1.8.0 release](https://github.com/OHF-Voice/piper1-gpl/releases/tag/v1.8.0) introduces Thai phonemization through the `th` extra. [Official setup.py](https://github.com/OHF-Voice/piper1-gpl/blob/main/setup.py) documents TLTK's undeclared requests/pandas dependencies. [PyPI 1.8.0](https://pypi.org/project/piper-tts/1.8.0/) provides runtime distribution details. Local wheel metadata confirms aarch64 compatibility. Existing model card requires Piper >=1.8; its model/config were not edited.
