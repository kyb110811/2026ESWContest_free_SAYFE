# SAYFE 현재 언어 구성: KO/ZH/VI/RU/TH

| 언어 | NLLB | 독립 Piper WAV | 실제 방송 |
|---|---|---|---|
| KO | source kor_Hang | 별도 TTS 없음 | 기존 BTD700 |
| ZH | zho_Hans | 기존 huayan-medium | FOREIGN_A → LEFT |
| VI | vie_Latn | 기존 vais1000-medium | FOREIGN_B → RIGHT |
| RU | rus_Cyrl | dmitri-medium 사용 가능 | broadcast_pending |
| TH | tha_Thai | 격리 Piper 1.8.0, tsync2-medium | 비활성 |

`src/translation/language_support.py:get_language_capabilities()`로 translation_supported/tts_supported/broadcast_supported를 각각 확인한다. RU=True/True/False, TH=True/True/False이다. KO/기존 ZH/VI 운영은 유지한다. 레거시 EN API는 현재 방송 후보와 별도로 호환을 유지한다.

독립 파일 생성은 `src/tts/piper_wav.py:synthesize_wav(language, text, output_wav)`를 사용한다. RU/TH 결과를 Verified로 승격하거나 All safe=True로 처리하지 않는다. 방송용 worker TTS 함수는 RU를 여전히 거절한다. 기존 NLLB text API의 tts_status는 해당 API의 비음성 계약이며 현재 독립 TTS capability 조회용으로 사용하지 않는다.

DEFAULT FOREIGN_A=ZH/FOREIGN_B=VI, KOREAN=KO/BTD700. RU/TH는 UI에서 방송 선택 가능하게 만들지 않았다. 중복 언어/비기본 할당/알 수 없는 언어는 기존 정책대로 거절한다. Fast Path 음원/Verified/Guard/Recovery 정책은 변경하지 않았다.

RU/TH 공식 voice 근거, dataset license, 현재 binary 호환성, 원문 음질 테스트 문장과 WAV 측정은 [Phase 3 보고서](RU_TH_TTS_PHASE3_REPORT.md)에 있다. RU 데이터셋 CC0, TH 데이터셋 CC BY-NC-SA 3.0 (비상업), 둘 다 22,050 Hz. TH는 기존 binary=1.2.0을 보존하고 별도 venv의 Piper 1.8.0으로 독립 WAV만 생성한다. [Phase 3B 보고서](TH_TTS_ISOLATED_PHASE3B_REPORT.md) 참조. 발음 품질은 원어민 검증 전이다.

전체 model-free 388/388 PASS (기존 385 + 격리 런타임 테스트 3). 실행: `PYTHONPATH=. venv_gpu/bin/python scripts/test_ru_th_tts_model_free.py`. UI/마이크/실제 방송을 실행하지 않는 테스트다.
