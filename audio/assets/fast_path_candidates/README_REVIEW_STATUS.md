# Fast Path 후보 음원 (폭발 의심 / 현장 경보음) — 검수 전 시연용 자료

이 폴더는 **검증된 Fast Path 음원(`../fast_path/`)과 분리된 후보 음원**입니다. 섞지 마세요.

## 상태: 검수 미완료 (시연용)
- 문구, 번역, 발음, 권리 관계 **검수가 완료되지 않았습니다.**
- 한국어(`ko/`): 팀이 녹음한 `폭발 경고.m4a`, `현장 경보음.m4a`를 16 kHz mono PCM으로 변환한 것 (`ko/README.txt`, `ko/manifest.json` 참고).
- 중국어·베트남어(`zh/`, `vi/`): `text/draft_texts.json`의 **초안 문구**를 Piper로 합성한 것. 초안 문구는 검수 전입니다.
- 실제 현장 안전 용도로 사용하지 마세요. 경진대회 시연용 모형 테스트 환경 전용입니다.

## 구성
| 이벤트 | ko | zh | vi |
|---|---|---|---|
| EXPLOSION_SUSPECTED (폭발음 의심) | `ko/explosion_ko_warning.wav` | `zh/explosion_zh_warning.wav` | `vi/explosion_vi_warning.wav` |
| SITE_SIREN_DETECTED (현장 경보음) | `ko/siren_ko_warning.wav` | `zh/siren_zh_warning.wav` | `vi/siren_vi_warning.wav` |

## 무결성 확인
```bash
cd assets/fast_path_candidates && sha256sum -c SHA256SUMS.txt
```

## 코드가 이 폴더를 찾는 방법
`src/safety/fast_path.py`의 `candidate_wav_dir()`는 환경변수 `SAYFE_FAST_PATH_CANDIDATE_DIR`를 읽습니다.
`start_sayfe.env`가 이 값을 **이 프로젝트 폴더 기준**(`<프로젝트>/assets/fast_path_candidates`)으로 설정하므로,
프로젝트 폴더를 다른 위치/Jetson으로 옮겨도 그대로 동작합니다. (`start_sayfe.sh`로 시작할 때 적용됨.
`run_ui_final.sh`를 직접 실행하면 `start_sayfe.env`를 읽지 않으므로 환경변수를 직접 지정해야 합니다.)
