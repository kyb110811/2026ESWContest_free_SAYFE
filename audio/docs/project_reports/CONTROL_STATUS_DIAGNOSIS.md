# CONTROL 상태 확인 불가 진단

확인 시각: 2026-11-06 05:06~05:07 KST. UI/API·파일·코드를 읽기 전용으로 확인했고, 원본/운영 코드·프로세스·장치 설정은 변경하지 않았다.

## 결론

**실제 굴착기 제어 ESP32의 BLE 미연결과 UI 상태 연동 누락이 동시에 있다.** UI의 파일 판정 함수는 정상 동작하지만, 카드가 실제 Vision 제어 상태를 읽는 경로는 완성되어 있지 않다. 따라서 현재 표시를 장치 정상 여부에 대한 직접 판정으로 해석하면 안 된다.

## 실제 확인 결과

| 항목 | 결과 |
|---|---|
| UI `/api/state`의 control | `configured=false`, `online=false`, `link_status=NO_FILE` |
| CONTROL 카드 | `상태 확인 불가 / 제어 상태 파일 없음` |
| 새 작업공간 control_status.json | 없음 |
| 기존 출력 폴더 control_status.json | 없음 |
| Vision `control_connected` | false |
| Vision `control_status` | ERROR |
| Vision `excavator_ble.connection_state` | DISCONNECTED |
| Vision `excavator_ble.fault` | true |
| Vision `excavator_ble.heartbeat_status` | DISCONNECTED |
| 마지막 굴착기 ESP32 heartbeat | 2026-11-06 04:29:21.935 KST |
| Vision 오류 원문 | 지정된 굴착기 ESP32 MAC/이름을 찾을 수 없습니다 |

Vision API를 3초 간격으로 다시 조회했고 `decision_ns`는 증가했지만 위 제어 상태는 동일했다. 이는 현재 Vision이 보고하는 연결 장애이며, 전원·전파 범위·MAC/이름 설정·다른 BLE 연결 점유 중 무엇이 원인인지는 이번 읽기 전용 확인만으로 확정하지 않았다. 가스 센서 ESP32C3_MQ의 정상 연결과는 별도 장치다.

## 코드 경로

1. `source/src/ui/safety_web_final.py:430`은 로컬 `CONTROL_STATUS_JSON`만 `_telemetry_status()`에 전달한다.
2. `source/src/ui/device_health.py:187`의 Control 판정은 파일 누락 시 NO_FILE을 반환한다.
3. `source/src/ui/broadcast_view.py:504`는 해당 상태를 확인 불가로 표시한다. 관련 통합 테스트 14개는 파일 누락/오프라인/정상 복구 판정을 모두 통과했다.
4. 활성 `src/`·`scripts/`에는 `control_status.json`을 게시하는 생산자가 없다. 해당 형식은 `docs/FINAL_UI_TELEMETRY_SCHEMA.md`의 선택적 외부 연동 계약이다.
5. 실제 상태는 Vision `http://192.168.100.1:5010/api/status`의 `control_connected`, `control_status`, `excavator_ble`에 있다. 현재 UI의 Vision HTTP 읽기는 `demo.env:17`에서 꺼져 있고, 켜더라도 현행 `vision_bridge.py`가 이 제어 필드들을 카드로 전달하지 않는다.

원본도 동일한 로컬 파일 전용 구조다. 새 작업공간으로 옮기면서 파일을 누락시킨 문제가 아니다. `source/ui_candidates/20261105_control_card/README.md`에는 이 연동을 구현한 **운영 미적용 후보**가 별도로 남아 있다.

## 필요한 최소 조치

- **화면:** Vision의 기존 GET 상태 필드를 신선도와 함께 CONTROL 카드로 연결한다. 현재와 같은 응답에서는 `연결 끊김 / 굴착기 ESP32 검색 실패`를 표시하고, 오래되거나 조회가 실패한 경우에만 확인 불가로 표시한다. BLE 연결, 명령 전송, ACK, 장비 재가동 허용은 구분해야 한다.
- **장치:** 굴착기 제어 ESP32의 전원·거리·설정된 MAC/이름·다른 BLE 연결 점유를 확인해 Vision과의 연결을 복구한다. UI만 바꿔도 실제 연결 장애가 해결되는 것은 아니다.
- 미적용 후보를 통째로 적용하면 이미 수정한 Vision 복구 표시를 다시 황색 경고로 돌리는 변경도 포함된다. Control 읽기 관련 부분만 선별해야 한다.

현재 Watchdog NORMAL은 Vision/Gas 및 **구성된** Control telemetry 범위다. Control 파일이 없으면 집계에서 제외되므로 굴착기 제어 연결까지 정상이라는 의미가 아니다. 이번에는 진단만 수행했으며 장비 제어·RESET 요청을 보내지 않았다.

증거: [UI/원격 응답](evidence/control_status_diagnosis_live.json), [반복 원격 조회](evidence/control_status_remote_samples.json).
