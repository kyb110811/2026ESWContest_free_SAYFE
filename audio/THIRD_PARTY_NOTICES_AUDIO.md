# Audio 모듈 외부 소프트웨어·모델 고지

이 폴더의 소스는 아래 외부 소프트웨어를 **호출·사용**하지만 **포함(재배포)하지 않습니다**. 라이선스는 설치된 패키지 메타데이터(2026-12-14 읽기 전용 확인) 또는 업스트림 공개 정보 기준이며
공식 라이선스 원문을 대체하지 않습니다. 모델·바이너리의 정확한 배포 조건은 사용자가 직접 확인해야 합니다. 저장소 전체 고지는 루트 `THIRD_PARTY_NOTICES.md`를 함께 보십시오.

## Python 패키지 (패키지 메타데이터 확인, 저장소에 미포함)

| 패키지 | 버전 | 라이선스(메타데이터) | 용도 |
|---|---|---|---|
| Flask / Werkzeug / Jinja2 / click / MarkupSafe / itsdangerous | 3.0.3 / 3.0.6 / 3.1.6 / 8.1.8 / 2.1.5 / 2.2.0 | BSD-3-Clause 계열 | 웹 UI |
| blinker | 1.8.2 | MIT | Flask 의존 |
| NumPy | 1.24.4 | BSD-3-Clause | PCM/WAV 처리 |
| PyTorch / torchaudio | 2.4.1 | BSD 계열 | Silero VAD 실행 |
| silero-vad | 6.2.1 | MIT | 발화 구간 검출 |
| bleak | 0.22.3 | MIT | Gas ESP32-C3 BLE |
| pyserial | 3.5 | BSD | nRF5340 shell |
| CTranslate2 (Python/C++) | 4.4.0 | MIT | NLLB 추론(CUDA) |
| transformers / tokenizers / huggingface_hub / safetensors | 4.46.3 / 0.20.3 / 0.36.2 / 0.5.3 | Apache-2.0 | NLLB tokenizer 로드 |
| sentencepiece | 0.2.0 | Apache-2.0 | tokenizer |

## 모델·실행 파일 (저장소에 미포함, 시연 장비에서 읽기 전용 참조)

| 구성요소 | 용도 | 비고 |
|---|---|---|
| whisper.cpp `whisper-server` + `ggml-small.bin` | 한국어 STT | whisper.cpp는 MIT. 모델 가중치의 정확한 출처·조건은 별도 확인 필요 |
| NLLB-200-distilled-600M (CTranslate2 int8 변환) | 한국어→중국어/베트남어 번역 | 원 모델 카드는 CC-BY-NC-4.0 표시 — **비상업 조건 검토 필요** |
| Piper + `zh_CN-huayan-medium`, `vi_VN-vais1000-medium` | 중국어·베트남어 TTS | 실행 파일 fork와 각 ONNX 음성의 라이선스가 다를 수 있어 일괄 확정하지 않음 |
| `assets/fast_path/**/*.wav` (기존 main에 이미 공개된 6개만 유지) | 사전 합성된 경고 음원 | Piper 등으로 생성한 것으로 보이나 **음성 모델의 배포 조건이 확인되지 않음** — 기존 공개분에 대해 팀의 확인 필요. 폭발음·사이렌 후보와 추가 경고 WAV는 신규 공개에서 제외 |
| Nordic nRF Connect SDK / Zephyr (nRF5340 Audio DK 펌웨어) | Auracast 송신 | 펌웨어는 포함하지 않음. 이 코드는 시리얼 shell(`nac …`)과 USB Audio로만 연동 |
| Sennheiser BTD700 | 한국어 방송 수신/송출 USB 장치 | 제조사 장치. 이 코드는 ALSA 출력만 사용 |

## 시스템 도구 (패키지 관리자 설치)
ALSA `arecord`/`aplay`, `lsof`, BlueZ, `bubblewrap`(격리 테스트 러너), `gjs`(UI JS 테스트).

## 포함하지 않은 항목
`dependencies/python`(시험용으로 복사해 둔 Flask 등 사본), `venv_gpu`, 모델 가중치, Piper/whisper 바이너리, HF/Torch 캐시는 재배포 권한 또는 용량 문제로 제외했습니다.
