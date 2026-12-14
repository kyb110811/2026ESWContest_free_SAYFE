# SAYFE Phase 4B — nRF terminal XRUN 제거 검증

실행일: 2026-10-01 (Asia/Seoul)

## 범위와 백업

- 백업: `backup/nrf_xrun_fix_before_20261001_163418/`
- 실제 결과: `output/nrf_xrun_phase4b_20261001_163856/results.json`
- UI, nRF firmware, BIG/BIS/LC3, ALSA device/format, TTS 모델, NLLB/Whisper,
  Guard/Verified/Recovery/Fast Path 및 capability는 변경하지 않았다.

## 원인과 변경

기존 consumer는 FOREIGN_A/B queue가 모두 비면 조건변수에서 대기했다. 이때
`aplay` 프로세스와 ALSA stream은 열린 상태라 다음 PCM frame이 공급되지 않아 문장
종료 직후 XRUN으로 전환됐다.

`src/audio/auracast_output.py`의 consumer wait 조건만 최소 변경했다. 실제 PCM이 한 번
도착하여 `aplay`가 실행 중일 때에는 queue가 모두 비어도 기존 20 ms cadence를 계속
사용한다. 기존 `_take_or_silence()`가 양쪽 mono zero chunk를 반환하고 기존 mixer가 이를
stereo로 interleave한다. 출력은 기존과 동일한 48,000 Hz, S16_LE, stereo이며 LEFT/RIGHT
sample은 모두 0이다. 초기 상태에서는 `aplay`를 silence만으로 열지 않으며, 명시적 stop은
stop event로 cadence wait를 깨우고 프로세스와 thread를 종료한다.

queue max size, backpressure, preemption generation, drop policy, queue drain 의미,
FOREIGN_A=LEFT 및 FOREIGN_B=RIGHT는 바꾸지 않았다.

## 실제 nRF 결과

사용 장치는 stable ALSA name `plughw:CARD=Audio,DEV=0`이다. 실행 당시 진단용 card
번호는 1, card id는 `Audio`, 장치는 `nRF5340 USB Audio`였다.

| 테스트 | LEFT / RIGHT | queue drain | idle | ALSA | XRUN | overflow/error | 결과 |
|---|---|---:|---:|---|---:|---|---|
| A | RU / VI | 2.205 s | 2.504 s | PREPARED→RUNNING | 0 | 0 / 0 | PASS |
| B | ZH / TH | 3.252 s | 2.504 s | PREPARED→RUNNING | 0 | 0 / 0 | PASS |
| C | RU / TH | 3.250 s | 2.501 s | PREPARED→RUNNING | 0 | 0 / 0 | PASS |

세 테스트 모두 양쪽 PCM first write, byte-level channel separation, queue 0 도달,
`aplay` 생존 및 clean shutdown을 확인했다. Phase 4A에서 queue drain 직후 관찰된 terminal
XRUN은 이번 실행에서 0건이었다.

Test C는 첫 문장 종료 후 2.501초 silence를 둔 다음 같은 RU/TH 문장을 다시 enqueue했다.
idle 전후 `aplay` PID 6120이 유지됐고, 두 번째 문장의 양쪽 첫 PCM chunk가 기대값과
byte-for-byte 일치했다. 두 번째 queue도 0으로 drain됐으며 XRUN은 없었다.

idle 계측 중 Python 프로세스 CPU 사용량은 단일 코어 기준 A 2.62%, B 2.33%, C 2.79%였다.
consumer는 20 ms stop-event wait를 사용하므로 busy loop가 아니다.

## TTS와 회귀

- RU/ZH/VI legacy Piper synthesis: PASS
- TH persistent worker: READY 6.138 s, synthesis request 0.659 s, clean shutdown PASS
- TH standalone fallback 및 기존 Piper 파일: 변경 없음
- 전체 model-free regression: **417/417 PASS** (`pytest` 미사용)
- 기본 assignment: FOREIGN_A=ZH / FOREIGN_B=VI 유지
- KO output: BTD700 유지
- RU/TH: `translation_supported=True`, `tts_supported=True`,
  `broadcast_supported=False` 유지
- RU/TH 모델 SHA-256은 Phase 3 manifest와 일치했다.
- 테스트 종료 후 Thai worker와 nRF `aplay` 잔류 프로세스 없음

## 수신기 확인 한계

Jetson 측 ALSA transport와 PCM channel 분리는 PASS이다. 실제 Auracast 수신기에서 언어,
좌우 분리, 두 번째 문장 시작부, click/dropout이 정상인지 여부는 사용자가 직접 청취해
확인해야 하며 이 보고서는 청취 성공을 자동 판정하지 않는다.
