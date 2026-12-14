# eval3_solo: 2D Ground 정답과 단일 카메라 박스 판정 비교

이전 eval3_solo 결과를 삭제하고 다시 만들었다. FP16·FP16_copy의 기존 파일은 수정하지 않았다.

## 방법

```bash
python3 benchmark.py --count 500 --seed 20261107
```

장면 500개에 굴착기 1개와 사람 1~3명을 **실제 바닥 좌표(Ground XY)**에 먼저 무작위로 배치했다. 정답은 사람 위치가 굴착기 중심에서 **25cm 이내면 DANGER**다. 각 장면은 CAM1 또는 CAM2 **한 대만** 골라 예측했다(CAM1 235장, CAM2 265장). 선택된 카메라에서 프로젝트의 `calibration/CAM*.json` 호모그래피 역변환으로 Ground 위치를 영상 좌표에 투영하고, 합성 바운딩 박스를 만들었다. 그 박스를 각 버전의 `expanded_excavator_boxes`와 `assess_camera`에 넣었다. 영상 판정은 굴착기 박스를 23px 확장한 범위와 사람 박스가 닿거나 겹치는지에 따른다.

두 프로젝트의 보정점은 다르므로 **같은 Ground 장면도 버전별 영상 박스 위치가 다르다.** 자세한 보정 ID는 `report.json`에 저장했다. 박스 폭·높이는 이 평가 스크립트의 합성 가정이며 실제 YOLO 출력이 아니다.

| 단위 | 버전 | TP | FN | FP | TN |
|---|---|---:|---:|---:|---:|
| 사람별 1,010건 | FP16 | 338 | 131 | 114 | 427 |
| 사람별 1,010건 | FP16_copy | 380 | 89 | 89 | 452 |
| 현장별 500건 | FP16 | 260 | 41 | 80 | 119 |
| 현장별 500건 | FP16_copy | 272 | 29 | 49 | 150 |

TP: 실제 DANGER를 DANGER로 판정. FN: 실제 DANGER를 SAFE로 판정. FP: 실제 SAFE를 DANGER로 판정. TN: 실제 SAFE를 SAFE로 판정. 사람 한 명이라도 위험이면 현장 정답은 DANGER다.

## 결과 파일

- `images/scene_0001.jpg` ~ `images/scene_0500.jpg`: 모든 장면의 Ground 2D 정답과 두 버전의 **선택된 단일 카메라** 영상 배치
- `report.json`: 전체 및 카메라별 혼동행렬, 보정 ID
- `person_results.csv`, `site_results.csv`: 개별 정답·예측·오류 유형
- `scenes.json`: Ground 입력 좌표와 선택된 카메라
- `FP16_predictions.json`, `FP16_copy_predictions.json`: 영상 박스와 원시 판정

이 결과는 2D 원형 정답과 **합성 박스의 단일 카메라 규칙**을 비교한 것이다. FN은 원근 투영과 박스의 모양·크기 가정이 함께 만든 불일치다. 실제 영상 검출, 보정 오차, 발 접지 오류, 시간에 따른 상태 보류까지 측정한 현장 성능으로 해석하면 안 된다.
