"""Read-only view-models for the SAYFE demo UI.

Nothing in this module sends audio, writes a status file, touches a device, consumes an event
queue or changes a threshold.  It only *reads* files the system already writes
(``events.jsonl``, ``fast_path_timing.jsonl``, ``safe_path_log.csv``, ``gas_ble_auto.log``) and
turns them into what the operator screen shows:

* :func:`build_broadcast_view`  - the main card (general / emergency / standby) incl. the three
  language sentences;
* :func:`build_devices`         - the five device cards and the header pills;
* :class:`RecordStore`          - server-side paged / filtered / searchable full history.

Honesty rules that the code enforces:

* an emergency is "PCM 출력 중" only when a PCM write (``*_FIRST_WRITE`` / ``BTD700_PCM_WRITE``) was logged for the same
  ``journal_id`` and no drain / timeout / expected end has passed;  PCM *queued* alone is
  "큐 등록 · 출력 확인 중";
* ``OUTPUT_DRAINED`` is an output-queue fact, never a receiver acknowledgement;
* sentences come from the real STT/translation row (general broadcast) or from a registry of
  texts that belong to the pre-recorded audio (Fast Path).  Missing text stays missing;
* a location (building / zone) is shown only when the event carries it or ``site_locations.json``
  maps it.
"""

from __future__ import annotations

import csv
import json
import os
import threading
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from src.events.fast_path_journal import FAST_PATH_KIND, group_by_journal, stage_text

KST = timezone(timedelta(hours=9))
LANGS = ("ko", "zh", "vi")

# --------------------------------------------------------------------------- time helpers


def parse_epoch(value: object) -> float | None:
    """ISO / ``YYYY-MM-DD HH:MM:SS`` text -> epoch seconds. Naive text is Korea time."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        parsed = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y%m%d_%H%M%S_%f", "%Y%m%d_%H%M%S"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=KST)
    return parsed.timestamp()


def hms(epoch: float | None) -> str:
    return "" if epoch is None else datetime.fromtimestamp(epoch, KST).strftime("%H:%M:%S")


def ymd(epoch: float | None) -> str:
    return "" if epoch is None else datetime.fromtimestamp(epoch, KST).strftime("%Y-%m-%d")


# --------------------------------------------------------------------------- static knowledge

# (label used in titles, one-line description). Only wording; no thresholds / routing.
KIND_INFO: dict[str, tuple[str, str]] = {
    "GAS": ("가스 위험 감지", "가스 농도 위험 기준 초과"),
    "EXCAVATOR": ("작업자 접근 위험", "굴착기 작업구역 내 작업자 진입"),
    "EXPLOSION": ("폭발 위험 감지", "폭발 의심 음향 감지"),
    "SIREN": ("현장 경보음 감지", "현장 경보음 감지 · 안전관리자 안내 확인"),
    "FALL": ("추락 위험구역 진입", "추락 위험구역 내 작업자 진입"),
}
LANG_NAMES = {"ko": "한국어", "zh": "중국어", "vi": "베트남어"}
LANG_TITLES = {"ko": "한국어 · KOREAN", "zh": "中文 · CHINESE", "vi": "Tiếng Việt · VIETNAMESE"}
PENDING_MAX_AGE_SEC = 10.0      # DETECTED/REQUESTED without QUEUED: after this it is "unconfirmed"
END_GRACE_SEC = 2.0


def _read_json(path: Path) -> dict:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_fast_path_texts(project_root: Path, candidate_dir: Path | None = None) -> dict[str, dict]:
    """kind -> {ko, zh, vi, status, source}. Never invents text."""
    out: dict[str, dict] = {}
    cand = Path(candidate_dir) if candidate_dir else Path(
        os.environ.get("SAYFE_FAST_PATH_CANDIDATE_DIR") or Path(project_root) / "assets" / "fast_path_candidates")
    draft = _read_json(cand / "text" / "draft_texts.json")
    for kind in ("EXPLOSION", "SIREN"):
        entry = draft.get(kind)
        if isinstance(entry, dict):
            out[kind] = {**{lang: (str(entry.get(lang) or "").strip() or None) for lang in LANGS},
                         "status": "draft", "source": "assets/fast_path_candidates/text/draft_texts.json (검수 전 초안)"}
    registry = _read_json(Path(project_root) / "src" / "ui" / "fast_path_texts.json")
    for kind, entry in registry.items():
        if kind.startswith("_") or not isinstance(entry, dict):
            continue
        texts = {lang: (str(entry.get(lang) or "").strip() or None) for lang in LANGS}
        if any(texts.values()) or kind not in out:
            out[kind] = {**texts, "status": str(entry.get("status") or "unverified") if any(texts.values()) else "missing",
                         "source": str(entry.get("source") or "fast_path_texts.json")}
    return out


def load_site_plan(project_root: Path) -> dict[str, Any]:
    """Fixed demo plan: zone -> {building, languages}; event_sites maps zone-less events to a zone."""
    data = _read_json(Path(project_root) / "src" / "ui" / "site_locations.json")
    sites: dict[str, dict[str, Any]] = {}
    for zone, value in data.items():
        if zone.startswith("_") or zone == "event_sites":
            continue
        if isinstance(value, str):
            value = {"building": value}
        if not isinstance(value, dict) or not str(value.get("building") or "").strip():
            continue
        sites[str(zone).strip().upper()] = {
            "building": str(value["building"]).strip(),
            "languages": [x for x in (value.get("languages") or []) if x in LANGS],
        }
    event_sites = {str(k).strip().upper(): str(v).strip().upper()
                   for k, v in (data.get("event_sites") or {}).items() if str(v or "").strip()}
    return {"sites": sites, "event_sites": event_sites}


def load_site_locations(project_root: Path) -> dict[str, str]:
    return {zone: site["building"] for zone, site in load_site_plan(project_root)["sites"].items()}


def resolve_location(head: Mapping[str, Any], site_map: Mapping[str, str]) -> dict[str, Any]:
    zone = str(head.get("zone") or "").strip()
    building = str(head.get("building") or head.get("dong") or head.get("location") or "").strip()
    if not building and zone:
        building = str(site_map.get(zone) or "").strip()
    zone_label = f"{zone}구역" if zone else ""
    prefix = building or zone_label
    shown = " · ".join(x for x in (building, zone_label) if x)
    camera = str(head.get("camera_id") or "").strip()
    return {"prefix": prefix, "label": shown, "known": bool(prefix), "camera": camera,
            "building": building, "zone": zone}


# --------------------------------------------------------------------------- output paths (building mode)

# key, device, language, zone it serves, receiver-facing name (configured value, NOT a verified display)
OUTPUT_PLAN = (
    ("BTD700", "BTD700", "ko", "ALL", "KOREAN", "한국어"),
    ("BIG0", "nRF BIG 0", "zh", "B", "CHINESE", "중국어"),
    ("BIG1", "nRF BIG 1", "vi", "B", "VIETNAMESE", "베트남어"),
)
_OUTPUT_STATE_TEXT = {
    "IPC_ACCEPTED": ("BTD700 IPC 접수", "live"), "PCM_QUEUED": ("PCM 큐 등록", "live"),
    "ALREADY_DELIVERED": ("이미 전달됨", "ok"), "FAILED": ("실패", "bad"),
    "DEDUPLICATED": ("중복 무시", "info"),
}


def describe_outputs(queued: Mapping[str, Any] | None, scope: str, phase: str,
                     proof: Mapping[str, float] | None) -> list[dict[str, str]]:
    """Per-output delivery state from the REAL journal record. Never claims reception."""
    states = (queued or {}).get("outputs") if isinstance(queued, Mapping) else None
    states = states if isinstance(states, Mapping) else {}
    rows = []
    for key, device, lang, zone, channel, role in OUTPUT_PLAN:
        targeted = scope == "ALL" or scope == zone
        if not scope:
            text, tone = "구역 확인 필요", "warn"
        elif not targeted:
            text, tone = "이 이벤트 송출 없음", "none"
        elif key in states:
            text, tone = _OUTPUT_STATE_TEXT.get(str(states[key]), (str(states[key]), "warn"))
        elif phase in ("failed", "unconfirmed"):
            text, tone = "큐 등록 안 됨", "bad"
        elif phase in ("requested", "detected"):
            text, tone = "요청 대기", "warn"
        else:
            text, tone = "상태 기록 없음", "warn"
        write = None
        if targeted and tone in ("live", "ok") and proof:
            hit = proof.get("ko" if key == "BTD700" else "foreign")
            # software hand-off only: the PCM was written into the aplay pipe.  Whether ALSA/the dongle
            # played it and whether a receiver heard it is NOT known here.
            write = f"PCM 파이프 쓰기 {hms(hit)} · ALSA 출력·수신기 청취 미확인" if hit else None
        rows.append({"key": key, "device": device, "channel": channel, "role": role, "targeted": bool(targeted and scope),
                     "state": text, "tone": tone,
                     "write": write or ("PCM 파이프 쓰기 기록 없음" if targeted and scope and tone in ("live", "ok") else ""),
                     "heard": "수신기 청취 미확인"})
    return rows


def build_channels(*, btd700_present: bool, nrf_present: bool) -> list[dict[str, str]]:
    """Static channel plan + live USB presence. Display names are configured values; receiver display is unverified."""
    present = {"BTD700": btd700_present, "BIG0": nrf_present, "BIG1": nrf_present}
    return [{"key": k, "device": d, "channel": c, "role": r, "usb": "USB·ALSA 인식" if present[k] else "USB·ALSA 미검출",
             "usb_ok": bool(present[k]), "name_note": "설정값 · 수신기 표시명 미검증"}
            for k, d, _l, _z, c, r in OUTPUT_PLAN]


# --------------------------------------------------------------------------- fast path groups

_HEAD_KEYS = ("kind", "zone", "camera_id", "vision_event", "vision_event_id", "detected_at", "origin",
              "repeat", "fast_path_event", "building", "dong", "location", "score")


def read_write_evidence(path: Path, *, tail_bytes: int | None = 262144) -> dict[str, dict[str, float]]:
    """journal_id -> {"foreign": ts, "ko": ts} first PCM-write times (software hand-off only)."""
    evidence: dict[str, dict[str, float]] = {}
    try:
        with Path(path).open("rb") as handle:
            if tail_bytes:
                size = handle.seek(0, os.SEEK_END)
                handle.seek(max(0, size - tail_bytes))
                if size > tail_bytes:
                    handle.readline()
            for raw in handle:
                if b"FIRST_WRITE" not in raw and b"BTD700_PCM_WRITE" not in raw:
                    continue
                try:
                    row = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                stamp = row.get("ts")
                jid = row.get("journal_id")
                if not jid or not isinstance(stamp, (int, float)):
                    continue
                # exact stage names only: BTD700_PCM_WRITE_FAILED must never count as a successful write
                stage = row.get("stage")
                key = "foreign" if stage == "FOREIGN_FIRST_WRITE" else \
                    "ko" if stage in ("KO_FIRST_WRITE", "BTD700_PCM_WRITE") else None   # "ko" slot = BTD700
                if key:
                    slot = evidence.setdefault(jid, {})
                    slot[key] = min(slot.get(key, float(stamp)), float(stamp))
    except OSError:
        return {}
    return evidence


def describe_group(records: Sequence[Mapping[str, Any]], *, now: float,
                   evidence: Mapping[str, Mapping[str, float]] | None = None,
                   texts: Mapping[str, Mapping[str, Any]] | None = None,
                   site_map: Mapping[str, str] | None = None,
                   plan: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Fold one ``journal_id`` into a single event with an honest delivery phase."""
    head: dict[str, Any] = {}
    for record in records:
        for key in _HEAD_KEYS:
            value = record.get(key)
            if value not in (None, ""):
                head[key] = value
    kind = str(head.get("kind") or FAST_PATH_KIND.get(str(head.get("fast_path_event") or ""), "") or "")
    label, description = KIND_INFO.get(kind, (kind or "긴급 이벤트", kind or "긴급 이벤트"))
    sites = dict((plan or {}).get("sites") or {})
    if not site_map:
        site_map = {z: v["building"] for z, v in sites.items()}
    if not str(head.get("zone") or "").strip():
        # a zone-less event (gas sensor) takes its zone only from the explicit installation setting
        fixed = ((plan or {}).get("event_sites") or {}).get(kind)
        if fixed:
            head["zone"] = fixed
    loc = resolve_location(head, site_map)
    # Every automatic event uses all physical outputs, independent of kind or zone.
    is_global = True
    if is_global:
        # All events are displayed as whole-site broadcasts; keep the detected location as context.
        names = [v["building"] for _, v in sorted(sites.items())]
        loc = {**loc, "prefix": "전체 현장", "known": True,
               "label": "전체 현장 긴급" + (f" ({'·'.join(names)})" if names else "")
               + (f" · 감지 {loc['building'] or loc['zone']}" if (loc["building"] or loc["zone"]) and kind != "GAS" else "")}
    title = f"{loc['prefix']} {label}".strip()
    repeat = head.get("repeat") if isinstance(head.get("repeat"), int) and head["repeat"] >= 1 else None

    by_stage: dict[str, Mapping[str, Any]] = {}
    for record in records:
        by_stage[str(record.get("stage") or "")] = record
    stamps = [parse_epoch(r.get("timestamp")) or 0.0 for r in records]
    first_epoch = parse_epoch(head.get("detected_at")) or (min(stamps) if stamps else 0.0)
    jid = str(records[0].get("journal_id") or "")
    queued = by_stage.get("QUEUED")
    queued_epoch = parse_epoch(queued.get("timestamp")) if queued else None
    until = None
    for record in records:
        if record.get("stage") in ("QUEUED", "DEDUPLICATED") and isinstance(record.get("active_until"), (int, float)):
            until = max(until or 0.0, float(record["active_until"]))
    proof = (evidence or {}).get(jid) or {}
    written = min(proof.values()) if proof else None
    last_stamp = max(stamps) if stamps else first_epoch

    if queued is not None:
        if "OUTPUT_DRAINED" in by_stage:
            phase = "drained"
        elif "DRAIN_TIMEOUT" in by_stage:
            phase = "timeout"
        elif until is not None and now >= until + END_GRACE_SEC:
            phase = "ended_unconfirmed"
        elif written is not None and queued_epoch is not None and written >= queued_epoch - 1.0:
            phase = "playing"
        else:
            phase = "queued"
    elif "SUPPRESSED" in by_stage:
        phase = "suppressed"
    elif "FAILED" in by_stage:
        phase = "failed"
    elif "DEDUPLICATED" in by_stage:
        phase = "deduplicated"
    elif now - last_stamp > PENDING_MAX_AGE_SEC:
        phase = "unconfirmed"
    elif "REQUESTED" in by_stage:
        phase = "requested"
    else:
        phase = "detected"

    card_status = {
        "playing": "긴급방송 PCM 출력 중", "queued": "긴급방송 큐 등록 · 출력 확인 중",
        "requested": "긴급방송 요청 접수", "detected": "위험 감지 · 방송 요청 대기",
        "drained": "출력 처리 완료", "timeout": "출력 완료 미확인", "failed": "방송 실패",
        "deduplicated": "중복 요청 무시", "suppressed": "자동방송 비활성 · 기록만",
        "ended_unconfirmed": "예상 종료 경과 · 종료 미확인", "unconfirmed": "요청 후 큐 등록 미확인",
    }[phase]
    list_status = {
        "playing": "PCM 출력 중", "queued": "큐 등록", "requested": "요청 접수", "detected": "감지",
        "drained": "출력 처리 완료", "timeout": "출력 완료 미확인", "failed": "실패",
        "deduplicated": "중복 무시", "suppressed": "기록만", "ended_unconfirmed": "종료 미확인",
        "unconfirmed": "큐 등록 미확인",
    }[phase]
    level = {"playing": "live", "queued": "live", "requested": "warn", "detected": "warn", "drained": "ok",
             "timeout": "bad", "failed": "bad", "deduplicated": "info", "suppressed": "info",
             "ended_unconfirmed": "warn", "unconfirmed": "warn"}[phase]

    scope = "ALL"
    out_rows = describe_outputs(queued, scope if scope in ("A", "B", "ALL") else "", phase, proof)
    text_entry = (texts or {}).get(kind) or {}
    sentences = {lang: text_entry.get(lang) for lang in LANGS}
    zone_key = str(loc["zone"]).upper()
    planned = list(sites[zone_key]["languages"]) if zone_key in sites else None
    if is_global:
        planned = ["ko", "zh", "vi"]  # BTD700 Korean + BIG0 Chinese + BIG1 Vietnamese for every event
    actual = None
    if queued is not None:                      # what was REALLY queued (ko request / ZH-VI PCM chunks)
        def _n(value: object) -> bool:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
        actual = {"ko": queued.get("ko_requested") is True,
                  "zh": _n(queued.get("zh_chunks")), "vi": _n(queued.get("vi_chunks"))}
        outputs = queued.get("outputs")
        if isinstance(outputs, dict) and outputs:
            # building mode: BTD700 carries Chinese too, so judge by the per-output result
            ok = {name for name, state in outputs.items() if state in ("IPC_ACCEPTED", "PCM_QUEUED", "ALREADY_DELIVERED")}
            actual["ko"] = "BTD700" in ok
            actual["zh"] = "BIG0" in ok
            actual["vi"] = "BIG1" in ok
    done_tag = {"playing": "PCM 출력 중", "queued": "큐 등록 · 출력 확인 중", "drained": "출력 처리 완료",
                "timeout": "출력 완료 미확인", "ended_unconfirmed": "종료 미확인"}.get(phase, "")
    cards = []
    for lang in LANGS:
        if actual is not None:
            role = "broadcast" if actual[lang] else ("reference" if lang == "ko" else "none")
            tag = done_tag if role == "broadcast" else ("확인용 원문 · 미송출" if role == "reference" else "송출 안 함")
        elif planned is not None:
            role = "planned" if lang in planned else ("reference" if lang == "ko" else "none")
            tag = "송출 예정(설정 기준)" if role == "planned" else ("확인용 원문 · 미송출" if role == "reference" else "송출 안 함")
        else:
            role, tag = "pending", ""
        cards.append({"lang": lang, "name": LANG_TITLES[lang], "role": role, "tag": tag,
                      "text": None if role == "none" else sentences[lang]})
    routing = {"building": loc["building"], "planned": planned,
               "actual": None if actual is None else [k for k in LANGS if actual[k]], "match": None, "note": ""}
    if actual is not None and planned is not None:
        want = set(planned)
        got = {x for x in LANGS if actual[x]}
        routing["match"] = got == want
        if not routing["match"]:
            routing["note"] = ("설정과 다른 언어가 큐에 등록됨 · 건물별 라우팅 미적용 상태: 실제 "
                               + "·".join(LANG_NAMES[k] for k in LANGS if actual[k]))
    stage_lines = []
    for record in records:
        epoch = parse_epoch(record.get("timestamp"))
        stage_lines.append({"time": hms(epoch), "stage": record.get("stage"), "label": stage_text(record)})
    if proof:
        for key, name in (("foreign", "nRF PCM 첫 쓰기(aplay 파이프)"), ("ko", "BTD700 PCM 첫 쓰기(aplay 파이프)")):
            if key in proof:
                stage_lines.append({"time": hms(proof[key]), "stage": f"{key.upper()}_FIRST_WRITE",
                                    "label": f"{name} · 소프트웨어 쓰기 시각 — ALSA 출력·수신기 재생 아님"})
        stage_lines.sort(key=lambda s: s["time"])

    return {
        "journal_id": jid, "kind": kind, "title": title,
        "subtitle": description, "short_label": label,
        "location": loc["label"] or "위치 확인 필요", "location_known": loc["known"], "camera": loc["camera"],
        "zone": loc["zone"], "building": loc["building"], "scope": scope, "is_global": is_global, "outputs": out_rows,
        "phase": phase, "card_status": card_status, "list_status": list_status, "level": level,
        "epoch": first_epoch, "queued_epoch": queued_epoch, "until": until,
        "time": hms(first_epoch), "repeat": repeat, "origin": head.get("origin") or "",
        "vision_event": head.get("vision_event") or "", "score": head.get("score"),
        "sentences": sentences, "cards": cards, "routing": routing,
        "sentence_status": text_entry.get("status") or "missing",
        "sentence_source": text_entry.get("source") or "",
        "stages": stage_lines,
    }


def describe_groups(rows: Sequence[Mapping[str, Any]], *, now: float, evidence=None, texts=None,
                    site_map=None, plan=None) -> list[dict[str, Any]]:
    return [describe_group(records, now=now, evidence=evidence, texts=texts, site_map=site_map, plan=plan)
            for records in group_by_journal(rows).values()]


# --------------------------------------------------------------------------- general (admin) broadcast


def _wav_seconds(path_text: str, allowed_root: Path | None) -> float | None:
    try:
        path = Path(path_text)
        if allowed_root is not None:
            path.resolve().relative_to(Path(allowed_root).resolve())
        with wave.open(str(path), "rb") as handle:
            return handle.getnframes() / float(handle.getframerate())
    except Exception:
        return None


def _to_float(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0


def describe_admin_row(row: Mapping[str, Any], *, now: float, allowed_root: Path | None = None) -> dict[str, Any]:
    """One safe_path_log.csv row -> admin utterance record with an estimated playback window."""
    epoch = parse_epoch(row.get("timestamp"))
    status = str(row.get("status") or "").strip()
    ko = (row.get("stt_corrected") or row.get("stt_raw") or "").strip()
    zh = (row.get("zh") or "").strip()
    vi = (row.get("vi") or "").strip()
    phase, label, level = "done", "처리 완료", "ok"
    if status == "translation_blocked":
        phase, label, level = "blocked", "차단(번역 검증 미통과)", "bad"
    elif status == "stt_dropped":
        phase, label, level = "dropped", "STT 제외", "warn"
    elif status == "preempted_by_fast_path":
        phase, label, level = "preempted", "긴급방송 선점으로 중단", "warn"
    elif status != "ok":
        phase, label, level = "unknown", status or "상태 미확인", "info"
    elif epoch is not None:
        durations = [_wav_seconds(str(row.get(k) or ""), allowed_root) for k in ("input_wav", "zh_wav", "vi_wav")]
        longest = max([d for d in durations if d] or [0.0])
        if longest > 0:
            end = epoch + _to_float(row.get("post_utterance_total_sec")) + longest + 1.5
            if epoch <= now < end:
                phase, label, level = "playing_est", "송출 중(추정)", "ok"   # normal broadcast = green; red is reserved for emergencies
    return {"epoch": epoch, "time": hms(epoch), "status": status, "phase": phase, "list_status": label,
            "level": level, "ko": ko, "zh": zh, "vi": vi, "stt_raw": (row.get("stt_raw") or "").strip()}


# --------------------------------------------------------------------------- devices

DEVICE_LABELS = ("정상", "송출 중", "방송 대기", "연결 확인 필요", "장애", "상태 확인 불가")


def _dev(key: str, name: str, label: str, tone: str, note: str) -> dict[str, str]:
    return {"key": key, "name": name, "label": label, "tone": tone, "note": note}


def vision_device(vision: Mapping[str, Any]) -> dict[str, str]:
    link = str(vision.get("link_status") or "")
    if vision.get("online") is True and link in ("NORMAL", "ONLINE"):
        # The backend supplies current validated health. Recovery flags retain
        # earlier fault/restart history and do not make a recovered link unhealthy.
        return _dev("vision", "VISION", "정상", "ok", "Heartbeat 수신 중")
    if link == "WAITING_FIRST_HEARTBEAT":
        return _dev("vision", "VISION", "연결 확인 필요", "warn", "첫 Heartbeat 대기")
    if link in ("COMM_LOST", "DEVICE_FAULT", "ERROR", "STOPPED"):
        return _dev("vision", "VISION", "장애", "bad", {"COMM_LOST": "통신 끊김", "DEVICE_FAULT": "장치 이상"}.get(link, "수신 중지/오류"))
    return _dev("vision", "VISION", "상태 확인 불가", "unknown", "상태 파일 없음")


def gas_device(gas: Mapping[str, Any]) -> dict[str, str]:
    link = str(gas.get("link_status") or "")
    if gas.get("online") is True and link == "NORMAL":
        return _dev("gas", "GAS BLE", "정상", "ok", "BLE 연결 · Notify 수신 중")
    if link == "WAITING_FIRST_DATA":
        return _dev("gas", "GAS BLE", "연결 확인 필요", "warn", "첫 데이터 대기")
    if link in ("DISCONNECTED", "RX_TIMEOUT", "ERROR", "WORKER_DEAD", "STATUS_STALE", "STOPPED"):
        return _dev("gas", "GAS BLE", "장애", "bad", "BLE 연결/수신 이상")
    return _dev("gas", "GAS BLE", "상태 확인 불가", "unknown", "상태 파일 없음/형식 오류")


def control_device(control_node_status: str | None,
                   control_health: Mapping[str, Any] | None = None) -> dict[str, str]:
    if isinstance(control_health, Mapping) and control_health.get("source") in {"vision_http", "vision_heartbeat"}:
        status = control_health.get("status")
        detail = str(control_health.get("detail") or "Vision CONTROL 상태 확인 필요")
        if status == "ONLINE" and control_health.get("online") is True:
            source = "Vision heartbeat(8766)" if control_health.get("source") == "vision_heartbeat" else "Vision"
            return _dev("control", "CONTROL", "정상", "ok",
                        f"{source} 보고: 연결·Heartbeat 정상 · 제어 명령 ACK/조작 허용은 별도 확인")
        if status in {"WAITING_HEARTBEAT", "DISABLED"}:
            return _dev("control", "CONTROL", "연결 확인 필요", "warn", detail)
        if status in {"UNAVAILABLE", "STATUS_STALE", "UNKNOWN", "INVALID_JSON"}:
            return _dev("control", "CONTROL", "상태 확인 불가", "unknown", detail)
        return _dev("control", "CONTROL", "장애", "bad", detail)
    if isinstance(control_health, Mapping) and control_health.get("source") == "control_ble":
        status = control_health.get("status")
        detail = str(control_health.get("detail") or "CONTROL BLE 상태 확인 필요")
        # The validated health view, not a raw online/connected flag, owns the label.
        if status == "ONLINE" and control_health.get("online") is True:
            return _dev("control", "CONTROL", "정상", "ok",
                        "BLE Heartbeat 수신 중 · 제어 명령 ACK/조작 허용은 별도 확인")
        if status in {"SCANNING", "CONNECTING", "WAITING_HEARTBEAT"}:
            return _dev("control", "CONTROL", "연결 확인 필요", "warn", detail)
        if status in {"INVALID_JSON", "NO_FILE"}:
            return _dev("control", "CONTROL", "상태 확인 불가", "unknown", detail)
        return _dev("control", "CONTROL", "장애", "bad", detail)
    if control_node_status == "ONLINE":
        return _dev("control", "CONTROL", "정상", "ok", "상태 수신 중 · 장치 ACK는 별도 확인")
    if control_node_status == "TIMEOUT":
        return _dev("control", "CONTROL", "장애", "bad", "상태 게시 중단")
    if control_node_status == "OFFLINE":
        return _dev("control", "CONTROL", "장애", "bad", "상태 생산자가 오프라인 보고")
    if control_node_status == "INVALID_JSON":
        return _dev("control", "CONTROL", "상태 확인 불가", "unknown", "제어 상태 파일 형식/시각 오류")
    return _dev("control", "CONTROL", "상태 확인 불가", "unknown", "제어 상태 파일 없음")


def detection_problems(vision: Mapping[str, Any], gas: Mapping[str, Any]) -> list[str]:
    problems = []
    if vision_device(vision)["label"] != "정상":
        problems.append("Vision")
    if gas_device(gas)["label"] != "정상":
        problems.append("Gas")
    return problems


def build_devices(*, vision: Mapping[str, Any], gas: Mapping[str, Any], control_node_status: str | None,
                  running: bool, on_air: bool, nrf_usb_present: bool, emergency: bool = True,
                  control_health: Mapping[str, Any] | None = None) -> list[dict[str, str]]:
    # on-air colour: red only for an emergency; a normal admin broadcast is green
    air_tone = "live" if emergency else "ok"
    if running and on_air:
        audio = _dev("audio", "AUDIO / UI", "송출 중", air_tone, "Controller 실행 · 방송 처리 기록 확인")
    elif running:
        audio = _dev("audio", "AUDIO / UI", "방송 대기", "idle", "Controller 실행 중 · Worker/PCM 별도 확인")
    else:
        audio = _dev("audio", "AUDIO / UI", "방송 대기", "idle", "방송 시작 전 · 화면만 응답")
    if nrf_usb_present and on_air:
        nrf = _dev("auracast", "AURACAST", "송출 중", air_tone, "송신기 USB 오디오 확인 · 수신기 청취 미확인")
    elif nrf_usb_present:
        nrf = _dev("auracast", "AURACAST", "방송 대기", "idle", "송신기 USB 오디오 확인 · 수신기 청취 미확인")
    elif running:
        nrf = _dev("auracast", "AURACAST", "장애", "bad", "송신기 USB 오디오 미검출")
    else:
        nrf = _dev("auracast", "AURACAST", "연결 확인 필요", "warn", "송신기 USB 오디오 미검출")
    return [vision_device(vision), audio, gas_device(gas), control_device(control_node_status, control_health), nrf]


# --------------------------------------------------------------------------- main card


def _sentences_block(texts: Mapping[str, Any] | None) -> dict[str, str | None]:
    return {lang: ((texts or {}).get(lang) or None) for lang in LANGS}


def _plain_cards(texts: Mapping[str, Any], kind: str) -> list[dict[str, Any]]:
    cards = []
    for lang in LANGS:
        text = (texts.get(lang) or None)
        if kind == "general":
            tag = "관리자 원문 · 한국어" if lang == "ko" else ("번역 송출" if text else "")
            role = "broadcast" if text else "pending"
        else:
            tag, role = "", "pending"
        cards.append({"lang": lang, "name": LANG_TITLES[lang], "role": role, "tag": tag, "text": text})
    return cards


def build_broadcast_view(*, now: float, groups: Sequence[Mapping[str, Any]], running: bool,
                         mic_status: str, admin: Mapping[str, Any] | None, problems: Sequence[str],
                         vision_danger: bool = False) -> dict[str, Any]:
    """Decide what the main card shows. Emergency always outranks general."""
    active = [g for g in groups if g["phase"] in ("playing", "queued")]
    pending = [g for g in groups if g["phase"] in ("requested", "detected")]
    done = [g for g in groups if g["phase"] in ("drained", "timeout", "failed", "ended_unconfirmed")]
    last_done = max(done, key=lambda g: g["epoch"], default=None)
    hint = None
    if last_done is not None and now - (last_done["epoch"] or 0) <= 60:
        hint = f"직전 긴급방송 {last_done['time']} · {last_done['title']} · {last_done['list_status']}"

    chosen = max(active, key=lambda g: g["queued_epoch"] or g["epoch"], default=None) \
        or max(pending, key=lambda g: g["epoch"], default=None)
    if chosen is not None and running:
        playing = chosen["phase"] == "playing"
        basis = {
            "playing": "PCM 출력 기록 확인됨 · 수신기 청취는 확인하지 않음",
            "queued": "PCM 큐 등록만 확인됨 · 출력 시작 기록 대기 중",
            "requested": "방송 요청 접수 · 아직 큐 등록 전",
            "detected": "위험 감지 · 방송 요청 전",
        }[chosen["phase"]]
        if chosen["phase"] in ("playing", "queued") and chosen.get("until"):
            basis += f" · 예상 종료 {hms(chosen['until'])}"
        return {
            "mode": "emergency", "tone": "emergency", "badge": "긴급방송",
            "title": chosen["title"], "subtitle": chosen["subtitle"], "location": chosen["location"],
            "location_known": chosen["location_known"], "camera": chosen["camera"],
            "status_text": chosen["card_status"], "basis": basis, "pulse": playing,
            "phase": chosen["phase"], "since": chosen["time"], "kind": chosen["kind"],
            "repeat": chosen["repeat"], "sentences": chosen["sentences"],
            "sentence_status": chosen["sentence_status"], "sentence_source": chosen["sentence_source"],
            "cards": chosen["cards"], "routing": chosen["routing"], "building": chosen["routing"]["building"],
            "scope": chosen.get("scope"), "is_global": chosen.get("is_global", False), "outputs": chosen.get("outputs"),
            "sentence_label": "사전 저장 긴급 안전방송 문장", "hint": None,
        }

    if running and mic_status in ("requested", "listening", "processing") :
        text = {"requested": "관리자 음성 입력 준비 중", "listening": "관리자 음성 입력 중",
                "processing": "안전지시 처리 중 (STT · 번역 · TTS)"}[mic_status]
        return {
            "mode": "general", "tone": "general", "badge": "일반방송", "title": "관리자 안전지시",
            "subtitle": text, "location": "", "location_known": False, "camera": "",
            "status_text": "일반방송 처리 중", "basis": "방송 송출 전 · 처리 단계", "pulse": False,
            "phase": mic_status, "since": "", "kind": "ADMIN", "repeat": None,
            "sentences": {lang: None for lang in LANGS}, "sentence_status": "pending",
            "sentence_source": "", "sentence_label": "관리자 방송 문장", "hint": hint,
            "cards": _plain_cards({}, "pending"), "routing": None, "building": "",
        }

    if running and admin and admin.get("phase") == "playing_est":
        return {
            "mode": "general", "tone": "general", "badge": "일반방송", "title": "일반방송 송출 중",
            "subtitle": "관리자 안전지시", "location": "", "location_known": False, "camera": "",
            "status_text": "일반방송 송출 중", "basis": "TTS 길이 기준 추정 · 출력 확인 기록 없음 · 수신기 청취 미확인",
            "pulse": True, "phase": "playing_est", "since": admin["time"], "kind": "ADMIN", "repeat": None,
            "sentences": {"ko": admin["ko"] or None, "zh": admin["zh"] or None, "vi": admin["vi"] or None},
            "sentence_status": "live", "sentence_source": "실제 STT · 현장용어 정규화 · 번역 결과",
            "cards": _plain_cards({"ko": admin["ko"], "zh": admin["zh"], "vi": admin["vi"]}, "general"),
            "routing": None, "building": "", "sentence_label": "관리자 방송 문장", "hint": hint,
        }

    if not running:
        sub, tone = "방송 시스템 시작 전 · ‘방송 시작’을 눌러 주세요", "idle"
    elif vision_danger:
        sub, tone = "비전 위험 판정 중 · 긴급방송 기록은 없음 (방송 연동 확인 필요)", "warn"
    elif problems:
        # No "감지 장치 확인 필요: Vision/Gas" line on the standby panel (display only): the tone stays "warn", `problems` is
        # still computed, and the device cards / top pills / watchdog keep reporting the real link state.
        sub, tone = "", "warn"
    else:
        sub, tone = "위험 감지 정상 · 활성 긴급 이벤트 없음", "idle"
    return {
        "mode": "standby", "tone": tone, "badge": "대기", "title": "방송 대기 중", "subtitle": sub,
        "location": "", "location_known": False, "camera": "", "status_text": "대기", "basis": "",
        "pulse": False, "phase": "idle", "since": "", "kind": "", "repeat": None,
        "sentences": {lang: None for lang in LANGS}, "sentence_status": "idle", "sentence_source": "",
        "sentence_label": "", "hint": hint, "cards": _plain_cards({}, "idle"), "routing": None, "building": "",
    }


# --------------------------------------------------------------------------- records / history

CATEGORY_LABEL = {"admin": "일반", "emergency": "긴급", "system": "시스템"}
CATEGORY_ORDER = {"emergency": 0, "admin": 1, "system": 2}
FILTERS = ("all", "admin", "emergency", "broadcast", "system")
SORTS = ("time_desc", "time_asc", "type")


def _record(**kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("tags", [])
    kwargs["time"] = hms(kwargs.get("epoch"))
    kwargs["date"] = ymd(kwargs.get("epoch"))
    return kwargs


def _json_lines(path: Path) -> list[dict]:
    rows: list[dict] = []
    try:
        with Path(path).open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    item = json.loads(text)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    rows.append(item)
    except OSError:
        return []
    return rows


class RecordStore:
    """Unified, read-only view of every stored record. Parsed files are cached by (mtime, size)."""

    def __init__(self, *, csv_path: Path, events_path: Path, timing_path: Path,
                 gas_logs: Sequence[Path], project_root: Path, output_root: Path,
                 clock: Callable[[], float] | None = None) -> None:
        self.csv_path, self.events_path, self.timing_path = Path(csv_path), Path(events_path), Path(timing_path)
        self.gas_logs = [Path(p) for p in gas_logs]
        self.project_root, self.output_root = Path(project_root), Path(output_root)
        self._clock = clock
        self._cache: dict[str, tuple[tuple[int, int], Any]] = {}
        self._lock = threading.Lock()

    # -- file cache
    def _cached(self, path: Path, parse: Callable[[Path], Any]) -> Any:
        try:
            stat = path.stat()
            key = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            return parse(path)
        with self._lock:
            hit = self._cache.get(str(path))
            if hit and hit[0] == key:
                return hit[1]
        value = parse(path)
        with self._lock:
            self._cache[str(path)] = (key, value)
        return value

    def journal_rows(self) -> list[dict]:
        return self._cached(self.events_path, _json_lines)

    def csv_rows(self) -> list[dict]:
        def parse(path: Path) -> list[dict]:
            try:
                with path.open("r", encoding="utf-8-sig", newline="") as handle:
                    return [dict(r) for r in csv.DictReader(handle) if r.get("timestamp")]
            except (OSError, UnicodeError, csv.Error):
                return []
        return self._cached(self.csv_path, parse)

    def evidence(self) -> dict[str, dict[str, float]]:
        return self._cached(self.timing_path, lambda p: read_write_evidence(p, tail_bytes=None))

    # -- building
    def all_records(self, now: float | None = None) -> list[dict[str, Any]]:
        import time as _time
        now = now if now is not None else (self._clock() if self._clock else _time.time())
        texts = load_fast_path_texts(self.project_root)
        plan = load_site_plan(self.project_root)
        rows = self.journal_rows()
        records: list[dict[str, Any]] = []

        for g in describe_groups(rows, now=now, evidence=self.evidence(), texts=texts, plan=plan):
            situation = g["title"]
            search = " ".join(str(x) for x in (situation, g["subtitle"], g["location"], g["list_status"],
                                               g["origin"], *[v or "" for v in g["sentences"].values()]))
            records.append(_record(
                id=g["journal_id"], epoch=g["epoch"], cat="emergency", cat_label="긴급",
                situation=situation, status=g["list_status"], level=g["level"],
                tags=["emergency", "broadcast"], search=search.lower(),
                detail={"type": "emergency", **{k: g[k] for k in (
                    "kind", "title", "subtitle", "location", "camera", "phase", "card_status", "origin",
                    "vision_event", "score", "repeat", "sentences", "sentence_status", "sentence_source", "stages")}}))

        for index, item in enumerate(rows):
            if item.get("journal_id"):
                continue
            epoch = parse_epoch(item.get("timestamp"))
            message = str(item.get("message") or item.get("event") or "")
            level = str(item.get("level") or "INFO").upper()
            records.append(_record(
                id=f"event:{index}", epoch=epoch, cat="system", cat_label="시스템",
                situation=message or "시스템 이벤트", status=level.title(),
                level="bad" if level in ("ERROR", "CRITICAL") else "warn" if level in ("WARN", "WARNING", "BLOCK", "DROP") else "info",
                tags=["system"], search=f"{message} {item.get('detail') or ''} {item.get('source') or ''}".lower(),
                detail={"type": "system", "source": item.get("source") or "System", "message": message,
                        "detail": str(item.get("detail") or "")}))

        for index, row in enumerate(self.csv_rows()):
            admin = describe_admin_row(row, now=now, allowed_root=self.output_root)
            raw_zh = raw_vi = block = ""
            error_text = str(row.get("error") or "")
            if error_text:
                try:
                    parsed = json.loads(error_text)
                    if isinstance(parsed, dict):
                        raw_zh, raw_vi = str(parsed.get("raw_zh") or ""), str(parsed.get("raw_vi") or "")
                        block = ", ".join(str(x) for x in parsed.get("block_reasons") or [])
                except ValueError:
                    block = error_text[:300]
            tags = ["admin"] + (["broadcast"] if admin["status"] == "ok" else [])
            search = " ".join([admin["stt_raw"], admin["ko"], admin["zh"], admin["vi"], raw_zh, raw_vi,
                               admin["list_status"], "관리자 안전지시"])
            records.append(_record(
                id=f"admin:{row.get('timestamp')}:{index}", epoch=admin["epoch"], cat="admin", cat_label="일반",
                situation="관리자 안전지시" + (f" · {admin['ko'][:30]}" if admin["ko"] else ""),
                status=admin["list_status"], level=admin["level"], tags=tags, search=search.lower(),
                detail={"type": "admin", "stt_raw": admin["stt_raw"], "stt_corrected": admin["ko"] if admin["ko"] != admin["stt_raw"] else "",
                        "zh": admin["zh"], "vi": admin["vi"], "status": admin["status"],
                        "blocked_zh": raw_zh, "blocked_vi": raw_vi, "block_reasons": block,
                        "stt_sec": row.get("stt_sec") or "", "translation_sec": row.get("translation_sec") or "",
                        "tts_wall_sec": row.get("tts_wall_sec") or "",
                        "total_sec": row.get("post_utterance_total_sec") or ""}))

        for path in self.gas_logs:
            for index, item in enumerate(self._cached(path, _json_lines)):
                epoch = parse_epoch(item.get("at") or item.get("timestamp"))
                stage, result = str(item.get("stage") or ""), str(item.get("result") or "")
                bad = any(w in result.lower() for w in ("error", "fail", "lost", "timeout", "disconnect"))
                records.append(_record(
                    id=f"gas:{path.name}:{index}", epoch=epoch, cat="system", cat_label="시스템",
                    situation=f"가스 BLE · {stage} {result}".strip(), status="오류" if bad else "기록",
                    level="bad" if bad else "info", tags=["system"],
                    search=f"가스 ble {stage} {result} {item.get('name') or ''}".lower(),
                    detail={"type": "system", "source": "gas_ble_auto.log", "message": f"{stage} {result}".strip(),
                            "detail": json.dumps({k: v for k, v in item.items() if k not in ("at",)}, ensure_ascii=False)}))
        return records

    # -- queries
    def query(self, *, flt: str = "all", q: str = "", sort: str = "time_desc", page: int = 1,
              page_size: int = 30, date: str = "", now: float | None = None) -> dict[str, Any]:
        flt = flt if flt in FILTERS else "all"
        sort = sort if sort in SORTS else "time_desc"
        page_size = max(5, min(int(page_size or 30), 100))
        records = self.all_records(now)
        needle = (q or "").strip().lower()
        if needle:
            records = [r for r in records if needle in r["search"]]
        if date:
            records = [r for r in records if r["date"] == date]
        counts = {name: sum(1 for r in records if name == "all" or name in r["tags"] or name == r["cat"]) for name in FILTERS}
        if flt != "all":
            records = [r for r in records if flt == r["cat"] or flt in r["tags"]]
        if sort == "time_asc":
            records.sort(key=lambda r: r["epoch"] or 0.0)
        elif sort == "type":
            records.sort(key=lambda r: (CATEGORY_ORDER.get(r["cat"], 9), -(r["epoch"] or 0.0)))
        else:
            records.sort(key=lambda r: r["epoch"] or 0.0, reverse=True)
        total = len(records)
        pages = max(1, -(-total // page_size))
        page = max(1, min(int(page or 1), pages))
        window = records[(page - 1) * page_size: page * page_size]
        return {"total": total, "page": page, "pages": pages, "page_size": page_size, "counts": counts,
                "rows": [{k: v for k, v in r.items() if k != "search"} for r in window]}

    def recent(self, *, limit: int = 5, since_epoch: float | None = None, now: float | None = None) -> list[dict[str, Any]]:
        """Main-screen list: general + emergency records of the current UI session only."""
        limit = max(1, min(int(limit), 10))
        records = [r for r in self.all_records(now) if r["cat"] in ("admin", "emergency")
                   and r["epoch"] is not None and (since_epoch is None or r["epoch"] >= since_epoch)]
        records.sort(key=lambda r: r["epoch"], reverse=True)
        return [{"id": r["id"], "time": r["time"], "category": r["cat_label"], "situation": r["situation"],
                 "status": r["status"], "level": r["level"]} for r in records[:limit]]
