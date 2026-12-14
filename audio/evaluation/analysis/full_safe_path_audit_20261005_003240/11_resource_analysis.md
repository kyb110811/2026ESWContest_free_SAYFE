# CPU/GPU/RAM/SWAP 진단

| 자원 | 최신 값 | 해석 |
|---|---:|---|
| CPU mean | 48.93% | 시스템 전체 평균. STT/TTS 전처리·process I/O·resampling이 포함됨 |
| CPU peak | 100.0% | 순간적으로 CPU가 포화된 구간이 있었음. 지속 포화를 뜻하지 않음 |
| GPU mean | 33.81% | 시스템 전체 GR3D 평균. GPU가 실제 NLLB/STT 작업에 활용됨 |
| GPU peak | 99.0% | 짧은 계산 구간의 높은 활용도. 그 자체는 문제나 병목 증거가 아님 |
| RAM peak (psutil) | 4724.37 MB | benchmark 중 시스템 used memory 최고치 |
| RAM peak (tegrastats) | 4564 MB | tegrastats 정의의 RAM 최고치; 측정 정의 차이로 psutil과 다름 |
| SWAP peak | 0 MB | 측정 중 swap pressure가 관찰되지 않음 |
| OOM | False* | 결과 필드는 False이나 커널 OOM detector를 사용하지 않은 legacy-compatible 값 |

이전 결과 대비 RAM peak는 6045.91→4724.37 MB로 1321.54 MB(21.9%) 감소했고 swap은 469→0 MB가 됐다. 이는 메모리 여유와 latency 변동성 측면에서 긍정적이다. GPU mean은 30.69→33.81%로 3.12 percentage point 증가했지만 GPU 활용 증가 자체는 나쁜 것이 아니다. 같은 workload에서 CPU/RAM 압박 없이 latency가 줄었다면 가속기를 더 활용한 정상적 결과일 수 있다.

`SWAP=0`은 benchmark 동안 디스크 swap I/O가 없었다는 뜻이지 모든 상황의 swap 부재를 보장하지 않는다. `OOM=0`도 이번 파일에서는 커널 로그 기반 검증이 아니므로 “관측된 benchmark failure가 없었다” 수준으로 해석해야 하며, 절대적인 OOM 무발생 증명으로 쓰면 안 된다.

