# eval2: FP16 / FP16_copy 합성 판정 평가

기존 두 프로젝트의 파일을 수정하지 않고, 같은 난수 장면을 각 프로젝트의 `expanded_excavator_boxes`, `assess_camera`, `RiskEngine.project`에 넣는다. 각 버전은 별도 프로세스에서 실행한다.

## 실행

```bash
python3 benchmark.py --count 500 --seed 20261106
```

500개 장면 각각에 굴착기 1개와 사람 1~3명을 둔다. 사람 수 분포는 1명 159장, 2명 181장, 3명 160장이다. 사람별 가시성은 두 카메라 모두 481건, CAM1만 283건, CAM2만 237건이다. 모든 물체의 실제 위치는 먼저 무작위로 정하고, CAM1·CAM2용 640×480 합성 바운딩 박스로 변환한다. 한 카메라에서 보이지 않는 사람의 정답 박스는 이미지에 회색 `missed`로 표시하며 판정 함수에는 전달하지 않는다.

**독립 정답:** 생성한 사람의 Ground 위치와 굴착기 Ground 중심 사이 거리가 25cm 이하면 DANGER, 초과하면 SAFE. 한 명이라도 DANGER이면 현장 정답은 DANGER다. 이 기준은 두 버전이 실제로 사용하는 확장 바운딩 박스 규칙과 다르므로, 표는 **25cm 원 정답과의 일치도**다.

| 구분 | 버전 | TP | FN | FP | TN |
|---|---|---:|---:|---:|---:|
| 사람별 1,001건 | FP16 | 372 | 139 | 4 | 486 |
| 사람별 1,001건 | FP16_copy | 372 | 139 | 0 | 490 |
| 현장별 500건 | FP16 | 276 | 59 | 3 | 162 |
| 현장별 500건 | FP16_copy | 276 | 59 | 0 | 165 |

TP: 실제 DANGER를 DANGER로 판정. FN: 실제 DANGER를 SAFE로 판정. FP: 실제 SAFE를 DANGER로 판정. TN: 실제 SAFE를 SAFE로 판정. 요청의 `TF`는 통상 표기인 `TP`로 정리했다.

두 버전에서 1개 장면은 서로 다른 실제 사람 두 명을 하나의 결합 ID로 묶었다. 이 장면을 제외하지 않고, 결합 결과를 두 사람의 예측에 반영했다. 상세 내용은 `FP16_predictions.json`, `FP16_copy_predictions.json`에 있다.

## 결과 파일

- `images/scene_0001.jpg` ~ `images/scene_0500.jpg`: 모든 배치의 CAM1·CAM2 합성 이미지, 정답 및 두 버전 판정
- `report.json`: 전체 결과와 카메라 가시성별 혼동행렬
- `person_results.csv`, `site_results.csv`: 개별 정답, 예측, TP/FN/FP/TN
- `scenes.json`: 모든 입력 위치와 카메라별 가시성
- `FP16_predictions.json`, `FP16_copy_predictions.json`: 원시 판정 결과

이는 **판정 로직의 합성 입력 테스트**다. 실제 카메라 사진이나 YOLO 검출, 실제 캘리브레이션 오차, 연속 프레임의 1초 상태 보류, 실행 지연은 측정하지 않는다.
