# related/model_test

Jetson의 `~/model_test`에 있던 Homography 초기 검증 코드입니다(2026-10, 가중치 `.pt` 제외).
- `ground_xy_test.py`: 원본 README에서 `ground.py`의 Ground 변환 함수가 기반으로 삼았다고 밝힌 코드
- `ground_xy_calibration.json`, `ground_xy_dual_cam2_640x480.json`: `config.json`의 `homography.legacy` 경로(`../model_test/...`)가 가리키는 legacy 보정 파일. 활성 보정은 `calibration/CAM*.json`에 있습니다.
