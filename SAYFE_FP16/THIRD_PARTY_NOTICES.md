# Third-party notices

이 저장소에는 아래 구성요소의 소스, 바이너리, 가중치가 포함되지 않습니다. 코드가 import하거나 실행 중에 사용하는 구성요소입니다.
각 라이선스 전문은 해당 배포본을 따릅니다. 아래 표기는 2026-12-14에 Jetson 환경에서 확인한 내용입니다.

| 구성요소 | 용도 | 라이선스 | 비고 |
|---|---|---|---|
| Ultralytics (8.4.173) | YOLO 추론, `multilabel_predictor.py`가 `DetectionPredictor`를 상속 | AGPL-3.0 (상용은 Enterprise License 별도) | 공개 저장소에 이 코드를 배포할 때 AGPL 의무를 확인해야 함 |
| YOLO26m 가중치 / TensorRT 엔진 | 객체 탐지 모델 | Ultralytics 라이선스를 따름 | 저장소에 포함하지 않음 |
| PretrainedSED (fschmid56/PretrainedSED, commit `1aa47e482f7e89904cba2338999345025d8b4e36`) | 음향 이벤트 탐지 모델 코드, `frame_mn06_strong_1` 체크포인트 | MIT (Copyright (c) 2024 Florian Schmid) | `AudioDetection/vendor/`에 있었으나 수정 사항이 없어 제외. `AudioDetection/bootstrap.py`가 이 commit을 받음 |
| torchaudio 2.8.0 | 음향 전처리 | BSD-2-Clause | `AudioDetection/.deps/`에 있었으나 제외 |
| PyTorch 2.8.0 / torchvision 0.23.0 | 추론 런타임 | BSD-3-Clause | |
| NVIDIA TensorRT 10.3 / CUDA (JetPack) | GPU 추론 | NVIDIA 독점 라이선스 | 재배포하지 않음 |
| OpenCV | 카메라 캡처, Homography, JPEG | Apache-2.0 | |
| NumPy | 수치 연산 | BSD-3-Clause | |
| Flask / Werkzeug / Jinja2 | 웹 서버 | BSD-3-Clause | |
| psutil | 자원 측정 | BSD-3-Clause | |
| bleak | BLE 통신 | MIT | |

웹 UI의 JavaScript와 CSS는 이 프로젝트에서 직접 작성했으며, 외부 프론트엔드 라이브러리나 CDN을 쓰지 않습니다.
