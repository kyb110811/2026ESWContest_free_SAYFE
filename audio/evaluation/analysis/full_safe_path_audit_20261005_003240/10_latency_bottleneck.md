# 속도 및 TTS 병목

통계는 최신 결과의 full E2E 성공 40건 기준이다. BLOCK 10건은 TTS가 없으므로 latency 모집단에서 제외됐다.

| Stage/metric | Mean (s) | P50 (s) | P95 (s) |
|---|---:|---:|---:|
| STT | 0.6207 | 0.6273 | 0.7319 |
| Translation wall | 0.3998 | 0.3801 | 0.5589 |
| Parallel TTS | 1.5247 | 1.5199 | 1.8318 |
| ZH First Audio E2E | 2.3536 | 2.3598 | 2.7313 |
| VI First Audio E2E | 2.2759 | 2.2247 | 2.6751 |
| Both Ready E2E | 2.3986 | 2.4075 | 2.7835 |
| Complete E2E | 2.5467 | 2.5009 | 3.0723 |

평균 Complete E2E를 분모로 한 stage 비율은 TTS 59.9%, STT 24.4%, Translation 15.7%다. 세 평균의 합은 2.5452초로 Complete E2E와 0.0015초 차이뿐이다. 병목 순위는 1) TTS, 2) STT, 3) Translation이다. 서로 다른 percentile을 나눈 비율은 합산성이 없으므로 평균 기준만 공식 비중으로 사용했다.

## TTS 코드 진단

- Piper process: production `stream_piper`가 언어별/발화별로 `subprocess.Popen`한다. 매 발화 2개 process가 새로 생긴다.
- Model load: 장기 상주 Piper 객체가 없고 매번 `--model`을 넘긴다. 따라서 각 process의 모델 초기화 비용이 매번 포함되는 것으로 코드상 추정된다. 별도 startup-only 계측은 없다.
- 병렬성: `ui_gpu_worker.py`가 ZH/VI를 `ThreadPoolExecutor(max_workers=2)`로 동시에 실행한다. benchmark도 두 Piper를 연속 시작한 뒤 reader thread를 병렬 join한다.
- First PCM: `--output_raw` stdout을 4096-byte 단위로 읽어 첫 PCM timestamp를 기록하고 20 ms 고정 chunk로 독립 queue에 넣는다.
- Queue wait: queue가 가득 찰 때만 0.1초 timeout 반복으로 producer가 대기한다. 이번 benchmark는 실제 production queue wait를 별도 측정하지 않아 숫자는 알 수 없다.
- Join wait: worker request의 TTS wall/완료 반환은 두 future가 모두 끝날 때까지 기다린다. benchmark 역시 양 reader thread를 join한다.
- WAV completion: WAV 저장은 streaming 도중 병행되어 첫 PCM의 barrier가 아니다. 다만 complete E2E는 두 WAV/프로세스 종료를 기다린다.
- 언어간 대기: playback은 독립 queue를 사용하고 빈 채널에는 silence를 넣으므로 한 언어의 첫 audio가 다른 언어를 기다리지 않는다.

Both Ready 평균 2.3986초와 Complete 평균 2.5467초의 차이는 0.1480초다. 따라서 첫 PCM 이후 양 언어 전체 생성/프로세스 종료를 기다리는 tail은 평균 약 148 ms다. 가장 큰 개선 후보는 first-PCM 이전 Piper process/model startup과 합성 초기 구간이며, 이 구성요소별 시간은 현재 결과만으로 분해할 수 없어 추정으로 남긴다.

