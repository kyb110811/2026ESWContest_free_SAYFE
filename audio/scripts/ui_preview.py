#!/usr/bin/env python3
"""UI-only PREVIEW of the SAYFE demo screen (sample data, no hardware, no control).

* serves the exact HTML of ``src/ui/safety_web_final.py`` (extracted with ``ast``; that module is NOT
  imported, so no Vision / BLE / nRF / worker object is ever created);
* every state value is SAMPLE data, labelled as such on screen;
* every non-GET request is answered 403 - no broadcast, mic, mode change or RESET can happen;
* binds 127.0.0.1 only, default port 15001; touches no network setting, no project file.

    python3 -B scripts/ui_preview.py [--port 15001]
"""
from __future__ import annotations

import argparse
import ast
import csv
import json
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from flask import Flask, jsonify, request  # noqa: E402

from src.ui import broadcast_view as bv  # noqa: E402

KST = timezone(timedelta(hours=9))
SCENARIOS = {
    "standby": "방송 대기",
    "general": "일반방송",
    "excavator": "굴착기 · 208동",
    "gas": "가스 · 104동",
    "explosion": "폭발 · 전체",
    "current": "현재 코드 동작(3언어 전체) → 불일치 경고",
    "queued": "큐 등록만 (송출 중 아님)",
    "fault": "장치 장애",
}
# legacy / descriptive names -> canonical scenario
ALIASES = {"excavator104": "excavator", "gas208": "gas", "explosion208": "explosion"}
# canonical scenario -> internal builder key used by view_for()
INTERNAL = {"excavator": "excavator104", "gas": "gas208", "explosion": "explosion208"}


def resolve_scenario(raw: str | None) -> str | None:
    """Scenario is chosen PER REQUEST (no server-global state). Unknown names are an error, never a silent fallback."""
    name = (raw or "general").strip().lower()
    name = ALIASES.get(name, name)
    return name if name in SCENARIOS else None


SOURCE = ROOT / "src/ui/safety_web_final.py"      # --source lets a CANDIDATE copy be previewed instead


def load_real_html() -> str:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "HTML" for t in node.targets):
            return ast.literal_eval(node.value)
    raise SystemExit("HTML constant not found")


BANNER = """<script>
(function(){var SC=new URLSearchParams(location.search).get("scenario")||"general";var f=window.fetch;
window.fetch=function(u,o){try{if(typeof u==="string"&&u.indexOf("/api/")===0){u+=(u.indexOf("?")<0?"?":"&")+"scenario="+encodeURIComponent(SC);}}catch(e){}return f.call(this,u,o);};
function bar(){var b=document.getElementById("pvBar");if(b)document.documentElement.style.setProperty("--pv-h",b.offsetHeight+"px");}
window.addEventListener("load",bar);window.addEventListener("resize",bar);setTimeout(bar,50);})();
</script>
<style>
#pvBar{position:fixed;left:0;right:0;bottom:0;z-index:99999;background:#1e293b;color:#fff;padding:5px 10px;
 font:700 12px/1.25 "Noto Sans CJK KR",sans-serif;display:flex;gap:6px;flex-wrap:wrap;align-items:center}
#pvBar b{background:#f59e0b;color:#111;border-radius:6px;padding:2px 8px}
#pvBar a{color:#fff;text-decoration:none;border:1px solid #64748b;border-radius:6px;padding:2px 8px}
#pvBar a.on{background:#3d5f94;border-color:#3d5f94}
.app{height:calc(100vh - var(--pv-h, 34px))!important}
@media (max-width:1100px){.app{height:auto!important;padding-bottom:60px}}
body::before{content:"PREVIEW · SAMPLE DATA";position:fixed;top:2px;left:50%;transform:translateX(-50%);z-index:99998;font:900 11px sans-serif;
 color:#b45309;background:#fffbeb;border:2px dashed #f59e0b;border-radius:6px;padding:1px 10px}
</style>
<div id="pvBar"><b>미리보기 · 샘플 데이터 · 실제 방송 아님</b>
@@LINKS@@ <span style="opacity:.75">제어 버튼은 서버에서 차단됩니다.</span></div>
"""


def build_app() -> Flask:
    app = Flask(__name__)
    html = load_real_html()
    tmp = tempfile.TemporaryDirectory(prefix="sayfe_ui_preview_")
    app.config["tmp"] = tmp                       # keep alive
    root = Path(tmp.name)
    events, csvp, timing = root / "events.jsonl", root / "safe_path_log.csv", root / "timing.jsonl"
    store_holder: dict = {}

    def iso(epoch: float) -> str:
        return datetime.fromtimestamp(epoch, KST).isoformat(timespec="milliseconds")

    def write_samples(now: float) -> None:
        """Sample history files (relative to now). Written only inside this preview's temp dir."""
        rows = []
        kinds = [("EXCAVATOR", "WORKER_IN_EQUIPMENT_ZONE", "A", "CAM1,CAM2"), ("GAS", "GAS_DANGER", "", ""),
                 ("EXPLOSION", "EXPLOSION_SUSPECTED", "B", "CAM3")]
        for i in range(36):
            kind, ev, zone, cam = kinds[i % 3]
            t = now - 3600 + i * 90
            jid = f"sample:{i}"
            base = {"journal_id": jid, "kind": kind, "fast_path_event": ev, "zone": zone, "camera_id": cam,
                    "detected_at": iso(t), "origin": "미리보기 샘플"}
            rows.append({**base, "timestamp": iso(t), "stage": "DETECTED"})
            rows.append({**base, "timestamp": iso(t + .1), "stage": "QUEUED", "active_until": t + 6})
            rows.append({**base, "timestamp": iso(t + 5.4), "stage": "OUTPUT_DRAINED", "drained_after_sec": 5.3})
        rows.append({"timestamp": iso(now - 120), "level": "WARN", "source": "System", "message": "[샘플] 가스 BLE 재연결 시도"})
        events.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        fields = ["timestamp", "stt_raw", "stt_corrected", "zh", "vi", "stt_sec", "translation_sec", "tts_wall_sec",
                  "post_utterance_total_sec", "status", "error"]
        with csvp.open("w", encoding="utf-8-sig", newline="") as h:
            w = csv.DictWriter(h, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerow({"timestamp": iso(now - 300)[:-6], "stt_raw": "[샘플] 고소작업 전 안전대 체결 확인", "stt_corrected": "[샘플] 고소작업 전 안전대 체결 확인하세요",
                        "zh": "[样本] 高处作业前请确认已系好安全带", "vi": "[Mẫu] Hãy kiểm tra dây an toàn trước khi làm việc trên cao",
                        "stt_sec": "0.7", "translation_sec": "1.2", "tts_wall_sec": "2.0", "post_utterance_total_sec": "4.1", "status": "ok"})
            w.writerow({"timestamp": iso(now - 900)[:-6], "stt_raw": "[샘플] 나라시 다시 밀어", "status": "translation_blocked",
                        "error": json.dumps({"block_reasons": ["sample"], "raw_zh": "[样本]", "raw_vi": "[Mẫu]"}, ensure_ascii=False)})
        timing.write_text("", encoding="utf-8")

    def store() -> bv.RecordStore:
        if "s" not in store_holder:
            write_samples(time.time())
            store_holder["s"] = bv.RecordStore(csv_path=csvp, events_path=events, timing_path=timing, gas_logs=[],
                                               project_root=ROOT, output_root=root)
        return store_holder["s"]

    SAMPLE_TEXTS = {
        "EXCAVATOR": {"ko": "[샘플] 굴착기 작업구역입니다. 즉시 벗어나십시오.", "zh": "[样本] 这里是挖掘机作业区域，请立即离开。",
                      "vi": "[Mẫu] Đây là khu vực máy xúc đang hoạt động. Hãy rời khỏi ngay lập tức.", "status": "preview", "source": "미리보기 샘플 문장"},
        "GAS": {"ko": "[샘플] 가스 농도가 위험합니다. 즉시 대피하십시오.", "zh": "[样本] 气体浓度危险，请立即撤离。",
                "vi": "[Mẫu] Nồng độ khí nguy hiểm. Hãy sơ tán ngay.", "status": "preview", "source": "미리보기 샘플 문장"},
        "EXPLOSION": {**bv.load_fast_path_texts(ROOT).get("EXPLOSION", {}), "status": "draft"},
    }

    def view_for(name: str) -> dict:
        name = INTERNAL.get(name, name)
        now = time.time()
        ok = {"link_status": "NORMAL", "online": True}
        vision, gas, control, usb, running, mic = ok, ok, "ONLINE", True, True, "ready"
        groups, admin = [], None
        plan = bv.load_site_plan(ROOT)
        plan["event_sites"] = {"GAS": "B"}                     # preview only: pretend the gas sensor is in 208동
        if name in ("excavator104", "gas208", "explosion208", "current", "queued"):
            kind, ev, zone, cam = {"excavator104": ("EXCAVATOR", "WORKER_IN_EQUIPMENT_ZONE", "A", "CAM1,CAM2"),
                                   "current": ("EXCAVATOR", "WORKER_IN_EQUIPMENT_ZONE", "A", "CAM1,CAM2"),
                                   "queued": ("EXCAVATOR", "WORKER_IN_EQUIPMENT_ZONE", "A", "CAM1,CAM2"),
                                   "gas208": ("GAS", "GAS_DANGER", "", ""),
                                   "explosion208": ("EXPLOSION", "EXPLOSION_SUSPECTED", "B", "CAM3")}[name]
            jid = f"preview:{name}"
            base = {"journal_id": jid, "kind": kind, "fast_path_event": ev, "zone": zone, "camera_id": cam,
                    "detected_at": iso(now - 2), "origin": "미리보기 샘플", "repeat": None}
            if name in ("current", "queued"):
                chunks = {"ko_requested": True, "zh_chunks": 261, "vi_chunks": 223}      # what the code does today
            elif kind == "EXCAVATOR":
                chunks = {"ko_requested": False, "zh_chunks": 261, "vi_chunks": None}    # 104동 plan: Chinese only
            else:
                chunks = {"ko_requested": False, "zh_chunks": 213, "vi_chunks": 184}     # 208동 plan: Chinese + Vietnamese
            recs = [{**base, "timestamp": iso(now - 2), "stage": "DETECTED"},
                    {**base, "timestamp": iso(now - 1.9), "stage": "QUEUED", "active_until": now + 30, **chunks}]
            ev_proof = {} if name == "queued" else {jid: {"foreign": now - 1.8}}
            groups = [bv.describe_group(recs, now=now, evidence=ev_proof, texts=SAMPLE_TEXTS, plan=plan)]
        elif name == "general":
            admin = {"phase": "playing_est", "time": bv.hms(now - 3), "ko": SAMPLE_GEN["ko"], "zh": SAMPLE_GEN["zh"], "vi": SAMPLE_GEN["vi"]}
        elif name == "fault":
            vision = {"link_status": "COMM_LOST", "online": False}
            gas = {"link_status": "RX_TIMEOUT", "online": False}
            control, usb = None, False
        view = bv.build_broadcast_view(now=now, groups=groups, running=running, mic_status=mic, admin=admin,
                                       problems=bv.detection_problems(vision, gas))
        view["status_text"] = "샘플 · " + view["status_text"]
        view["basis"] = "미리보기 샘플 데이터 · 실제 방송 아님" + (" · " + view["basis"] if view["basis"] else "")
        devices = bv.build_devices(vision=vision, gas=gas, control_node_status=control, running=running,
                                   on_air=bool(view["pulse"]), nrf_usb_present=usb,
                                   emergency=view["mode"] == "emergency")
        for d in devices:
            d["note"] = "샘플 · " + d["note"]
        return {"broadcast": view, "devices": devices,
                "site_plan": {"sites": [{"zone": z, "building": v["building"], "languages": v["languages"]}
                                        for z, v in sorted(plan["sites"].items())],
                              "applied": False, "current": "샘플 · 현재 적용: 3언어·3채널(전체 송출)"}}

    SAMPLE_GEN = {"ko": "[샘플] 3층 비계 작업 전 안전난간 상태를 확인하세요.",
                  "zh": "[样本] 三层脚手架作业前，请确认安全护栏状态。",
                  "vi": "[Mẫu] Hãy kiểm tra tình trạng lan can an toàn trước khi làm việc trên giàn giáo tầng 3."}

    @app.get("/")
    def index():
        name = resolve_scenario(request.args.get("scenario"))
        if name is None:
            names = ", ".join(SCENARIOS)
            return (f"<meta charset=utf-8><body style='font:18px sans-serif;padding:30px'><h2>알 수 없는 시나리오: "
                    f"{request.args.get('scenario')!r}</h2><p>사용 가능: {names}</p><p><a href='/?scenario=general'>/?scenario=general</a></p>"), 400
        links = "".join(f'<a href="/?scenario={k}" class="{"on" if k == name else ""}">{v}</a>' for k, v in SCENARIOS.items())
        return html.replace("</body>", BANNER.replace("@@LINKS@@", links) + "</body>")

    @app.get("/api/state")
    def api_state():
        name = resolve_scenario(request.args.get("scenario"))
        if name is None:
            return jsonify({"ok": False, "error": "unknown scenario"}), 400
        base = view_for(name)
        base["preview_scenario"] = name
        base.update({
            "preview": True, "running": True, "languages": ["ko", "zh", "vi"],
            "broadcast_mode": {"mode": "building", "language": "ko", "language_name": "전체 출력 · KOREAN · CHINESE · VIETNAMESE"},
            "mic": {"status": "ready"}, "vision": {"manual_reset_required": False, "recovery_pending": False},
            "vision_observation": {"available": False}, "vision_reset": {"enabled": False},
        })
        r = jsonify(base)
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.get("/api/records")
    def api_records():
        def num(k, d):
            try:
                return int(request.args.get(k, d))
            except ValueError:
                return d
        date = request.args.get("date", "")
        return jsonify(store().query(flt=request.args.get("filter", "all"), q=request.args.get("q", "")[:200],
                                     sort=request.args.get("sort", "time_desc"), page=num("page", 1),
                                     page_size=num("page_size", 30), date=date if len(date) == 10 else ""))

    @app.get("/api/records/recent")
    def api_recent():
        name = INTERNAL.get(resolve_scenario(request.args.get("scenario")) or "", resolve_scenario(request.args.get("scenario")) or "general")
        rows = store().recent(limit=3)
        label = {"excavator104": "104동 작업자 접근 위험", "current": "104동 작업자 접근 위험", "queued": "104동 작업자 접근 위험",
                 "gas208": "208동 가스 위험 감지", "explosion208": "208동 폭발 위험 감지"}.get(name)
        if label:
            rows.insert(0, {"id": "live", "time": bv.hms(time.time() - 2), "category": "긴급",
                            "situation": "[샘플] " + label, "status": "큐 등록" if name == "queued" else "송출 중", "level": "live"})
        elif name == "general":
            rows.insert(0, {"id": "live", "time": bv.hms(time.time() - 3), "category": "일반",
                            "situation": "[샘플] 관리자 안전지시", "status": "송출 중(추정)", "level": "ok"})
        return jsonify({"rows": rows[:3]})

    @app.route("/<path:anything>", methods=["POST", "PUT", "PATCH", "DELETE"])
    @app.route("/", methods=["POST", "PUT", "PATCH", "DELETE"])
    def blocked(anything=""):
        return jsonify({"ok": False, "error": "미리보기 모드: 제어 API는 차단되어 있습니다. 실제 방송/장치는 동작하지 않았습니다."}), 403

    @app.get("/api/<path:rest>")
    def other_api(rest):
        return jsonify({"ok": False, "error": "미리보기에서 제공하지 않는 API"}), 404

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=15001)
    parser.add_argument("--source", type=Path, default=None,
                        help="preview this candidate copy of safety_web_final.py instead of the real one")
    args = parser.parse_args()
    if args.source is not None:
        global SOURCE
        SOURCE = args.source.resolve()
        if not SOURCE.is_file():
            raise SystemExit(f"--source not found: {SOURCE}")
    if args.port == 15000:
        raise SystemExit("15000 is reserved for the real UI")
    build_app().run(host="127.0.0.1", port=args.port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
