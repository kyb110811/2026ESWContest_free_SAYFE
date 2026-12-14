# SAYFE Phase 3D — Thai persistent TTS worker

## Result

The isolated Thai Piper 1.8 runtime now has an optional persistent CPU worker and
client. It is not connected to the UI, GPU worker, audio queues, or broadcast
path. Thai remains translation/TTS capable but broadcast-disabled.

- Backup: `backup/th_persistent_worker_before_20261001_155618/`
- Final artifacts: `output/th_persistent_phase3d_20261001_160700/`
- IPC: Unix domain socket in a private mode-0700 temporary directory; socket is
  mode 0600. Requests and responses are one newline-delimited JSON object.
- Worker interpreter: isolated `third_party/piper_th_new/venv/bin/python -I -B`
- Provider: `CPUExecutionProvider`; no CUDA flag or GPU worker integration.
- Model and voice config were not modified.

## Startup and lifecycle

The client explicitly starts one worker. The worker imports Piper, loads the ONNX
voice, initializes TLTK by phonemizing the non-Verified fixture
`ทดสอบระบบเสียง`, binds the private socket, and only then emits `READY` to its
parent pipe. It does not synthesize or register a safety/Verified/Fast Path asset
during warm-up.

Final startup measurement:

| Stage | Seconds | RSS KiB |
|---|---:|---:|
| Piper import | 0.151626 | — |
| ONNX model load | 1.180336 | 137,036 |
| TLTK/phonemizer warm-up | 4.778785 | 491,108 |
| Worker internal start to READY | 6.115652 | 491,108 |
| Parent process start to READY | 6.170284 | 491,108 |

Startup timeout, per-request synthesis timeout, dead-process detection, explicit
restart, clean shutdown, malformed JSON rejection, and ordinary request failure
containment all passed. A 0.0001-second synthesis timeout produced no WAV, kept
the worker alive, and returned `synthesis_timeout`. After a forced process kill,
the client detected `worker_dead`, explicitly started a new PID, reached READY,
and synthesized a valid WAV. There is no automatic restart loop.

## Warm synthesis benchmark

All ten benchmark WAV files passed: 22,050 Hz, mono, PCM16, non-empty. Texts are
unverified synthesis fixtures and do not claim translation safety.

| Group | Pass | Request mean/min/max s | Synthesis mean/min/max s |
|---|---:|---:|---:|
| Same Thai sentence x5 | 5/5 | 0.627060 / 0.616109 / 0.651258 | 0.625623 / 0.614572 / 0.650078 |
| Five different Thai sentences | 5/5 | 0.439444 / 0.301130 / 0.571328 | 0.437907 / 0.299603 / 0.569720 |

Against the previous process-start-inclusive cold mean of 7.28 seconds, request
latency improved by about 11.6x for the repeated sentence and 16.6x for the five
different sentences. Output duration and size varied normally because Piper's
noise inputs are not deterministic.

## Memory

| Point | RSS KiB |
|---|---:|
| After model load | 137,036 |
| After TLTK warm-up | 491,108 |
| After first synthesis | 562,408 |
| After ten requests | 596,352 |

First-to-tenth growth was 33,944 KiB. RSS reached 596,352 KiB on request 6 and
remained exactly at that value through requests 7–10, so this ten-request run did
not show continuing growth after ONNX Runtime's working set reached its high-water
mark. This is a bounded short-run observation, not a long-duration leak proof.

## Regression

Real WAV-only legacy/fallback probes passed without playback:

| Path | Result | Wall s | Rate Hz |
|---|---:|---:|---:|
| ZH legacy Piper 1.2 | PASS | 0.757222 | 22,050 |
| VI legacy Piper 1.2 | PASS | 0.692127 | 22,050 |
| RU legacy Piper 1.2 | PASS | 0.724975 | 22,050 |
| TH standalone fallback Piper 1.8 | PASS | 7.338624 | 22,050 |

Model-free regression increased from 388 to 403 cases with 15 persistent-worker
contracts and passed **403/403**. The contracts cover isolation, capabilities,
no-overwrite behavior, malformed input, failure containment, timeout status,
dead-worker detection, and explicit shutdown.

## Files

Added:

- `src/tts/thai_persistent_worker.py`
- `src/tts/thai_persistent.py`
- `tests/test_thai_persistent_worker.py`
- `scripts/test_thai_persistent_worker.py`
- `docs/TH_TTS_PERSISTENT_PHASE3D_REPORT.md`

Modified:

- `scripts/test_ru_th_tts_model_free.py` (registers the 15 new model-free tests)

Unchanged by SHA-256 comparison: legacy Piper executable; Thai model/config;
standalone Thai and shared Piper wrappers; language capability source; NLLB;
Whisper; Guard; Verified; STT Recovery; KO/BTD700; FOREIGN_A/B; LEFT/RIGHT PCM;
nRF setup. No package was installed and no UI, microphone, playback, Auracast,
firmware build, or flash command was run.

Final capability remains:

```text
TH translation_supported=True
TH tts_supported=True
TH broadcast_supported=False
```
