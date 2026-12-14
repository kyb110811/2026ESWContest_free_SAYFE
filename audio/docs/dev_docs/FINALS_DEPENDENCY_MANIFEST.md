# 결선 개발본 실행 의존성 매니페스트 (2026-11-05 15:50, 읽기 전용 확인)

개발본에는 아래 파일을 **복사하지 않았다**(대용량·바이너리, 원본 보호). `run_ui_finals.sh`가 `start_sayfe.env`의 `SAYFE_*`/`CONSTRUCTION_SAFETY_*` 변수로 `/home/user/construction_safety`(실제 런타임 트리)를 **읽기 전용 참조**한다. 심볼릭 링크: `venv_gpu`, `models/nllb_tokenizer` → 같은 트리(쓰기 대상 아님: pyc는 `PYTHONPYCACHEPREFIX`로 개발 캐시, HF/Torch 캐시도 `~/cache`).

## 1. 소스 비교
- `SAYFE_TEAM_COPY_20261103`(운영 소스) 대비 개발본 차이 = building 작업 파일뿐: `src/audio/{broadcast_mode,korean_auracast_output}.py`, `btd700_ipc.py`(신규), `src/events/fast_path_journal.py`, `src/safety/fast_path.py`, `src/sensors/{audio_event,vision_danger_event,vision_risk}_fast_path.py`, `src/ui/{broadcast_view,safety_web_final}.py`, `site_locations.json`, `scripts/ui_mic_controller.py`, `ui_preview.py`, 관련 tests/docs. STT/번역/TTS/Watchdog/gas/GPU Worker 코드는 **운영 소스와 동일**.
- `assets/`(긴급 음원 포함)는 운영 소스와 동일(diff 없음).
- 운영 소스(TEAM_COPY)는 `construction_safety`(10/31 트리)와도 다르다(Fast Path·Watchdog 등 신규 모듈은 TEAM_COPY에만 있음). 개발본 기준은 TEAM_COPY.

## 2. 외부 의존성 (원본 위치 · sha256)
| 항목 | 경로(construction_safety 기준) | sha256 |
|---|---|---|
| Whisper 모델 | `models/ggml-small.bin` | `1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b` |
| NLLB CT2 모델 | `models/nllb_600m_ct2_int8/model.bin` | `398726640cc2a02cc6a35277fa3cf2159ce8a1a66b48aa1b6c8837a47e3dd00c` |
| NLLB vocab | `models/nllb_600m_ct2_int8/shared_vocabulary.json` | `768aa4170693765cb4c62fc485ea4fd954cd3e5a44bc645d11d83f41f2393776` |
| NLLB config | `models/nllb_600m_ct2_int8/config.json` | `72901fbd8abd89fb5cf4a388f26fc681f5c4c58a1e1a88b30b879f107270e7ee` |
| NLLB tokenizer | `models/nllb_tokenizer/tokenizer.json` | `e316b82de11d0f951f370943b3c438311629547285129b0b81dadabd01bca665` |
| NLLB sentencepiece | `models/nllb_tokenizer/sentencepiece.bpe.model` | `14bb8dfb35c0ffdea7bc01e56cea38b9e3d5efcdcb9c251d6b40538e1aab555a` |
| CTranslate2 4.4.0 | `third_party/CTranslate2/install_jp6_cuda126/lib/libctranslate2.so.4.4.0` | `c97416076727d9b0a1cbcad513a6a0bf75836448906d7a0250fef2591dfee672` |
| whisper-server | `third_party/whisper.cpp/build_jp6_cuda126/bin/whisper-server` | `993d8a17a3aa16f6a2c73f7ddd7aca22387a33a4ff457118ca573047ad7ffee2` |
| Piper 엔진 | `piper_linux/piper/piper` | `b09560ec0aea67ac14da6de667df076a0baad7a427631188e8e674c0edce572c` |
| Piper 중국어 | `piper_models/zh_CN-huayan-medium.onnx` | `9929917bf8cabb26fd528ea44d3a6699c11e87317a14765312420be230be0f3d` |
| Piper 베트남어 | `piper_models/vi_VN-vais1000-medium.onnx` | `ec7c89e2c85f4d1edc24b6120c18aaf1bda614f06b511567eb9c7c0de15e2dab` |
| Piper 다국어 | `piper_models/tsukuyomi-chan-6lang-fp16.onnx` | `5289e9b6eaf21080803b7fe1c4dc85b5491d4c216121207a41df18dd5f68e5d7` |

## 3. 실행 환경 점검
- `venv_gpu`: flask 3.0.3, numpy 1.24.4, pyserial 3.5, ctranslate2 4.4.0(CUDA 장치 1개), sentencepiece, transformers 4.46.3, torch 2.4.1, bleak. 코드가 import하지 않는 onnxruntime/webrtcvad/faster_whisper는 없어도 됨.
- `ldd`: whisper-server, piper 모두 `not found` 없음.
- 긴급 음원(개발본 `assets/`): 굴착기 `fast_path/{ko,zh,vi}/worker_equipment_warning*.wav` 4.7/5.2/4.5 s, 가스 `gas_*_warning.wav` 5.0/4.3/3.7 s, 폭발음 `fast_path_candidates/{ko,zh,vi}/explosion_*_warning.wav` 8.3/6.1/5.9 s(주의: **후보 음원·초안 문구, 검수 미완료**). 폭발음 경로는 `SAYFE_FAST_PATH_CANDIDATE_DIR`(start_sayfe.env가 설정)가 필요.
- 아직 미검증(승인 필요): 실제 모델 로드·GPU 추론·Piper 합성·Whisper 서버 기동.
