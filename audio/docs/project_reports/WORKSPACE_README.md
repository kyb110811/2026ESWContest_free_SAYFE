# SAYFE 최종 시연 작업공간

원본: `/home/user/SAYFE_ZONE_ROUTING_DEV_20261105`  
새 소스: `/home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106/source`

2026-11-06 원본 전체를 심볼릭 링크를 따라가지 않고 복사했다. 파일 2,085개와 링크 2개의 내용·대상 및 메타데이터 일치를 확인했고 원본 변경은 없었다.

- [개발 계획](DEVELOPMENT_PLAN.md)
- [복사 검증 결과](evidence/copy_verification.json)
- [원본 기준선](evidence/source_baseline_manifest.json)

현재 건강 상태가 복구되면 UI도 정상 표시로 복귀하도록 구현했다. Vision의 이전 장애 플래그는 이력으로 유지하며 위험 래치와 장비 제어 제한은 해제하지 않는다.

CONTROL은 Vision Jetson의 TCP heartbeat(8766)에 포함된 `vision.excavator_ble`을 `vision_status.json`에 보존하고 UI에 표시한다. CONTROL용 직접 BLE·HTTP 조회는 비활성화했다. TCP 수신 장애와 Vision이 보고하는 ESP32 장애를 구분하며 정상 데이터가 돌아오면 자동 복구한다. 과거 `control_status.json`은 이 구성에서 사용하지 않는다.

2026-11-06 기존 작업공간의 UI·Controller·Worker·자식 프로세스를 종료하고 이 사본으로 전환했다. 현재 `http://127.0.0.1:15000/`은 이 작업공간의 UI다. 방송 설정·상태·이력은 `output_finals_20261106/`, 캐시는 `cache/`에 있다.

```bash
bash /home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106/START_DEMO.sh
bash /home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106/CHECK_DEMO.sh
```

START는 UI를 준비한다. UI의 `방송 시작`은 nRF BIG 0/1을 `CHINESE`/`VIETNAMESE` 이름으로 설정·시작하고 Controller·Worker를 준비한다. `방송 종료`는 Controller를 종료한 뒤 NAC `stop`을 보내고 BIG 중지를 확인한다. 자동 이벤트와 관리자 마이크 번역은 구역과 관계없이 BTD700·BIG 0·BIG 1 전체로 보낸다. BTD700/BIG0은 중국어, BIG1은 베트남어다. [시연 실행 안내](DEMO_RUNBOOK.md), [전환·실행 검증 보고서](DEMO_TRANSITION_REPORT.md)를 참고한다.

현재 개발 소스의 방송 정책은 이벤트 종류와 감지 구역에 관계없이 BTD700, nRF BIG0, nRF BIG1 전체 출력이다. 폭발음·굴착기·가스 Fast Path와 관리자 마이크가 모두 동일하게 적용된다. BTD700/BIG0에는 중국어, BIG1에는 베트남어 음성을 보낸다. 변경된 소스는 실행 중인 프로세스에는 자동 반영되지 않으므로, 실제 적용에는 안전한 방송 종료 후 Controller/Worker/UI를 정상 재시작해야 한다.

최초 전환 시 UI 격리 자동 테스트 **242개**, 추가 현재 기능 검사 **737개**, 런처 검사 **6개**를 통과했다. CONTROL의 8766 연동 변경 후에는 [확대 회귀 검사 369개](evidence/control_heartbeat_regression.json)와 런처 검사 **9개**를 통과했다. 과거 fixture·구형 계약 검사 19개는 통과로 세지 않고 [확대 검증 보고서](evidence/demo_feature_audit/REPORT.md)에 사유를 남겼다. [최초 UI 검증 보고서](VALIDATION_REPORT.md)에는 UI 복구 구현과 격리 검증 증거가 있다.

재검증 명령:

```bash
bash /home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106/RUN_ISOLATED.sh python3 /work/source/scripts/verify_watchdog_recovery.py
```

테스트는 source 읽기 전용, scratch 쓰기 허용, 네트워크·장치 분리 환경에서 실행한다. 결과는 `scratch/verification/`에 저장한다. 기존 `start_sayfe.sh` 등의 런처는 실제 하드웨어 설정을 포함하므로 검증에 사용하지 않는다. 운영 venv·모델 링크 대상은 수정하지 않는다.

원본 보존 재확인 명령은 `python3 -B verify_preservation.py`이다. 원본을 읽어서 최초 SHA-256·권한·수정 시각·링크 대상과 비교하고, 이 개발 루트의 `evidence/`에만 결과와 변경 diff를 기록한다.
