# FP32 / FP16 / INT8 추론 속도 비교

기존 FP32·FP16 프로젝트 파일은 수정하지 않았다. 모든 생성 파일은 이 폴더에 있다.

## INT8 엔진

FP16 `.engine`은 이미 컴파일된 TensorRT 실행 계획이라 직접 재양자화할 수 없다. FP32와 FP16 엔진의 공통 YOLO26m 원본에서 내보낸 `SAYFE_yeongjun_FP32/models/yolo26m.onnx`를 **읽기 전용**으로 사용해 새 INT8 엔진을 빌드했다. 640×480, batch 1, TensorRT 10.3, INT8 활성화, FP16 폴백이다. 보정에는 저장된 실제 카메라 프레임 8장을 사용했다. `calibration.cache`와 원시 엔진 `.plan`을 보존했다.

TensorRT `layers.json`의 207개 레이어 중 155개가 Int8 입출력 형식을 사용하고, 그중 109개가 convolution 계열이다. 따라서 이 엔진은 단순히 FP16 엔진의 이름을 바꾼 것이 아니다. 보정 이미지가 8장뿐이어서 탐지 정확도나 안전성은 검증하지 않았다.

## 동일 조건 속도 측정

동일한 저장 카메라 프레임 8장을 사용했다. 각 엔진에 8프레임 준비 실행 후 CAM1·CAM2 프레임을 번갈아 **160프레임씩 3회**, 엔진당 총 480프레임 처리했다. 세 번의 순서를 바꿔 순서 영향을 줄였다. Ultralytics의 동일한 다중 레이블 후처리와 `imgsz=480×640`, confidence 0.25, classes Person/machinery, IoU 0.7을 사용했다. 처리 FPS는 두 카메라 프레임을 한 GPU에 차례로 입력한 결과이며, 각 카메라 FPS는 총 처리량의 절반이다. **실시간 카메라 캡처 FPS가 아니다.**

| 항목 | FP32 | FP16 | INT8 |
|---|---:|---:|---:|
| 엔진 파일 크기 | 96.45 MB | 44.66 MB | 23.71 MB |
| 모델 추론 시간, 프레임당 평균 | 78.32 ms | 16.87 ms | 10.65 ms |
| 탐지 호출 전체 시간, 프레임당 평균 | 88.77 ms | 29.20 ms | 22.53 ms |
| CAM1·CAM2 순차 입력 합계 FPS | 11.26 | 34.24 | 44.38 |
| CAM1 / CAM2 환산 FPS | 5.63 / 5.63 | 17.12 / 17.12 | 22.19 / 22.19 |

INT8은 이 측정에서 FP16보다 모델 추론이 약 1.58배 빠르고, 전체 호출은 약 1.30배 빠르며, 처리 FPS는 약 1.30배 높다. 파일 크기는 FP16보다 약 47% 작다.

측정 중 기존 `SAYFE_yeongjun_FP16/main.py` 서비스가 GPU에서 실행되고 있었다. 속도는 그 부하와 전력·온도 상태의 영향을 받는다. 특히 이번 FP32 값은 과거 실시간 운영 기록의 50.5ms/15.8FPS와 다르므로 두 실험값을 한 표에서 혼합하지 않았다. 모델별 Precision·Recall·mAP는 공통 정답셋으로 검증하지 않았다.

## 파일

- `yolo26m_480x640_int8.engine`: Ultralytics 메타데이터를 포함한 INT8 엔진
- `yolo26m_480x640_int8.plan`: 원시 TensorRT 엔진
- `calibration_images/`, `calibration.cache`: 보정 입력과 캐시
- `layers.json`: TensorRT 레이어 정보
- `comparison.json`: 3회 반복 원시 결과와 집계
- `build_int8.py`, `benchmark.py`: 재현용 스크립트
- `build.log`, `benchmark.log`, `layers.log`: 실행 로그

INT8은 속도 실험용이다. 보정셋과 검증셋이 충분하지 않아 현재 위험 판정 시스템에 투입할 정확도 근거가 없다.
