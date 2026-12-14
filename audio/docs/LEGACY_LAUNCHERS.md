# 레거시 런처와 최종 시연 런처

| 스크립트 | 상태 | 동작 |
|---|---|---|
| `workspace_launcher/START_DEMO.sh` → `demo_runtime.py` → `run_ui_finals.sh` | **최종 시연 경로** | `demo.env`를 읽고 UI 15000 기동, `/api/start`로 BTD700·BIG0·BIG1 선택, nRF를 재설정하지 않음 |
| `run_ui_demo.sh` | 레거시(루트 README·`docs/execution_flow.md`·`nrf5340/README.md`가 링크) | `setup_auracast_zh_vi.py`로 nRF를 **재설정**한 뒤 구형 UI `src/ui/safety_web.py` 실행(기본 포트 15001). `./venv_gpu`가 `audio/` 안에 있어야 함 |
| `run_ui_final.sh`, `start_sayfe.sh`, `run_demo.sh` | 레거시 | 송신기 설정을 다시 실행하는 동작 포함 — 최종 시연에서 사용하지 않음(`docs/project_reports/DEMO_RUNBOOK.md`) |

`run_ui_demo.sh`는 삭제하지 않고 유지하므로 다른 문서의 링크는 깨지지 않지만, **현재 최종 구성을 재현하려면 `workspace_launcher/`와 README의 배치 방법을 따르십시오.**
기존 main의 `run_ui_demo.sh`는 포트 5000·시스템 Python을 쓰는 이전 버전이었고 이 파일은 최종 소스 트리의 버전으로 교체되었습니다(차이: 하드웨어 게이트, 포트 15001, venv 요구).
루트 README와 다른 폴더 문서는 audio/ 외부라 이번 작업에서 수정하지 않았습니다.
