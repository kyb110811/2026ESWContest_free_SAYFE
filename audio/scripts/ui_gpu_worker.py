from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from src.audio.auracast_output import (
    get_auracast_playback,
    stop_auracast_playback,
)
from src.runtime_paths import OUTPUT_ROOT, PROJECT_ROOT, require_hardware_enabled
from src.events.bluetooth_event_listener import (
    start_bluetooth_event_listener,
)
from src.sensors.esp32_ble_receiver import (
    start_esp32_ble_gas_receiver,
)
from datetime import datetime
from pathlib import Path

from src.stt.whisper_engine import (
    start_whisper_server,
    stop_whisper_server,
    transcribe_audio,
)
from src.safety.normalizer import normalize_text
from src.safety.construction_rules import normalize_construction_korean
from src.translation.nllb_engine import (
    load_model,
    translate_dual_batch,
    translate_dual_safe,
)

ROOT = PROJECT_ROOT
OUT = OUTPUT_ROOT / "realtime_safe_path"
TTS_ROOT = OUT / "tts"
LOG_CSV = OUT / "safe_path_log.csv"

# UI에서 선택한 언어
SELECTED_LANGUAGES = {
    lang.strip()
    for lang in os.environ.get(
        "SAYFE_LANGUAGES",
        "ko,zh,vi",
    ).split(",")
    if lang.strip()
}

# Fixed microphone route: translated Chinese/Vietnamese plus original Korean.
OUTPUT_LANGUAGES = ("zh", "vi")

# Admin PTT outputs: BTD700 carries the original Korean; nRF BIG 0 carries Chinese and BIG 1 Vietnamese.
_ALL_PTT_OUTPUTS = ("BTD700", "BIG0", "BIG1")
PTT_OUTPUTS = _ALL_PTT_OUTPUTS
PTT_BIG_OUTPUTS = tuple(o for o in PTT_OUTPUTS if o.startswith("BIG"))

print(
    "[SAY:FE GPU] Selected languages:",
    sorted(SELECTED_LANGUAGES),
    flush=True,
)

print(
    "[SAY:FE GPU] Translation/TTS:",
    OUTPUT_LANGUAGES,
    flush=True,
)

PIPER_DIR = Path(os.environ.get("SAYFE_PIPER_DIR", str(ROOT / "piper_linux" / "piper")))
PIPER = PIPER_DIR / "piper"
PIPER_MODELS = Path(os.environ.get("SAYFE_PIPER_MODEL_ROOT", str(ROOT / "piper_models")))

MODELS = {
    "en": (
        PIPER_MODELS / "en_US-lessac-medium.onnx",
        PIPER_MODELS / "en_US-lessac-medium.onnx.json",
    ),
    "zh": (
        PIPER_MODELS / "zh_CN-huayan-medium.onnx",
        PIPER_MODELS / "zh_CN-huayan-medium.onnx.json",
    ),
    "vi": (
        PIPER_MODELS / "vi_VN-vais1000-medium.onnx",
        PIPER_MODELS / "vi_VN-vais1000-medium.onnx.json",
    ),
}

for lang in ("zh", "vi"):
    (TTS_ROOT / lang).mkdir(parents=True, exist_ok=True)

OUT.mkdir(parents=True, exist_ok=True)

PIPER_ENV = os.environ.copy()
PIPER_ENV["LD_LIBRARY_PATH"] = (
    str(PIPER_DIR)
    + ":"
    + PIPER_ENV.get("LD_LIBRARY_PATH", "")
)

FIELDS = [
    "timestamp",
    "input_wav",
    "stt_raw",
    "stt_corrected",
    "en",
    "zh",
    "vi",
    "stt_sec",
    "translation_sec",
    "tts_wall_sec",
    "post_utterance_total_sec",
    "fallback_used",
    "all_safe",
    "en_wav",
    "zh_wav",
    "vi_wav",
    "status",
    "error",
]


def append_csv(row):
    new_file = not LOG_CSV.exists()

    with LOG_CSV.open(
        "a",
        newline="",
        encoding="utf-8-sig",
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=FIELDS,
            extrasaction="ignore",
        )

        if new_file:
            writer.writeheader()

        writer.writerow(row)


def run_one_tts(lang, text, output_path, _unused_playback=None):
    from src.translation.language_support import invalid_language_status
    language_error = invalid_language_status([lang], supported=("en", "zh", "vi", "ru", "th"))
    if language_error:
        return language_error
    from src.translation.language_support import blocked_broadcast_languages, broadcast_block_status
    if blocked_broadcast_languages([lang]):
        return broadcast_block_status([lang])
    from src.audio.foreign_slots import runtime_assignment
    assignment, slot_error = runtime_assignment()
    if slot_error:
        return slot_error
    model, config = MODELS[lang]

    start = time.perf_counter()

    result = subprocess.run(
        [
            str(PIPER),
            "--model", str(model),
            "--config", str(config),
            "--output_file", str(output_path),
        ],
        input=text + "\n",
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env=PIPER_ENV,
    )

    elapsed = time.perf_counter() - start

    if result.returncode != 0:
        raise RuntimeError(
            f"{lang} Piper 실패: "
            + result.stderr.strip()
        )

    return elapsed


def send_general_to_btd700(wav_path) -> bool:
    """Hand the untouched Korean microphone WAV to BTD700 (normal priority)."""
    raw_fd = os.environ.get("SAYFE_KO_FAST_PATH_FD")
    if raw_fd is None:
        print("[BTD700 PTT] unavailable: the Controller does not own the BTD700", flush=True)
        return False
    try:
        payload = json.dumps({"wav_path": str(wav_path), "language": "ko", "zone": "",
                              "request_id": "", "general": True},
                             ensure_ascii=False, separators=(",", ":"))
        os.write(int(raw_fd), (payload + "\n").encode("utf-8"))
    except (ValueError, OSError) as error:
        print(f"[BTD700 PTT] request failed: {error}", flush=True)
        return False
    return True


def run_one_tts_streaming(lang, text, output_path, playback):
    """Keep the archival WAV, while Piper raw PCM reaches Auracast immediately."""
    from src.translation.language_support import invalid_language_status
    language_error = invalid_language_status([lang], supported=("en", "zh", "vi", "ru", "th"))
    if language_error:
        return language_error
    from src.translation.language_support import blocked_broadcast_languages, broadcast_block_status
    if blocked_broadcast_languages([lang]):
        return broadcast_block_status([lang])
    from src.audio.foreign_slots import runtime_assignment
    assignment, slot_error = runtime_assignment()
    if slot_error:
        return slot_error
    model, config = MODELS[lang]
    slot = assignment.slot_for(lang)
    elapsed, chunks = playback.stream_slot_piper(
        slot,
        text,
        piper=PIPER,
        model=model,
        config=config,
        wav_path=output_path,
        env=PIPER_ENV,
    )
    return elapsed



def warm_up_runtime():
    """
    실제 사용자 첫 발화 전에 Whisper/NLLB/Piper를 한 번 실행하여
    cold-start 지연을 초기화 단계에서 흡수한다.
    """

    print("Runtime warm-up 시작...", flush=True)

    # -----------------------------------------------------
    # 1. Whisper warm-up
    # -----------------------------------------------------
    warmup_wav_candidates = [
        ROOT / "final" / "data" / "old_test_audio" / "stt_test.wav",
        ROOT / "data" / "old_test_audio" / "stt_test.wav",
        ROOT / "vad_test" / "utterance_20260814_222842.wav",
    ]

    warmup_wav = next(
        (p for p in warmup_wav_candidates if p.exists()),
        None,
    )

    if warmup_wav is None:
        raise FileNotFoundError(
            "Whisper warm-up용 WAV를 찾을 수 없습니다."
        )

    start = time.perf_counter()
    _ = transcribe_audio(warmup_wav)
    print(
        f"  Whisper warm-up : {time.perf_counter() - start:.3f}s",
        flush=True,
    )

    # -----------------------------------------------------
    # 2. NLLB warm-up
    # -----------------------------------------------------
    start = time.perf_counter()

    warm_translation = None
    if OUTPUT_LANGUAGES:
        warm_translation = translate_dual_safe(
            "안전모를 착용하세요"
        )
        print(
            f"  NLLB warm-up    : {time.perf_counter() - start:.3f}s",
            flush=True,
        )
    else:
        print("  NLLB warm-up    : skipped (KO only)", flush=True)

    # -----------------------------------------------------
    # 3. EN/ZH/VI Piper warm-up
    # -----------------------------------------------------
    warm_dir = OUTPUT_ROOT / "tts_warmup"
    warm_dir.mkdir(parents=True, exist_ok=True)

    warm_paths = {
        lang: warm_dir / f"warm_{lang}.wav"
        for lang in OUTPUT_LANGUAGES
    }

    start = time.perf_counter()

    if OUTPUT_LANGUAGES:
        with ThreadPoolExecutor(max_workers=len(OUTPUT_LANGUAGES)) as executor:
            futures = {
                lang: executor.submit(
                    run_one_tts,
                    lang,
                    warm_translation[lang],
                    warm_paths[lang],
                )
                for lang in OUTPUT_LANGUAGES
            }

            for future in futures.values():
                future.result()

    print(
        f"  Piper warm-up   : {time.perf_counter() - start:.3f}s",
        flush=True,
    )

    print("Runtime warm-up 완료", flush=True)


def process_wav(wav_path: Path):
    total_start = time.perf_counter()

    stem = wav_path.stem

    paths = {
        lang: TTS_ROOT / lang / f"{stem}_{lang}.wav"
        for lang in ("zh", "vi")
    }

    row = {
        "timestamp": datetime.now().isoformat(
            timespec="milliseconds"
        ),
        "input_wav": str(wav_path),
        "en_wav": "",
        "zh_wav": (
            str(paths["zh"])
            if "zh" in OUTPUT_LANGUAGES
            else ""
        ),
        "vi_wav": (
            str(paths["vi"])
            if "vi" in OUTPUT_LANGUAGES
            else ""
        ),
        "status": "error",
        "error": "",
    }

    try:
        from src.translation.language_support import invalid_language_status
        from os import environ
        language_error = invalid_language_status([lang.strip() for lang in environ.get("SAYFE_LANGUAGES", "ko,zh,vi").split(",") if lang.strip()])
        if language_error:
            row.update({"status": language_error["status"], "all_safe": False, "error": language_error["error"]})
            return language_error["status"]
        from src.audio.foreign_slots import runtime_assignment
        _, slot_error = runtime_assignment()
        if slot_error:
            row.update({"status": slot_error["status"], "all_safe": False,
                        "error": slot_error["error"]})
            print("[SAY:FE GPU]", slot_error, flush=True)
            return slot_error["status"]
        # Fast Path generation at the start of this utterance.  A Fast Path
        # preempt() during STT/NLLB invalidates this (stale) utterance; the
        # Auracast class only protects PCM produced after its TTS has begun.
        playback_start_generation = (
            get_auracast_playback().current_generation()
            if PTT_BIG_OUTPUTS
            else None
        )

        def ptt_blocked_groups():
            """Whether a Fast Path event currently owns the foreign output queue."""
            from src.safety.fast_path import emergency_active
            big = bool(PTT_BIG_OUTPUTS) and (
                any(emergency_active(o) for o in PTT_BIG_OUTPUTS)
                or get_auracast_playback().current_generation() != playback_start_generation
            )
            return big, False

        # STT
        start = time.perf_counter()
        raw = transcribe_audio(wav_path)

        if not raw:
            stt_sec = time.perf_counter() - start

            row.update({
                "stt_raw": "",
                "stt_corrected": "",
                "stt_sec": f"{stt_sec:.3f}",
                "status": "stt_dropped",
            })

            print(f"[PTT] dropped low-confidence speech ({stt_sec:.2f}s)", flush=True)

            return "stt_dropped"
        stt_sec = time.perf_counter() - start

        # Whisper RAW is retained verbatim. Domain recovery runs before every
        # general Korean normalization stage.
        from src.stt.construction_stt_recovery import (
            recover_construction_stt,
            unverified_field_block_reason,
        )

        recovery = recover_construction_stt(raw)
        recovered = recovery["corrected"]
        stt_corrected = normalize_text(recovered)

        construction_result = normalize_construction_korean(
            stt_corrected
        )
        corrected = construction_result["normalized"]

        # Persist and show STT evidence before translation so blocked/error
        # paths retain the untouched RAW and the recovered text as well.
        row.update({
            "stt_raw": raw,
            "stt_corrected": corrected,
            "stt_sec": f"{stt_sec:.3f}",
        })

        # -------------------------------------------------
        # Gold Set 22개 문장 우선 매칭 + Semantic Guard
        #
        # 1순위: Whisper STT 원문
        # 2순위: 일반 정규화 문장
        # 3순위: 건설용어 교정 문장
        #
        # 매칭되면 NLLB를 건너뛰고 검증 ZH/VI를 사용한다.
        # 매칭되지 않으면 기존 NLLB + Safety Guard를 그대로 사용한다.
        # -------------------------------------------------

        from src.translation.verified_site_translations import (
            get_guarded_verified_translation,
        )

        verified = (
            get_guarded_verified_translation(recovered)
            or get_guarded_verified_translation(stt_corrected)
            or get_guarded_verified_translation(corrected)
            or get_guarded_verified_translation(raw)
        )

        verified_used = False

        # KO-only mode is a direct BTD 700 path.
        if OUTPUT_LANGUAGES:
            if verified is not None:
                start = time.perf_counter()

                tr = verified

                translation_sec = (
                    time.perf_counter() - start
                )

                verified_used = True


            else:
                start = time.perf_counter()
                try:
                    tr = translate_dual_safe(corrected)
                except Exception as error:
                    # Retry translation without the semantic validator. A
                    # validator result must not gate a produced translation.
                    print(
                        f"[SEMANTIC GUARD] Validation path failed; retrying translation without broadcast gate: {type(error).__name__}: {error}",
                        flush=True,
                    )
                    try:
                        tr = translate_dual_batch(corrected)
                        tr["fallback_used"] = True
                    except Exception as fallback_error:
                        print(
                            f"[PTT] translation backend unavailable; foreign channels will stay silent: {type(fallback_error).__name__}: {fallback_error}",
                            flush=True,
                        )
                        tr = {
                            "zh": "",
                            "vi": "",
                            "fallback_used": True,
                            "all_safe": None,
                        }

                translation_sec = (
                    time.perf_counter() - start
                )

                verified_used = tr.get(
                    "verified_translation_used",
                    False,
                )

            # Retry an empty language independently. If translation remains
            # empty, leave that channel silent; never send Korean as a foreign
            # language substitute.
            for lang in OUTPUT_LANGUAGES:
                if not str(tr.get(lang) or "").strip():
                    try:
                        plain = translate_dual_batch(corrected)
                        if str(plain.get(lang) or "").strip():
                            tr[lang] = plain[lang]
                    except Exception as fallback_error:
                        print(
                            f"[PTT] {lang} translation retry failed: {type(fallback_error).__name__}: {fallback_error}",
                            flush=True,
                        )
                if not str(tr.get(lang) or "").strip():
                    tr["fallback_used"] = True
                    print(
                        f"[PTT] {lang} translation empty; skipping foreign channel",
                        flush=True,
                    )

            block_reasons = unverified_field_block_reason(
                raw, recovered, corrected, tr, recovery
            )
            validation = tr.get("safety_validation") or {}
            general_unchecked = (
                tr.get("general_unchecked") is True
                and validation.get("checked") is False
                and tr.get("all_safe") is None
                and bool(tr.get("zh") and tr.get("vi"))
            )
            # Translation validation is retained as diagnostic metadata, but
            # it no longer gates TTS.  A dubious translation should still be
            # sent to the configured output languages as requested.
            if (
                tr.get("blocked")
                or (tr.get("all_safe") is not True and not general_unchecked)
                or block_reasons
            ):
                import json
                validation = tr.get("safety_validation") or tr
                row["error"] = json.dumps({
                    "block_reasons": block_reasons,
                    "required_concepts": validation.get("required_concepts", []),
                    "zh_missing": validation.get("zh_missing", []),
                    "vi_missing": validation.get("vi_missing", []),
                    "raw_zh": tr.get("raw_zh", tr.get("zh", "")),
                    "raw_vi": tr.get("raw_vi", tr.get("vi", "")),
                }, ensure_ascii=False)
                if block_reasons:
                    print(
                        "[SEMANTIC GUARD] Translation validation warning (broadcast continues):",
                        ", ".join(block_reasons),
                    )
                else:
                    print("[SEMANTIC GUARD] Translation validation warning (broadcast continues).")

        else:
            tr = {
                "zh": "",
                "vi": "",
                "fallback_used": False,
                "all_safe": True,
            }
            translation_sec = 0.0

        # ZH/VI Piper stdout is streamed to independent queues.  WAV files are
        # still saved for evaluation, but neither WAV completion nor the peer
        # language can delay first Auracast PCM.
        start = time.perf_counter()

        tts_each = {}
        stream_to_nrf = {lang: False for lang in OUTPUT_LANGUAGES}
        playback = None

        if OUTPUT_LANGUAGES:
            big_blocked, _ = ptt_blocked_groups()
            stream_to_nrf = {
                "zh": "BIG0" in PTT_OUTPUTS and not big_blocked and bool(str(tr.get("zh") or "").strip()),
                "vi": "BIG1" in PTT_OUTPUTS and not big_blocked and bool(str(tr.get("vi") or "").strip()),
            }
            translatable_languages = tuple(
                lang for lang in OUTPUT_LANGUAGES
                if str(tr.get(lang) or "").strip()
            )
            with ThreadPoolExecutor(
                max_workers=max(1, len(translatable_languages))
            ) as executor:

                playback = get_auracast_playback()

                # nRF outputs stream Piper PCM straight into BIG 0 / BIG 1; a language that is only needed
                # for the BTD700 (or whose nRF output is busy) is synthesised to its WAV only.
                futures = {
                    lang: (
                        executor.submit(run_one_tts_streaming, lang, tr[lang], paths[lang], playback)
                        if stream_to_nrf[lang]
                        else executor.submit(run_one_tts, lang, tr[lang], paths[lang])
                    )
                    for lang in translatable_languages
                }

                future_languages = {
                    future: lang
                    for lang, future in futures.items()
                }

                for future in as_completed(
                    future_languages
                ):
                    lang = future_languages[future]
                    tts_each[lang] = future.result()

            # Keep the full microphone announcement if a Fast Path event was
            # active before synthesis or interrupted the live PCM stream. The
            # archival WAV is complete even when the emergency cleared queued
            # PCM, so enqueue it once the warning has finished.
            if playback is not None and (
                not all(stream_to_nrf.values())
                or playback.current_generation() != playback_start_generation
            ):
                from src.safety.fast_path import emergency_active

                while True:
                    while emergency_active():
                        time.sleep(0.1)
                    generation = playback.current_generation()
                    for lang in translatable_languages:
                        if paths[lang].is_file():
                            playback.enqueue_wav(lang, paths[lang])
                    if playback.current_generation() == generation:
                        break

        tts_wall = time.perf_counter() - start

        # BTD700: queue the untouched Korean source speech. The playback owner
        # drains emergency audio first and then resumes this general queue.
        ko_requested = False
        if "BTD700" in PTT_OUTPUTS:
            ko_requested = send_general_to_btd700(wav_path)

        total_sec = time.perf_counter() - total_start

        row.update({
            "stt_raw": raw,
            "stt_corrected": corrected,
            "en": "",
            "zh": (
                tr["zh"]
                if "zh" in OUTPUT_LANGUAGES
                else ""
            ),
            "vi": (
                tr["vi"]
                if "vi" in OUTPUT_LANGUAGES
                else ""
            ),
            "stt_sec": f"{stt_sec:.3f}",
            "translation_sec": f"{translation_sec:.3f}",
            "tts_wall_sec": f"{tts_wall:.3f}",
            "post_utterance_total_sec": f"{total_sec:.3f}",
            "fallback_used": tr.get(
                "fallback_used"
            ),
            "all_safe": tr.get(
                "all_safe"
            ),
            "status": "ok",
        })

        zh_sent = isinstance(tts_each.get("zh"), (int, float))
        vi_sent = isinstance(tts_each.get("vi"), (int, float))
        print(f"[PTT] ok · KOR→BTD700={ko_requested} · ZH→BIG0={zh_sent} · VI→BIG1={vi_sent} · {total_sec:.2f}s", flush=True)

    except Exception as exc:
        row["error"] = (
            f"{type(exc).__name__}: {exc}"
        )

        print(
            "WORKER ERROR:",
            row["error"],
        )

    finally:
        append_csv(row)

    return row["status"]


def main():
    require_hardware_enabled()
    from src.translation.language_support import invalid_language_status
    language_error = invalid_language_status(SELECTED_LANGUAGES)
    if language_error:
        print("[SAY:FE GPU]", language_error, flush=True)
        return
    from src.translation.language_support import blocked_broadcast_languages, broadcast_block_status
    if blocked_broadcast_languages(SELECTED_LANGUAGES):
        print("[SAY:FE GPU]", broadcast_block_status(SELECTED_LANGUAGES), flush=True)
        return
    from src.audio.foreign_slots import runtime_assignment
    _, slot_error = runtime_assignment()
    if slot_error:
        print("[SAY:FE GPU]", slot_error, flush=True)
        return
    # Fast Path history for the UI (events.jsonl); SAYFE_FAST_PATH_JOURNAL=0 disables it.
    from src.events.fast_path_journal import configure as configure_fast_path_journal
    from src.events.fast_path_journal import default_journal

    configure_fast_path_journal(default_journal())

    print("GPU Worker 초기화 중...")
    print("Whisper + NLLB preload")

    start_whisper_server()
    if OUTPUT_LANGUAGES:
        load_model()
    else:
        print("NLLB preload skipped (KO only)")

    # 실제 사용자 입력 전에 cold-start 제거
    warm_up_runtime()

    # RFCOMM recv/accept are blocking, so Vision events are received by a
    # daemon thread.  It lives in this process to share the existing Fast Path
    # Auracast singleton and its preemption generation.
    bluetooth_listener = start_bluetooth_event_listener()

    # This process inherited SAYFE_KO_FAST_PATH_FD from ui_mic_controller,
    # so gas alerts must enter Fast Path here (never through direct playback).
    def trigger_gas_fast_path(_mq):
        from src.safety.fast_path import trigger_fast_path

        result = trigger_fast_path("GAS_DANGER")
        if not (isinstance(result, dict) and "event" in result):
            print(f"[SAY:FE GAS] GAS_DANGER NOT delivered: {result}", flush=True)
        elif result.get("deduplicated"):
            print("[SAY:FE GAS] GAS_DANGER already being delivered (duplicate ignored)", flush=True)
        else:
            ko_note = "" if result.get("ko_requested") else " - KO(BTD700) 요청 실패"
            print(f"[SAY:FE GAS] GAS_DANGER queued (큐 등록; 수신기 재생 아님){ko_note}", flush=True)
        return result

    gas_receiver = start_esp32_ble_gas_receiver(trigger_gas_fast_path)

    # The final UI disables the legacy receiver above (SAYFE_GAS_ENABLED=0)
    # because the UI process owns the single ESP32 BLE link.  In that case the
    # worker follows the UI's gas_status.json instead (no second BLE link).
    gas_bridge = None
    if gas_receiver is None:
        from src.sensors.gas_status_fast_path import start_gas_status_fast_path

        gas_bridge = start_gas_status_fast_path(trigger_gas_fast_path)

    # Vision explosion / siren events (vision.audio_events of the TCP 8766
    # heartbeat, republished by the UI in vision_status.json).  Disabled unless
    # SAYFE_AUDIO_EVENT_FASTPATH=1; the WAVs are unreviewed candidates.
    def trigger_audio_event_fast_path(fast_path_event, zone=None):
        from src.safety.fast_path import trigger_fast_path

        # A/B is also passed by the excavator/explosion bridges in explicit SITE mode;
        # Fast Path itself decides whether to use it or broadcast all three languages.
        if zone is None:
            return trigger_fast_path(fast_path_event)
        return trigger_fast_path(fast_path_event, zone=zone)

    from src.sensors.audio_event_fast_path import start_audio_event_fast_path

    audio_event_bridge = start_audio_event_fast_path(trigger_audio_event_fast_path)

    # Vision excavator risk (GET /api/status: risk=DANGER + intrusion_detected) ->
    # the same WORKER_IN_EQUIPMENT_ZONE Fast Path as the RFCOMM listener.  Disabled
    # unless SAYFE_VISION_RISK_FASTPATH=1; independent of the ESP32-C3 control link.
    from src.sensors.vision_risk_fast_path import start_vision_risk_fast_path

    from src.safety.fast_path import emergency_active as fast_path_emergency_active

    # is_busy: repeat warnings are skipped while any Fast Path warning is still being delivered.
    # Vision DANGER by event_id (vision.final_risk of the TCP heartbeat): one broadcast per new
    # event_id.  Disabled unless SAYFE_VISION_DANGER_EVENT_FASTPATH=1.  When it is on it is THE
    # excavator source and the HTTP risk bridge above is not started, so one danger can never be
    # announced twice by two different sources.
    from src.sensors.vision_danger_event_fast_path import start_vision_danger_event_fast_path

    vision_danger_bridge = start_vision_danger_event_fast_path(trigger_audio_event_fast_path)
    if vision_danger_bridge is not None:
        print("[SAY:FE VISION RISK] HTTP risk bridge not started: "
              "SAYFE_VISION_DANGER_EVENT_FASTPATH=1 is the excavator source", flush=True)
        vision_risk_bridge = None
    else:
        vision_risk_bridge = start_vision_risk_fast_path(
            trigger_audio_event_fast_path, is_busy=fast_path_emergency_active)

    print("WORKER_READY", flush=True)

    try:
        for line in sys.stdin:
            path_text = line.strip()

            if not path_text:
                continue

            if path_text == "__QUIT__":
                break

            wav_path = Path(path_text)

            status = process_wav(wav_path)

            print(
                f"WORKER_DONE\t{status}",
                flush=True,
            )

    finally:
        if gas_receiver is not None:
            gas_receiver.stop()
        if gas_bridge is not None:
            gas_bridge.stop()
        if audio_event_bridge is not None:
            audio_event_bridge.stop()
        if vision_risk_bridge is not None:
            vision_risk_bridge.stop()
        if vision_danger_bridge is not None:
            vision_danger_bridge.stop()
        if bluetooth_listener is not None:
            bluetooth_listener.stop()
        stop_whisper_server()
        stop_auracast_playback()
        print("WORKER_STOPPED", flush=True)


if __name__ == "__main__":
    main()
