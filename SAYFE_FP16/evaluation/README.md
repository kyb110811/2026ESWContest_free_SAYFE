# 시험평가 기록 (evaluation/)

이 폴더의 파일들은 원래 Jetson 홈 디렉터리(`~/eval2`, `~/final_eval` 등)에 있었습니다. 프로젝트 폴더 밖에 있었기 때문에 최초 백업 ZIP에는 빠져 있었습니다.
각 하위 폴더에는 `benchmark.py`(평가 코드), `README.md`(방법과 결과표), `report.json`(집계), `scenes.json`(장면 배치)을 보존했습니다. 장면 후보 파일이 있었던 평가는 `candidate_scenes.json`도 함께 넣었습니다.
합성 이미지(`images/`), 사례별 CSV, 예측 JSON은 용량 때문에 넣지 않았습니다.

## 주의 사항

- 모두 **합성 시뮬레이션**입니다. 실제 카메라 영상이나 YOLO 추론 결과가 아니며, 탐지 정확도나 현장 안전성을 검증한 것이 아닙니다.
- `benchmark.py`는 `ROOT.parent/'SAYFE_yeongjun_FP16'`와 `ROOT.parent/'SAYFE_yeongjun_FP16_copy'`의 `ground`·`risk` 모듈을 직접 불러와 두 버전을 비교합니다. 이 저장소의 폴더 구조로는 그대로 다시 실행할 수 없습니다. `FP16_copy`는 비교용 변형 버전이며 이 저장소에 포함되지 않았습니다.
- 평가는 2026-11-05에 실행됐습니다. 최종본의 `risk.py`(11-06 00:29)와 `state.py`(11-06 05:36)는 그 뒤에 수정됐습니다. 따라서 결과 수치는 **평가 당시 코드** 기준입니다.
- 정답 정의(25cm 원 / 22×14cm 점유 사각형), 확장 픽셀(23px / 35px), 가림·누락 확률 같은 조건은 평가마다 다릅니다. 각 README에서 확인하세요.

## 평가 목록 (실행 순서)

| 폴더 | 내용 (각 README 요약) |
|---|---|
| `fp16_logic_eval` | 200장면, 사람 3명. 25cm 원을 정답으로 한 판정 로직 비교 |
| `eval2` | 500장면, 사람 1~3명. 두 카메라 결합 판정 |
| `eval3_solo` | 500장면. 단일 카메라 박스 판정과 2D Ground 정답 비교 |
| `final_eval` | 1,000장면을 두 카메라 결합 / CAM1 단독 / CAM2 단독으로 평가 |
| `final_eval_aligned` | 평가 코드만 남아 있음(결과 파일 없음) |
| `final_eval_bbox_truth` | 정답을 굴착기 바닥 점유 사각형으로 변경. 35px 확장 조건 |
| `final_final_eval` | 카메라별 가림(55% 이상 덮이면 미검출) 반영 |
| `final_final_eval2` | 두 카메라 사각지대를 제외한 장면만 평가 |
| `final_final_eval3` | 카메라별 사람 탐지 누락 5% 추가 |
| `final_no_excavator` | 굴착기 탐지 누락 5% 추가 |
| `int8_speed_compare` | FP32 / FP16 / INT8 TensorRT 엔진 추론 속도 비교(엔진, 보정 이미지, 캐시 제외) |
