"""Phase 3D isolated worker benchmark; WAV files only, never playback/broadcast."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import socket
import statistics
import time
import wave

from src.tts.thai_persistent import ThaiPersistentTtsClient


SAME_TEXT = "การประชุมเริ่มเวลา บ่ายสามโมง"
DIFFERENT_TEXTS = [
    "วันนี้กรุณาจัดเก็บอุปกรณ์ให้เรียบร้อย",
    "กรุณารอสักครู่ที่หน้าประตู",
    "วันนี้อากาศดี",
    "ขอบคุณมาก",
    "โปรดตรวจสอบอุปกรณ์ก่อนเริ่มงาน",
]


def save(output_dir, results):
    (output_dir / "results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def raw_request(socket_path, payload):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(5)
        connection.connect(str(socket_path))
        connection.sendall(payload)
        connection.shutdown(socket.SHUT_WR)
        with connection.makefile("rb") as response_file:
            return json.loads(response_file.readline(65537))


def wav_metadata(path):
    with wave.open(str(path), "rb") as wav_file:
        rate = wav_file.getframerate()
        frames = wav_file.getnframes()
        channels = wav_file.getnchannels()
        width = wav_file.getsampwidth()
    return {
        "sample_rate": rate,
        "duration_sec": frames / rate,
        "file_size": path.stat().st_size,
        "channels": channels,
        "sample_width": width,
        "valid": rate == 22050 and frames > 0 and channels == 1 and width == 2,
    }


def summary(rows):
    def metrics(key):
        values = [row[key] for row in rows]
        return {"mean": statistics.mean(values), "min": min(values), "max": max(values)}
    return {
        "request_wall_sec": metrics("request_wall_sec"),
        "synthesis_sec": metrics("synthesis_sec"),
        "wav_duration_sec": metrics("duration_sec"),
        "wav_size": metrics("file_size"),
        "sample_rates": sorted({row["sample_rate"] for row in rows}),
        "passed": sum(row["ok"] and row["valid"] for row in rows),
        "total": len(rows),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    results = {
        "purpose": "isolated_unverified_thai_tts_benchmark_no_broadcast",
        "broadcast_supported": False,
        "verified_translation_used": False,
        "all_safe": False,
    }

    timeout_client = ThaiPersistentTtsClient(startup_timeout=0.001)
    results["startup_timeout_test"] = timeout_client.start()
    timeout_client.shutdown()
    if results["startup_timeout_test"].get("status") != "startup_timeout":
        raise RuntimeError(results["startup_timeout_test"])

    client = ThaiPersistentTtsClient(startup_timeout=20, synthesis_timeout=15)
    try:
        startup = client.start()
        results["startup"] = startup
        save(args.output, results)
        if not startup.get("ok"):
            raise RuntimeError(startup)

        malformed = raw_request(client.socket_path, b"{bad json}\n")
        status_after_malformed = client.request({"op": "status"})
        bad_request = client.request({
            "text": SAME_TEXT, "output_path": "relative.wav", "timeout_sec": 5,
        })
        status_after_bad_request = client.request({"op": "status"})
        results["malformed_request_test"] = {
            "response": malformed,
            "worker_alive_after": status_after_malformed,
            "passed": (not malformed.get("ok") and status_after_malformed.get("ok")),
        }
        results["failed_request_containment_test"] = {
            "response": bad_request,
            "worker_alive_after": status_after_bad_request,
            "passed": (not bad_request.get("ok") and status_after_bad_request.get("ok")),
        }

        rows = []
        benchmark_inputs = [("same", SAME_TEXT)] * 5 + [
            ("different", text) for text in DIFFERENT_TEXTS
        ]
        for index, (group, text) in enumerate(benchmark_inputs, 1):
            output_path = args.output / f"th_{index:02d}.wav"
            response = client.synthesize_wav(text, output_path)
            row = {"index": index, "group": group, "text": text, **response}
            if response.get("ok"):
                row.update(wav_metadata(output_path))
            else:
                row["valid"] = False
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            results["requests"] = rows
            save(args.output, results)

        same_rows = rows[:5]
        different_rows = rows[5:]
        results["same_text_summary"] = summary(same_rows)
        results["different_text_summary"] = summary(different_rows)
        results["wav_pass"] = sum(row["ok"] and row["valid"] for row in rows)
        results["wav_total"] = len(rows)
        rss_values = [row["rss_kib"] for row in rows if row.get("ok")]
        results["memory"] = {
            "after_model_kib": startup["rss_after_model_kib"],
            "after_tltk_warmup_kib": startup["rss_after_warmup_kib"],
            "after_first_synthesis_kib": rss_values[0],
            "after_ten_requests_kib": rss_values[-1],
            "ten_request_min_kib": min(rss_values),
            "ten_request_max_kib": max(rss_values),
            "first_to_tenth_delta_kib": rss_values[-1] - rss_values[0],
            "last_five_plateau": len(set(rss_values[-5:])) == 1,
        }

        timeout_path = args.output / "timeout_must_not_exist.wav"
        timeout_response = client.synthesize_wav(SAME_TEXT, timeout_path, timeout=0.0001)
        timeout_alive = client.request({"op": "status"})
        results["synthesis_timeout_test"] = {
            "response": timeout_response,
            "output_exists": timeout_path.exists(),
            "worker_alive_after": timeout_alive,
            "passed": (
                not timeout_response.get("ok")
                and timeout_response.get("error") == "synthesis_timeout"
                and not timeout_path.exists()
                and timeout_alive.get("ok")
            ),
        }

        old_pid = client.process.pid
        client.process.kill()
        client.process.wait(timeout=5)
        dead_detection = client.request({"op": "status"})
        restart = client.start()
        restart_status = client.request({"op": "status"}) if restart.get("ok") else restart
        restart_path = args.output / "restart_probe.wav"
        restart_synthesis = (
            client.synthesize_wav(SAME_TEXT, restart_path) if restart.get("ok") else restart
        )
        results["crash_restart_test"] = {
            "old_pid": old_pid,
            "dead_detection": dead_detection,
            "restart": restart,
            "status_after_restart": restart_status,
            "synthesis_after_restart": restart_synthesis,
            "passed": (
                dead_detection.get("status") == "worker_dead"
                and restart.get("ok")
                and restart.get("pid") != old_pid
                and restart_status.get("ok")
                and restart_synthesis.get("ok")
            ),
        }
        save(args.output, results)
    finally:
        socket_path = client.socket_path
        shutdown = client.shutdown()
        results["clean_shutdown_test"] = {
            "response": shutdown,
            "worker_alive_after": client.is_alive,
            "socket_exists_after": bool(socket_path and socket_path.exists()),
            "passed": not client.is_alive and not (socket_path and socket_path.exists()),
        }
        save(args.output, results)

    required = [
        results["malformed_request_test"]["passed"],
        results["failed_request_containment_test"]["passed"],
        results["synthesis_timeout_test"]["passed"],
        results["crash_restart_test"]["passed"],
        results["clean_shutdown_test"]["passed"],
        results["wav_pass"] == results["wav_total"] == 10,
    ]
    print(json.dumps(results, ensure_ascii=False, indent=2), flush=True)
    return 0 if all(required) else 1


if __name__ == "__main__":
    raise SystemExit(main())
