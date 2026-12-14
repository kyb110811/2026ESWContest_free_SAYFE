# 이 저장소에서 제외한 음원

Piper 등 외부 음성 모델로 합성한 경고 음원은 모델별 배포 조건이 확인되지 않아, **기존 main에 이미 있던 6개(`assets/fast_path/{ko,zh,vi}/{gas_*_warning,worker_equipment_warning}.wav`)만 유지**하고 새 음원은 올리지 않았습니다.

제외: `assets/fast_path_candidates/{ko,zh,vi}/{explosion,siren}_*_warning.wav`(검수 전 후보 6개), `assets/fast_path/{zh,vi}/{GAS_DANGER,WORKER_IN_EQUIPMENT_ZONE}.wav`, `assets/fast_path/ko/worker_equipment_warning_fast.wav`.
이 파일이 없으면 폭발음·사이렌 경로와 일부 테스트(`test_audio_event_fast_path.py` 등)는 동작·통과하지 않습니다. 원본은 개인 보관 아카이브에 있습니다. `fast_path_candidates/SHA256SUMS.txt`는 제외된 파일의 기록으로 남겨 두었습니다.
