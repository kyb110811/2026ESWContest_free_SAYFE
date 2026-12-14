# SAYFE Phase 4A — RU/TH nRF5340 technical routing test

## Scope and result

This phase tested transport only. It did not authorize RU/TH safety broadcast,
modify device configuration, or add Verified/Fast Path content.

- Backup: `backup/ru_th_nrf_test_before_20261001_161958/`
- Final result: `output/ru_th_nrf_phase4a_20261001_163100/results.json`
- ALSA device: `plughw:CARD=Audio,DEV=0`
- Detected hardware: Nordic Semiconductor nRF5340 USB Audio, ALSA id `Audio`
- Diagnostic card number during this run: 1 (not used for playback selection)

All three mappings passed byte-level channel separation and actual PCM transport.
Both queues drained, both slots reached the existing playback write path, `aplay`
remained alive, and there was no queue overflow or playback-process error.

The strict no-underrun criterion did **not** pass. ALSA reported `XRUN` in every
test only after both queues reached zero. The active audio implementation was not
changed in this phase.

## Input audio

Only general, unverified synthesis fixtures were used:

- RU: legacy Piper 1.2, WAV ready in 0.696018 s
- ZH: legacy Piper 1.2, WAV ready in 0.663275 s
- VI: legacy Piper 1.2, WAV ready in 0.665900 s
- TH: persistent isolated Piper 1.8; READY in 6.112512 s and WAV request in
  0.655185 s (worker synthesis 0.653723 s)

All source WAV files were mono PCM16 at 22,050 Hz. Existing
`wav_to_pcm_chunks()` performed conversion to the production nRF stream format:
48,000 Hz, stereo, S16_LE, 20 ms frames.

## Routing tests

| Test | LEFT / FOREIGN_A | RIGHT / FOREIGN_B | Byte separation | Both PCM writes | Queue completion | Overflow | ALSA result |
|---|---|---|---:|---:|---:|---:|---|
| A | RU | VI | PASS | PASS | PASS | none | RUNNING, terminal XRUN |
| B | ZH | TH | PASS | PASS | PASS | none | RUNNING, terminal XRUN |
| C | RU | TH | PASS | PASS | PASS | none | RUNNING, terminal XRUN |

The in-memory preflight used the same `AuracastPlaybackQueue` mixer and existing
slot API. Deinterleaved LEFT bytes matched the complete non-silent FOREIGN_A
chunk sequence, and RIGHT bytes matched FOREIGN_B in all tests. The actual device
run then used the same queue with its production `aplay` path.

The production queue continues to label diagnostic events as ZH/VI because the
default assignment was deliberately left unchanged. In this test-only harness,
the WAV payload placed into each physical slot is recorded separately in
`mapping` and `expected_channels`.

## XRUN observation

| Test | RUNNING observed | XRUN time | Pending at XRUN |
|---|---:|---:|---|
| A | 0.503 s | 2.627 s | A=0, B=0 |
| B | 0.507 s | 3.623 s | A=0, B=0 |
| C | 0.507 s | 3.623 s | A=0, B=0 |

This localizes the observed underrun to end-of-utterance behavior: the current
consumer waits when both queues are empty, while the already-open `aplay` process
receives no further PCM. There was no XRUN state while queued PCM remained in
these measurements. This report does not claim that receiver audio is free of
clicks or dropouts; that requires human listening.

## Policy and invariance

Before and after the test:

```text
DEFAULT FOREIGN_A=zh
DEFAULT FOREIGN_B=vi
RU broadcast_supported=False
TH broadcast_supported=False
```

The Phase 4A harness routes WAV files directly by physical test slot. It never
constructs a non-default operational assignment and never changes environment
slot variables or capability gates. Thai worker clean shutdown passed; no Phase
4A worker or nRF `aplay` process remained after testing.

SHA-256 checks passed for Piper executables, RU/TH models/configs, and all active
audio/capability/Piper sources. Only the model-free test aggregator changed among
pre-existing source files. Model-free regression passed **413/413**.

No UI, microphone, serial `nac` command, nRF setup, firmware build/flash,
BIG/BIS/LC3 change, BTD700 change, NLLB/Whisper change, Guard/Verified/Recovery
change, or Fast Path asset operation occurred.

## Manual receiver checks still required

If the three tests are replayed with an Auracast receiver, the user must verify:

1. Test A: Russian on LEFT and Vietnamese on RIGHT.
2. Test B: Chinese on LEFT and Thai on RIGHT.
3. Test C: Russian on LEFT and Thai on RIGHT.
4. Language identity, channel isolation, continuity, end-of-sentence behavior,
   clicks, and audible dropouts.

## Files

Added:

- `scripts/test_ru_th_nrf_routing.py`
- `tests/test_ru_th_nrf_routing.py`
- `docs/RU_TH_NRF_PHASE4A_REPORT.md`

Modified:

- `scripts/test_ru_th_tts_model_free.py` (registers 10 Phase 4A contracts)

The active audio, slot, capability, TTS, UI, and device setup files were not
modified.
