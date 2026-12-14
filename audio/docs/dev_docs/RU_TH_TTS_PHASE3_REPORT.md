# SAYFE Phase 3: RU/TH Piper standalone TTS

## 결과

RU: `tts_supported=True`, `broadcast_supported=False`.
TH: `tts_supported=False`, `broadcast_supported=False`.
RU/TH translation_supported=True 유지. RU는 WAV 파일 생성만 활성화했고 TH는 실패 상태를 유지했다. UI/Auracast 방송 선택은 활성화하지 않았다.

백업: `/home/user/construction_safety/backup/ru_th_tts_before_20260929_172252`.

## 후보와 선정 근거

공식 `rhasspy/piper-voices/voices.json`을 확인했다. RU medium 후보는 denis/dmitri/irina/ruslan, TH는 tsync2-medium 하나이다. 각 언어에서 ONNX 하나만 다운로드했다.

- RU `ru_RU-dmitri-medium`: single-speaker medium, 22,050 Hz, config Piper 1.0.0/espeak ru. 기존 1.2.0 binary의 구형 phonemizer와 호환 가능성이 높고 모델 카드의 데이터셋 라이선스가 CC0이므로 선택.
- TH `th_TH-tsync2-medium`: single-speaker medium, 22,050 Hz, config Piper 1.8.0/phoneme_type thai. 공식 목록의 유일한 TH 후보이다. 모델 카드가 Piper 1.8 이상을 요구하며 데이터셋 라이선스는 CC BY-NC-SA 3.0 (non-commercial).
- 라이선스 표기는 **각 모델 카드의 Dataset 섹션**에 명시된 것을 구분해 기록했다. 저장소 전체의 MIT 배지를 개별 음성/학습 데이터의 무제한 사용 허가로 해석하지 않았다.

공식 출처:
- [RU model card](https://huggingface.co/rhasspy/piper-voices/blob/main/ru/ru_RU/dmitri/medium/MODEL_CARD)
- [TH model card](https://huggingface.co/rhasspy/piper-voices/blob/main/th/th_TH/tsync2/medium/MODEL_CARD)
- [Official voice index](https://huggingface.co/rhasspy/piper-voices/blob/main/voices.json)

저장 위치는 `models/piper_ru/`, `models/piper_th/`. 각각 ONNX, ONNX JSON, MODEL_CARD만 저장했다. 기존 ZH/VI 파일은 덮어쓰지 않았다. 공식 index의 size/MD5와 다운로드 파일을 대조했고 로컬 SHA-256도 `download_manifest.json`에 보존했다. TH 실패 모델은 원본 그대로 비활성 보존하며 config를 억지로 수정하지 않았다.

## 기존 binary와 실제 실행

`piper_linux/piper/piper --version`: **1.2.0**. 기존 shared libraries와 binary 그대로 사용.
`--model MODEL --config CONFIG --output_file WAV`, stdin UTF-8 text, 기존 LD_LIBRARY_PATH 규약 재사용. sample rate를 강제로 재설정하거나 PCM routing/resampler에 연결하지 않았다.

직접 smoke는 wrapper 연결 전에 실행했다. RU/TH 각각 일반 문장 3개 + 짧은 안전 표현 2개. 안전 표현은 합성 시험용이며 Verified/Guard/Fast Path에 등록하지 않았다. ZH/VI는 각 1문장으로 기존 voice 실행 확인.

| 언어 | 문장 | 종류 | 성공 | wall sec | Hz | duration sec | bytes | exit |
|---|---:|---|---|---:|---:|---:|---:|---:|
| RU | 1 | general | True | 0.722 | 22050 | 2.220 | 97952 | 0 |
| RU | 2 | general | True | 0.720 | 22050 | 2.371 | 104608 | 0 |
| RU | 3 | general | True | 0.698 | 22050 | 2.139 | 94368 | 0 |
| RU | 4 | safety_audio_fixture_unverified | True | 0.627 | 22050 | 1.361 | 60064 | 0 |
| RU | 5 | safety_audio_fixture_unverified | True | 0.668 | 22050 | 1.802 | 79520 | 0 |
| TH | 1 | general | False | 0.222 | — | — | 0 | -6 |
| TH | 2 | general | False | 0.215 | — | — | 0 | -6 |
| TH | 3 | general | False | 0.214 | — | — | 0 | -6 |
| TH | 4 | safety_audio_fixture_unverified | False | 0.216 | — | — | 0 | -6 |
| TH | 5 | safety_audio_fixture_unverified | False | 0.216 | — | — | 0 | -6 |
| ZH | 1 | general | True | 0.682 | 22050 | 2.046 | 90272 | 0 |
| VI | 1 | general | True | 0.678 | 22050 | 1.918 | 84640 | 0 |

RU wall 평균 **0.687초** (0.627~0.722초, 프로세스 시작/모델 load 포함). PCM mono 16-bit/22,050 Hz, duration 1.361~2.371초, 비어 있지 않고 non-silent. full-scale sample은 파일당 0~1개로 관측했다. 이는 파형 측정값이며 청감 clipping이나 발음 품질의 판정은 아니다.

TH **0/5**, 평균 **0.217초**에 종료, WAV 미생성. returncode=-6 (SIGABRT), 오류:
`Phonemes must be one codepoint (phoneme id map)`.
`aɪ` 다중 codepoint phoneme ID를 기존 binary가 처리하지 못했다. 모델의 >=1.8 요구와 기존 1.2.0 불일치가 확인됐다. binary/package/config 변경 없이 중단했고 tts_supported=False 유지. 실패 시험에서 child process core dump는 비활성화했다.

발음/언어 품질은 원어민 검증 전이다. WAV를 스피커/BTD700/nRF로 재생하지 않았다. 생성 성공을 안전 번역 검증 완료로 해석하지 않는다.

## wrapper 및 capability

신규 `src/tts/piper_wav.py:synthesize_wav(language, text, output_wav)`는 기존 Piper WAV CLI 규약을 재사용하는 독립 파일 생성 wrapper이다. ZH/VI의 기존 worker 함수와 voice 경로/CLI 인자는 그대로 유지한다. RU 경로는 models/piper_ru, TH 경로는 models/piper_th로 분리된다.

- 실제 wrapper 추가 검증: RU wav_ready 0.700초, ZH 0.672초, VI 0.662초. TH는 subprocess 0회, unsupported_tts, 파일 없음.
- 실패/timeout/missing model/기존 output/잘못된 WAV는 구조화된 오류로 반환. 기존 WAV를 덮어쓰지 않는다.
- 반환에는 all_safe=False, verified_translation_used=False, broadcast_supported=False를 유지한다.
- `language_support.get_language_capabilities()`가 현재 독립 TTS capability의 기준이다. TEXT_ONLY_LANGUAGES=(th,), BROADCAST_DISABLED_LANGUAGES=(ru,th).
- 방송 진입점은 TTS capability와 별도로 검사: RU→broadcast_pending, TH→unsupported_tts. UI API, controller/worker main, worker TTS 진입점, 슬롯/Fast Path 차단을 회귀 검증했다. 호출 가능한 독립 RU wrapper가 존재해도 broadcast worker의 run_one_tts/streaming에는 RU를 연결하지 않는다.
- NLLB 엔진은 요청에 따라 바이트 동일하게 보존했다. `translate_text_batch()`의 기존 `tts_status`는 이 텍스트 API가 음성 처리를 제공하지 않는 기존 계약이다. 전역 TTS 가용성 판단에는 이 필드를 쓰지 말고 `get_language_capabilities()`를 사용한다.

## 회귀 및 불변

수정 전 375/375 PASS. 수정 후 **385/385 PASS** (기존 375개와 신규 wrapper 테스트 10개). RU broadcast_pending/TH unsupported_tts로 바뀐 기대 상태만 기존 차단 테스트에 반영했고, TTS 0/PCM put 0/All safe=False assertion은 유지했다.

실행: `PYTHONPATH=. venv_gpu/bin/python scripts/test_ru_th_tts_model_free.py`.

기존 모델/tokenizer/Piper 바이너리·라이브러리/data 473개 SHA-256/size/mtime 동일. NLLB 엔진·mapping, Whisper, ZH/VI voice, Guard/Verified/Recovery, Fast Path, KO 출력, Auracast PCM, nRF setup 파일 바이트 동일. FOREIGN_A/B 정의/default A=ZH/B=VI는 유지하고 슬롯의 방송 차단 상태만 별도 capability에 맞춰 분리했다. BIG/BIS/LC3/PCM sample/frame/layout을 변경하지 않았다.

UI 서버/마이크/실제 Auracast 방송/serial setup/firmware build/flash 실행 없음. JetPack/CUDA/Python/venv/CT2/NLLB/Whisper/Piper binary 변경 없음. apt/pip 설치나 새 framework 없음.

## 증적

`output/ru_th_tts_phase3/`:
- `standalone/results.json`, `standalone/*.wav`, `standalone.log`: 각 문장, wall time, native rate/duration/size, exit/stderr, RMS/peak/full-scale count.
- `wrapper/results.json`, `wrapper/*.wav`: 독립 wrapper 검증.
- `model_free.log`, `baseline_model_free.log`: 테스트.
- `voices.json`, `ru_card`, `th_card`, `th_config.json`, `download_manifest.json`: 공식 metadata 및 다운로드 증거.
- `verification.json`, `changes.patch`: 불변 검사 및 source 변경.
