# FP16 / FP16_copy 판정 로직 합성 평가

기존 두 프로젝트의 파일은 수정하지 않는다. `benchmark.py`는 동일한 난수 장면을 만들고 각 프로젝트의 `expanded_excavator_boxes`, `assess_camera`, `RiskEngine.project`를 별도 프로세스에서 호출한다. 바운딩 박스의 발 위치는 각 프로젝트의 `person_ground_anchor`와 `ground_xy`로 변환한다.

## 실행

```bash
python3 benchmark.py --count 200 --seed 20261105
```

각 장면에 굴착기 1개와 사람 3명을 두 카메라의 640×480 합성 영상에 배치한다. 난수로 정한 지면 위치에서 CAM1·CAM2 바운딩 박스를 만든다. 99개 장면에서는 CAM2의 한 사람 검출을 누락시켜 `DANGER + UNKNOWN` 경로도 평가한다. 영상에는 누락된 사람의 정답 박스를 회색으로 표시한다. 이미지는 실제 카메라 사진이 아닌 합성 배치도다.

**정답 정의:** 생성 시 설정한 사람의 지면 위치가 굴착기 지면 중심에서 25 cm 이하면 DANGER, 초과하면 SAFE. 한 사람이라도 DANGER이면 현장 정답은 DANGER다. 이 정답은 코드의 확장 바운딩 박스 판정과 독립적으로 계산한다.

| 구분 | FP16 TP | FN | FP | TN | FP16_copy TP | FN | FP | TN |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 사람별 600건 | 259 | 41 | 5 | 295 | 259 | 41 | 3 | 297 |
| 현장별 200건 | 140 | 10 | 3 | 47 | 140 | 10 | 2 | 48 |

TP는 실제 위험을 DANGER로, FN은 실제 위험을 SAFE로, FP는 실제 안전을 DANGER로, TN은 실제 안전을 SAFE로 판정한 건수다. 사용자가 적은 `TF`는 일반적인 혼동행렬 표기인 `TP`로 표시했다.

## 결과 파일

- `images/scene_0001.jpg`부터 `scene_0200.jpg`: 모든 장면의 CAM1·CAM2 배치, 정답과 두 버전 판정
- `report.json`: 전체 및 CAM2 누락 여부별 집계
- `person_results.csv`, `site_results.csv`: 개별 판정과 TP/FN/FP/TN
- `scenes.json`: 재현 가능한 입력 좌표
- `FP16_predictions.json`, `FP16_copy_predictions.json`: 두 버전의 원시 판정

이 평가는 이미 검출된 박스를 입력하는 **판정 로직 테스트**다. 실제 영상에서 YOLO의 검출 정확도, 실제 캘리브레이션 오차, 추적 실패, 시간 지연은 측정하지 않는다. 두 버전의 규칙이 25 cm 원을 항상 직접 판정하는 것은 아니므로, 이 혼동행렬은 해당 정답 정의와의 일치도를 나타낸다.
