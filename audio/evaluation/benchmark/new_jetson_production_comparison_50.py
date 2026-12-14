#!/usr/bin/env python3
"""Run the preserved 50-WAV SAYFE benchmark on the current production stack.

Only benchmark/comparison/<timestamp> is written.  ALSA, nRF5340, BTD700,
Auracast, UI, Vision, Gas, and production output modules are never imported.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any

import psutil


ROOT = Path(__file__).resolve().parents[1]
RECORDING_DIR = ROOT / "data" / "recordings"
REFERENCE_CSV = ROOT / "benchmark" / "stt" / "reference_sentences.csv"
OLD_E2E_CSV = ROOT / "benchmark" / "e2e" / "e2e_50_results.csv"
OLD_STT_CSV = ROOT / "benchmark" / "stt" / "stt_metrics_50.csv"
OLD_TRANSLATION_CSV = (
    ROOT / "benchmark" / "translation" / "translation_50_results.csv"
)
COMPARISON_ROOT = ROOT / "benchmark" / "comparison"

PIPER_DIR = ROOT / "piper_linux" / "piper"
PIPER = PIPER_DIR / "piper"
PIPER_MODELS = {
    "zh": (
        ROOT / "piper_models" / "zh_CN-huayan-medium.onnx",
        ROOT / "piper_models" / "zh_CN-huayan-medium.onnx.json",
    ),
    "vi": (
        ROOT / "piper_models" / "vi_VN-vais1000-medium.onnx",
        ROOT / "piper_models" / "vi_VN-vais1000-medium.onnx.json",
    ),
}

CASE_IDS = tuple(
    [f"N{number:02d}" for number in range(1, 21)]
    + [f"J{number:02d}" for number in range(1, 31)]
)

RESULT_FIELDS = (
    "id", "group", "wav", "success", "error", "reference_ko",
    "stt_raw", "stt_recovered", "stt_corrected", "stt_sec",
    "normalize_sec", "processed_ko", "translation_zh", "translation_vi",
    "raw_zh", "raw_vi", "verified_translation_used", "fallback_used",
    "guard_checked", "initial_zh_safe", "initial_vi_safe", "zh_safe",
    "vi_safe", "all_safe", "operational_translation_generated",
    "safety_validated_pass", "blocked", "unchecked",
    "translation_wall_sec",
    "translation_model_sec", "tts_wall_sec", "zh_tts_first_sec",
    "vi_tts_first_sec", "zh_e2e_first_audio_sec",
    "vi_e2e_first_audio_sec", "both_e2e_first_audio_sec",
    "e2e_complete_sec", "zh_tts_total_sec", "vi_tts_total_sec",
    "tts_success", "tts_generated", "safety_validated_completion",
    "zh_wav", "vi_wav",
)


def percentile(values: list[float], q: float) -> float:
    """Legacy benchmark linear-interpolation percentile."""
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] * (1 - fraction) + ordered[upper] * fraction


def stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {key: 0.0 for key in ("mean", "p50", "p95", "min", "max")}
    return {
        "mean": mean(values),
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "min": min(values),
        "max": max(values),
    }


def parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes"}


def tri_state(value: Any) -> bool | None:
    """Preserve safety states; unknown must never collapse into False."""
    if value is True:
        return True
    if value is False:
        return False
    return None


def csv_tri_state(value: Any) -> bool | str:
    state = tri_state(value)
    return state if state is not None else "unchecked"


def translation_guard_checked(translation: dict[str, Any]) -> bool | None:
    validation = translation.get("safety_validation")
    if isinstance(validation, dict) and "checked" in validation:
        return tri_state(validation.get("checked"))
    if "checked" in translation:
        return tri_state(translation.get("checked"))
    if "required_concepts" in translation:
        return bool(translation.get("required_concepts"))
    return None


def benchmark_safety_state(
    translation: dict[str, Any],
    block_reasons=(),
) -> dict[str, bool | None]:
    """Use the production fail-closed gate: only explicit True may reach TTS."""
    all_safe = tri_state(translation.get("all_safe"))
    safety_validated_pass = (
        all_safe is True
        and not bool(translation.get("blocked"))
        and not bool(block_reasons)
    )
    return {
        "guard_checked": translation_guard_checked(translation),
        "all_safe": all_safe,
        "safety_validated_pass": safety_validated_pass,
        "blocked": not safety_validated_pass,
        "unchecked": all_safe is None,
    }


def as_float(value: Any) -> float | None:
    try:
        if value in (None, ""):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def clean_text(text: str) -> str:
    text = str(text).strip()
    text = re.sub(r"[^\w가-힣 ]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def edit_distance(a: list[str], b: list[str]) -> int:
    previous = list(range(len(b) + 1))
    for index_a, item_a in enumerate(a, start=1):
        current = [index_a]
        for index_b, item_b in enumerate(b, start=1):
            current.append(min(
                previous[index_b] + 1,
                current[index_b - 1] + 1,
                previous[index_b - 1] + (item_a != item_b),
            ))
        previous = current
    return previous[-1]


def error_rate(reference: list[str], hypothesis: list[str]) -> float:
    if not reference:
        return 0.0 if not hypothesis else 1.0
    return edit_distance(reference, hypothesis) / len(reference)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def load_and_validate_inputs() -> dict[str, str]:
    reference_rows = load_csv(REFERENCE_CSV)
    ids = [row["id"].strip() for row in reference_rows]
    if ids != list(CASE_IDS) or len(set(ids)) != 50:
        raise RuntimeError("Reference IDs must exactly be N01-N20 then J01-J30")
    wav_names = sorted(path.name for path in RECORDING_DIR.glob("*.wav"))
    expected_names = sorted(f"{case_id}.wav" for case_id in CASE_IDS)
    if wav_names != expected_names:
        raise RuntimeError("data/recordings must contain exactly the required 50 WAVs")
    return {row["id"].strip(): row["reference"].strip() for row in reference_rows}


def make_result_dir() -> Path:
    COMPARISON_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = COMPARISON_ROOT / stamp
    suffix = 0
    while candidate.exists():
        suffix += 1
        candidate = COMPARISON_ROOT / f"{stamp}_{suffix:02d}"
    candidate.mkdir()
    return candidate


class ResourceMonitor:
    def __init__(self) -> None:
        self.running = False
        self.cpu: list[float] = []
        self.ram: list[float] = []
        self.swap: list[float] = []

    def _run(self) -> None:
        while self.running:
            self.cpu.append(psutil.cpu_percent(interval=None))
            self.ram.append(psutil.virtual_memory().used / 1024 / 1024)
            self.swap.append(psutil.swap_memory().used / 1024 / 1024)
            time.sleep(0.05)

    def start(self) -> None:
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.running = False
        self.thread.join()

    def summary(self) -> dict[str, float]:
        return {
            "cpu_mean_percent": mean(self.cpu) if self.cpu else 0.0,
            "cpu_peak_percent": max(self.cpu) if self.cpu else 0.0,
            "ram_peak_mb": max(self.ram) if self.ram else 0.0,
            "swap_peak_mb": max(self.swap) if self.swap else 0.0,
        }


def start_tegrastats(path: Path):
    executable = shutil.which("tegrastats")
    if not executable:
        for candidate in ("/usr/bin/tegrastats", "/usr/local/bin/tegrastats"):
            if Path(candidate).exists():
                executable = candidate
                break
    if not executable:
        return None, None
    handle = path.open("x", encoding="utf-8")
    process = subprocess.Popen(
        [executable, "--interval", "100"],
        stdout=handle,
        stderr=subprocess.STDOUT,
        text=True,
    )
    return process, handle


def stop_tegrastats(process, handle) -> None:
    if process is not None:
        try:
            process.terminate()
            process.wait(timeout=3)
        except Exception:
            process.kill()
            process.wait()
    if handle is not None:
        handle.close()


def parse_tegrastats(path: Path) -> dict[str, float]:
    if not path.exists():
        return {
            "gpu_mean_percent": 0.0,
            "gpu_peak_percent": 0.0,
            "tegrastats_ram_peak_mb": 0.0,
        }
    gpu: list[float] = []
    ram: list[float] = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        gpu_match = re.search(r"GR3D_FREQ\s+(\d+)%", line)
        ram_match = re.search(r"RAM\s+(\d+)/\d+MB", line)
        if gpu_match:
            gpu.append(float(gpu_match.group(1)))
        if ram_match:
            ram.append(float(ram_match.group(1)))
    return {
        "gpu_mean_percent": mean(gpu) if gpu else 0.0,
        "gpu_peak_percent": max(gpu) if gpu else 0.0,
        "tegrastats_ram_peak_mb": max(ram) if ram else 0.0,
    }


def piper_sample_rate(config_path: Path) -> int:
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    return int(payload["audio"]["sample_rate"])


def read_piper_pcm(
    process: subprocess.Popen,
    wav_path: Path,
    sample_rate: int,
    process_started: float,
    result: dict[str, Any],
) -> None:
    first_audio = None
    total_bytes = 0
    try:
        with wave.open(str(wav_path), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(sample_rate)
            while True:
                read1 = getattr(process.stdout, "read1", None)
                chunk = read1(4096) if read1 is not None else process.stdout.read(4096)
                if not chunk:
                    break
                if first_audio is None:
                    first_audio = time.perf_counter() - process_started
                writer.writeframesraw(chunk)
                total_bytes += len(chunk)
        stderr = process.stderr.read().decode("utf-8", errors="replace")
        returncode = process.wait()
        result.update({
            "first_audio_sec": first_audio,
            "total_sec": time.perf_counter() - process_started,
            "bytes": total_bytes,
            "returncode": returncode,
            "stderr": stderr.strip(),
        })
    except Exception as exc:
        result["exception"] = f"{type(exc).__name__}: {exc}"
        if process.poll() is None:
            process.kill()
            process.wait()


def start_piper(lang: str, text: str, wav_path: Path, env: dict[str, str]):
    model, config = PIPER_MODELS[lang]
    started = time.perf_counter()
    process = subprocess.Popen(
        [str(PIPER), "--model", str(model), "--config", str(config), "--output_raw"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    if process.stdin is None or process.stdout is None or process.stderr is None:
        process.kill()
        raise RuntimeError(f"{lang} Piper pipe unavailable")
    process.stdin.write((text + "\n").encode("utf-8"))
    process.stdin.close()
    result: dict[str, Any] = {}
    thread = threading.Thread(
        target=read_piper_pcm,
        args=(process, wav_path, piper_sample_rate(config), started, result),
    )
    thread.start()
    return thread, result, started


def run_parallel_tts(
    case_id: str,
    zh_text: str,
    vi_text: str,
    tts_dir: Path,
    env: dict[str, str],
) -> dict[str, Any]:
    wall_started = time.perf_counter()
    zh_path = tts_dir / f"{case_id}_zh.wav"
    vi_path = tts_dir / f"{case_id}_vi.wav"
    zh_thread, zh_result, zh_started = start_piper("zh", zh_text, zh_path, env)
    vi_thread, vi_result, vi_started = start_piper("vi", vi_text, vi_path, env)
    zh_thread.join()
    vi_thread.join()
    wall_total = time.perf_counter() - wall_started

    for lang, result in (("zh", zh_result), ("vi", vi_result)):
        if "exception" in result:
            raise RuntimeError(f"{lang} Piper reader failed: {result['exception']}")
        if result.get("returncode") != 0:
            raise RuntimeError(f"{lang} Piper failed: {result.get('stderr', '')}")
        if result.get("first_audio_sec") is None or not result.get("bytes"):
            raise RuntimeError(f"{lang} Piper produced no PCM")

    zh_first = (zh_started - wall_started) + float(zh_result["first_audio_sec"])
    vi_first = (vi_started - wall_started) + float(vi_result["first_audio_sec"])
    return {
        "tts_wall_sec": wall_total,
        "zh_first_audio_sec": zh_first,
        "vi_first_audio_sec": vi_first,
        "both_first_audio_sec": max(zh_first, vi_first),
        "zh_tts_total_sec": float(zh_result["total_sec"]),
        "vi_tts_total_sec": float(vi_result["total_sec"]),
        "tts_success": True,
        "zh_wav": str(zh_path),
        "vi_wav": str(vi_path),
    }


def safe_piper_warmup(result_dir: Path, env: dict[str, str]) -> None:
    warmup_dir = result_dir / "warmup"
    warmup_dir.mkdir()
    result = run_parallel_tts(
        "warmup",
        "请佩戴安全帽。",
        "Hãy đội mũ bảo hộ.",
        warmup_dir,
        env,
    )
    if not result["tts_success"]:
        raise RuntimeError("Piper warm-up failed")


def run_text_pipeline(
    raw: str,
    recover_construction_stt,
    normalize_text,
    normalize_construction_korean,
    get_guarded_verified_translation,
    translate_dual_safe,
    unverified_field_block_reason,
) -> dict[str, Any]:
    normalize_started = time.perf_counter()
    recovery = recover_construction_stt(raw)
    recovered = recovery["corrected"]
    normalized = normalize_text(recovered)
    construction = normalize_construction_korean(normalized)
    corrected = construction["normalized"]
    normalize_sec = time.perf_counter() - normalize_started

    translation_started = time.perf_counter()
    verified = (
        get_guarded_verified_translation(recovered)
        or get_guarded_verified_translation(normalized)
        or get_guarded_verified_translation(corrected)
        or get_guarded_verified_translation(raw)
    )
    fail_closed = {
        "assembly_order_unverified",
        "no_entry_unverified",
    }.intersection(recovery["candidate_types"])
    if verified is None and fail_closed:
        return {
            "recovered": recovered,
            "normalized": normalized,
            "corrected": corrected,
            "normalize_sec": normalize_sec,
            "translation_wall_sec": time.perf_counter() - translation_started,
            "blocked": True,
            "block_reasons": sorted(fail_closed),
            "translation": None,
        }

    translation = verified if verified is not None else translate_dual_safe(corrected)
    block_reasons = unverified_field_block_reason(
        raw, recovered, corrected, translation, recovery
    )
    safety_state = benchmark_safety_state(translation, block_reasons)
    return {
        "recovered": recovered,
        "normalized": normalized,
        "corrected": corrected,
        "normalize_sec": normalize_sec,
        "translation_wall_sec": time.perf_counter() - translation_started,
        "blocked": safety_state["blocked"],
        "safety_state": safety_state,
        "block_reasons": block_reasons,
        "translation": translation,
        "verified_used": verified is not None
        or bool(translation.get("verified_translation_used", False)),
    }


def write_csv(path: Path, rows: list[dict[str, Any]], fields=None) -> None:
    if not rows and fields is None:
        raise ValueError(f"No rows for {path}")
    fieldnames = list(fields or rows[0].keys())
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def values(rows: list[dict[str, Any]], key: str) -> list[float]:
    output = []
    for row in rows:
        value = as_float(row.get(key))
        if value is not None:
            output.append(value)
    return output


def metric_row(
    section: str,
    metric: str,
    meaning: str,
    old: float | int | str,
    new: float | int | str,
    unit: str,
    mode: str = "difference",
) -> dict[str, Any]:
    old_number = as_float(old)
    new_number = as_float(new)
    difference: float | str = ""
    improvement: float | str = ""
    if old_number is not None and new_number is not None:
        difference = new_number - old_number
        if mode == "latency" and old_number != 0:
            improvement = (old_number - new_number) / old_number * 100
        elif mode == "percentage_point":
            improvement = difference
    return {
        "section": section,
        "metric": metric,
        "meaning": meaning,
        "old_jetson": old,
        "new_jetson": new,
        "unit": unit,
        "difference_new_minus_old": difference,
        "improvement": improvement,
        "improvement_unit": (
            "% latency reduction" if mode == "latency"
            else "percentage points" if mode == "percentage_point"
            else ""
        ),
    }


def environment_text() -> str:
    def command(args: list[str]) -> str:
        try:
            return subprocess.run(
                args, capture_output=True, text=True, timeout=10, check=False
            ).stdout.strip() or subprocess.run(
                args, capture_output=True, text=True, timeout=10, check=False
            ).stderr.strip()
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}"

    release = Path("/etc/nv_tegra_release")
    return "\n".join([
        f"timestamp={datetime.now().isoformat()}",
        f"python={sys.version.replace(chr(10), ' ')}",
        f"platform={platform.platform()}",
        f"project={ROOT}",
        f"whisper_server={os.getenv('CONSTRUCTION_SAFETY_WHISPER_SERVER', '')}",
        f"whisper_model={os.getenv('CONSTRUCTION_SAFETY_WHISPER_MODEL', '')}",
        f"nllb_model={os.getenv('CONSTRUCTION_SAFETY_NLLB_MODEL', '')}",
        f"nllb_tokenizer={os.getenv('CONSTRUCTION_SAFETY_NLLB_TOKENIZER', '')}",
        f"translation_device={os.getenv('CONSTRUCTION_SAFETY_TRANSLATION_DEVICE', '')}",
        f"cuda_symlink={Path('/usr/local/cuda').resolve()}",
        "nv_tegra_release=" + (
            release.read_text(encoding="utf-8", errors="ignore").strip()
            if release.exists() else "unavailable"
        ),
        "nvpmodel=" + command(["nvpmodel", "-q"]),
        "root_mount=" + command(["findmnt", "-n", "-o", "SOURCE,FSTYPE,OPTIONS", "/"]),
        "lsblk=" + command(["lsblk", "-o", "NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,MODEL"]),
    ]) + "\n"


def main() -> int:
    sys.path.insert(0, str(ROOT))
    references = load_and_validate_inputs()
    result_dir = make_result_dir()
    tts_dir = result_dir / "tts"
    tts_dir.mkdir()

    from src.safety.construction_rules import normalize_construction_korean
    from src.safety.normalizer import normalize_text
    from src.stt.construction_stt_recovery import (
        recover_construction_stt,
        unverified_field_block_reason,
    )
    from src.stt.whisper_engine import (
        start_whisper_server,
        stop_whisper_server,
        transcribe_audio,
    )
    from src.translation.nllb_engine import load_model, translate_dual_safe
    from src.translation.verified_site_translations import (
        get_guarded_verified_translation,
    )

    for required in (PIPER, *[item for pair in PIPER_MODELS.values() for item in pair]):
        if not required.exists():
            raise FileNotFoundError(required)

    (result_dir / "environment.txt").write_text(environment_text(), encoding="utf-8")
    input_hash_rows = [
        {
            "id": case_id,
            "path": str(RECORDING_DIR / f"{case_id}.wav"),
            "sha256": sha256(RECORDING_DIR / f"{case_id}.wav"),
        }
        for case_id in CASE_IDS
    ]
    write_csv(result_dir / "input_sha256.csv", input_hash_rows)

    piper_env = os.environ.copy()
    piper_env["LD_LIBRARY_PATH"] = (
        str(PIPER_DIR) + ":" + piper_env.get("LD_LIBRARY_PATH", "")
    )

    rows: list[dict[str, Any]] = []
    tegra_path = result_dir / "tegrastats.log"
    resource_monitor = ResourceMonitor()
    tegra_process = tegra_handle = None
    benchmark_started = 0.0

    print(f"RESULT DIRECTORY: {result_dir}", flush=True)
    print("Starting production runtime and warm-up...", flush=True)
    start_whisper_server()
    try:
        load_model()
        warmup_candidates = (
            ROOT / "final" / "data" / "old_test_audio" / "stt_test.wav",
            ROOT / "data" / "old_test_audio" / "stt_test.wav",
            ROOT / "vad_test" / "utterance_20260814_222842.wav",
        )
        warmup_wav = next((path for path in warmup_candidates if path.exists()), None)
        if warmup_wav is None:
            raise FileNotFoundError("Production Whisper warm-up WAV not found")
        transcribe_audio(warmup_wav)
        translate_dual_safe("안전모를 착용하세요")
        safe_piper_warmup(result_dir, piper_env)

        resource_monitor.start()
        tegra_process, tegra_handle = start_tegrastats(tegra_path)
        benchmark_started = time.perf_counter()

        for index, case_id in enumerate(CASE_IDS, start=1):
            wav_path = RECORDING_DIR / f"{case_id}.wav"
            e2e_started = time.perf_counter()
            row: dict[str, Any] = {
                key: "" for key in RESULT_FIELDS
            }
            row.update({
                "id": case_id,
                "group": "GENERAL" if case_id.startswith("N") else "FIELD",
                "wav": str(wav_path),
                "success": False,
                "operational_translation_generated": False,
                "safety_validated_pass": False,
                "blocked": False,
                "unchecked": False,
                "tts_generated": False,
                "safety_validated_completion": False,
                "error": "",
                "reference_ko": references[case_id],
            })
            print(f"[{index:02d}/50] {case_id}", flush=True)

            try:
                stage_started = time.perf_counter()
                raw = transcribe_audio(wav_path)
                row["stt_sec"] = time.perf_counter() - stage_started
                row["stt_raw"] = raw
                if not raw:
                    row["error"] = "stt_dropped"
                    row["all_safe"] = False
                    row["blocked"] = True
                    continue

                processed = run_text_pipeline(
                    raw,
                    recover_construction_stt,
                    normalize_text,
                    normalize_construction_korean,
                    get_guarded_verified_translation,
                    translate_dual_safe,
                    unverified_field_block_reason,
                )
                row.update({
                    "stt_recovered": processed["recovered"],
                    # The legacy CER/WER definition uses the STT correction
                    # stage before construction terminology normalization.
                    "stt_corrected": processed["normalized"],
                    "normalize_sec": processed["normalize_sec"],
                    "processed_ko": processed["corrected"],
                    "translation_wall_sec": processed["translation_wall_sec"],
                })
                translation = processed.get("translation")
                if translation is None:
                    row["all_safe"] = False
                    row["blocked"] = True
                    row["error"] = "translation_blocked: " + ", ".join(
                        processed["block_reasons"]
                    )
                    continue

                verified_used = bool(processed.get("verified_used", False))
                safety_state = processed["safety_state"]
                raw_zh = translation.get("raw_zh", "")
                raw_vi = translation.get("raw_vi", "")
                final_zh = translation.get("zh", "")
                final_vi = translation.get("vi", "")
                operational_translation_generated = bool(
                    (raw_zh or final_zh) and (raw_vi or final_vi)
                )
                row.update({
                    "translation_zh": final_zh,
                    "translation_vi": final_vi,
                    "raw_zh": raw_zh,
                    "raw_vi": raw_vi,
                    "verified_translation_used": verified_used,
                    "fallback_used": bool(translation.get("fallback_used", False)),
                    "guard_checked": csv_tri_state(
                        safety_state["guard_checked"]
                    ),
                    # Verified results bypass NLLB, so NLLB-initial fields are
                    # deliberately blank instead of being misreported as passes.
                    "initial_zh_safe": (
                        "" if verified_used
                        else csv_tri_state(translation.get("initial_zh_safe"))
                    ),
                    "initial_vi_safe": (
                        "" if verified_used
                        else csv_tri_state(translation.get("initial_vi_safe"))
                    ),
                    "zh_safe": csv_tri_state(translation.get("zh_safe")),
                    "vi_safe": csv_tri_state(translation.get("vi_safe")),
                    "all_safe": csv_tri_state(safety_state["all_safe"]),
                    "operational_translation_generated": (
                        operational_translation_generated
                    ),
                    "safety_validated_pass": safety_state[
                        "safety_validated_pass"
                    ],
                    "blocked": safety_state["blocked"],
                    "unchecked": safety_state["unchecked"],
                    "translation_model_sec": float(
                        translation.get("translation_time", 0.0)
                    ),
                })
                if processed["blocked"]:
                    row["error"] = "translation_blocked: " + ", ".join(
                        processed["block_reasons"]
                        or (["unchecked"] if safety_state["unchecked"] else ["safety_guard"])
                    )
                    continue

                tts_started_from_e2e = time.perf_counter()
                tts = run_parallel_tts(
                    case_id,
                    row["translation_zh"],
                    row["translation_vi"],
                    tts_dir,
                    piper_env,
                )
                tts_offset = tts_started_from_e2e - e2e_started
                row.update({
                    **tts,
                    "zh_e2e_first_audio_sec": (
                        tts_offset + tts["zh_first_audio_sec"]
                    ),
                    "vi_e2e_first_audio_sec": (
                        tts_offset + tts["vi_first_audio_sec"]
                    ),
                    "both_e2e_first_audio_sec": tts_offset + tts["both_first_audio_sec"],
                    "e2e_complete_sec": time.perf_counter() - e2e_started,
                    "success": bool(tts["tts_success"]),
                    "tts_generated": bool(tts["tts_success"]),
                    "safety_validated_completion": (
                        bool(tts["tts_success"])
                        and safety_state["safety_validated_pass"] is True
                    ),
                })
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"
                row["e2e_complete_sec"] = time.perf_counter() - e2e_started
            finally:
                if not row["e2e_complete_sec"]:
                    row["e2e_complete_sec"] = time.perf_counter() - e2e_started
                rows.append(row)

    finally:
        benchmark_total = (
            time.perf_counter() - benchmark_started if benchmark_started else 0.0
        )
        if resource_monitor.running:
            resource_monitor.stop()
        stop_tegrastats(tegra_process, tegra_handle)
        stop_whisper_server()

    write_csv(result_dir / "new_jetson_results.csv", rows, RESULT_FIELDS)

    stt_rows = []
    for row in rows:
        reference = row["reference_ko"]
        raw = row["stt_raw"]
        corrected = row["stt_corrected"]
        reference_chars = list(clean_text(reference).replace(" ", ""))
        reference_words = clean_text(reference).split()
        stt_rows.append({
            "id": row["id"],
            "group": row["group"],
            "reference": reference,
            "stt_raw": raw,
            "stt_corrected": corrected,
            "raw_cer": round(error_rate(reference_chars, list(clean_text(raw).replace(" ", ""))), 4),
            "corrected_cer": round(error_rate(reference_chars, list(clean_text(corrected).replace(" ", ""))), 4),
            "raw_wer": round(error_rate(reference_words, clean_text(raw).split()), 4),
            "corrected_wer": round(error_rate(reference_words, clean_text(corrected).split()), 4),
            "stt_time_sec": row["stt_sec"],
        })
    write_csv(result_dir / "new_jetson_stt_metrics.csv", stt_rows)

    translation_rows = [{
        "id": row["id"],
        "korean_original": row["stt_corrected"],
        "korean_processed": row["processed_ko"],
        "raw_chinese": row["raw_zh"],
        "raw_vietnamese": row["raw_vi"],
        "final_chinese": row["translation_zh"],
        "final_vietnamese": row["translation_vi"],
        "guard_checked": row["guard_checked"],
        "initial_zh_safe": row["initial_zh_safe"],
        "initial_vi_safe": row["initial_vi_safe"],
        "verified_translation_used": row["verified_translation_used"],
        "fallback_used": row["fallback_used"],
        "final_zh_safe": row["zh_safe"],
        "final_vi_safe": row["vi_safe"],
        "all_safe": row["all_safe"],
        "operational_translation_generated": row[
            "operational_translation_generated"
        ],
        "safety_validated_pass": row["safety_validated_pass"],
        "blocked": row["blocked"],
        "unchecked": row["unchecked"],
        "tts_generated": row["tts_generated"],
        "safety_validated_completion": row[
            "safety_validated_completion"
        ],
        "translation_time_sec": row["translation_model_sec"],
        "translation_wall_sec": row["translation_wall_sec"],
        "error": row["error"],
    } for row in rows]
    write_csv(result_dir / "new_jetson_translation_results.csv", translation_rows)

    successful = [row for row in rows if parse_bool(row["success"])]
    failures = [row for row in rows if not parse_bool(row["success"])]
    resource = {
        "completed": len(successful),
        "total_cases": len(rows),
        "benchmark_total_sec": benchmark_total,
        **resource_monitor.summary(),
        **parse_tegrastats(tegra_path),
        "fallback_count": sum(parse_bool(row["fallback_used"]) for row in rows),
        "verified_translation_count": sum(
            parse_bool(row["verified_translation_used"]) for row in rows
        ),
        "all_safe_true": sum(parse_bool(row["all_safe"]) for row in rows),
        "operational_translation_generated": sum(
            parse_bool(row["operational_translation_generated"]) for row in rows
        ),
        "safety_validated_pass": sum(
            parse_bool(row["safety_validated_pass"]) for row in rows
        ),
        "blocked": sum(parse_bool(row["blocked"]) for row in rows),
        "unchecked": sum(parse_bool(row["unchecked"]) for row in rows),
        "tts_generated": sum(parse_bool(row["tts_generated"]) for row in rows),
        "safety_validated_completion": sum(
            parse_bool(row["safety_validated_completion"]) for row in rows
        ),
        "failures": len(failures),
        "oom": False,
        "oom_note": "Legacy-compatible field; no kernel OOM detector was used",
    }
    write_csv(result_dir / "new_jetson_resources.csv", [resource])

    speed_keys = {
        "STT": "stt_sec",
        "Translation": "translation_wall_sec",
        "Parallel TTS": "tts_wall_sec",
        "ZH First Audio": "zh_e2e_first_audio_sec",
        "VI First Audio": "vi_e2e_first_audio_sec",
        "Both Languages Ready": "both_e2e_first_audio_sec",
        "E2E Complete": "e2e_complete_sec",
    }
    new_stats = {name: stats(values(successful, key)) for name, key in speed_keys.items()}

    accuracy = {
        "Raw CER": mean([float(row["raw_cer"]) for row in stt_rows]) * 100,
        "Corrected CER": mean([float(row["corrected_cer"]) for row in stt_rows]) * 100,
        "Raw WER": mean([float(row["raw_wer"]) for row in stt_rows]) * 100,
        "Corrected WER": mean([float(row["corrected_wer"]) for row in stt_rows]) * 100,
    }

    old_e2e = load_csv(OLD_E2E_CSV)
    old_stt = load_csv(OLD_STT_CSV)
    old_translation = load_csv(OLD_TRANSLATION_CSV)
    old_successful = [row for row in old_e2e if parse_bool(row["success"])]
    old_key_map = {
        "STT": "stt_sec",
        "Translation": "translation_wall_sec",
        "Parallel TTS": "tts_wall_sec",
        "ZH First Audio": "zh_e2e_first_audio_sec",
        "VI First Audio": "vi_e2e_first_audio_sec",
        "Both Languages Ready": "both_e2e_first_audio_sec",
        "E2E Complete": "e2e_complete_sec",
    }
    old_stats = {
        name: stats(values(old_successful, key)) for name, key in old_key_map.items()
    }
    old_accuracy = {
        "Raw CER": mean(float(row["raw_cer"]) for row in old_stt) * 100,
        "Corrected CER": mean(float(row["corrected_cer"]) for row in old_stt) * 100,
        "Raw WER": mean(float(row["raw_wer"]) for row in old_stt) * 100,
        "Corrected WER": mean(float(row["corrected_wer"]) for row in old_stt) * 100,
    }

    meanings = {
        "STT": "WAV 입력을 Whisper가 한국어 텍스트로 변환하는 시간",
        "Translation": "production 번역 경로의 wall time",
        "Parallel TTS": "ZH/VI Piper 시작부터 두 생성 프로세스 완료까지",
        "ZH First Audio": "WAV 입력부터 중국어 첫 TTS PCM 준비까지",
        "VI First Audio": "WAV 입력부터 베트남어 첫 TTS PCM 준비까지",
        "Both Languages Ready": "두 외국어 모두 첫 PCM 출력 가능 상태가 될 때까지",
        "E2E Complete": "WAV 입력부터 ZH/VI TTS 전체 생성 완료까지",
    }
    comparison_rows: list[dict[str, Any]] = []
    for name in speed_keys:
        for statistic in ("mean", "p50", "p95", "min", "max"):
            comparison_rows.append(metric_row(
                "Speed", f"{name} {statistic.upper()}",
                meanings[name], old_stats[name][statistic],
                new_stats[name][statistic], "sec", "latency",
            ))
    for name in ("Raw CER", "Corrected CER", "Raw WER", "Corrected WER"):
        comparison_rows.append(metric_row(
            "Accuracy", name,
            ("STT 원문과 정답의 글자 단위 오류율" if name == "Raw CER"
             else "보정 후 정답과의 글자 단위 오류율" if name == "Corrected CER"
             else "STT 원문과 정답의 단어 단위 오류율" if name == "Raw WER"
             else "보정 후 정답과의 단어 단위 오류율"),
            old_accuracy[name], accuracy[name], "%", "percentage_point",
        ))

    old_initial_both = sum(
        parse_bool(row["initial_zh_safe"]) and parse_bool(row["initial_vi_safe"])
        for row in old_translation
    )
    old_fallback = sum(parse_bool(row["fallback_used"]) for row in old_translation)
    old_final_both = sum(
        parse_bool(row["final_zh_safe"]) and parse_bool(row["final_vi_safe"])
        for row in old_translation
    )
    nllb_rows = [
        row for row in rows
        if not parse_bool(row["verified_translation_used"])
        and row["initial_zh_safe"] != ""
        and row["initial_vi_safe"] != ""
    ]
    new_initial_both = sum(
        parse_bool(row["initial_zh_safe"]) and parse_bool(row["initial_vi_safe"])
        for row in nllb_rows
    )
    new_fallback = sum(parse_bool(row["fallback_used"]) for row in rows)
    new_final_both = sum(
        parse_bool(row["zh_safe"]) and parse_bool(row["vi_safe"])
        and parse_bool(row["all_safe"])
        for row in rows
    )
    comparison_rows.extend([
        metric_row(
            "Accuracy", "Initial Safety Pass",
            "fallback 전 NLLB 원 번역의 ZH/VI 동시 Guard 통과; New는 Verified 우회 문장 제외",
            f"{old_initial_both}/50 ({old_initial_both / 50 * 100:.1f}%)",
            (
                f"{new_initial_both}/{len(nllb_rows)} "
                f"({new_initial_both / len(nllb_rows) * 100:.1f}%)"
                if nllb_rows else "0/0 (N/A)"
            ),
            "count/rate",
        ),
        metric_row(
            "Accuracy", "Fallback Count",
            "안전 의미 보강을 위해 fallback이 사용된 문장 수",
            old_fallback, new_fallback, "sentences",
        ),
        metric_row(
            "Accuracy", "Final Safety Pass",
            "Verified/fallback 및 최종 semantic gate 이후 ZH/VI 동시 통과",
            f"{old_final_both}/50 ({old_final_both / 50 * 100:.1f}%)",
            f"{new_final_both}/50 ({new_final_both / 50 * 100:.1f}%)",
            "count/rate",
        ),
    ])

    old_resource = load_csv(ROOT / "benchmark" / "e2e" / "e2e_resources.csv")[0]
    for metric, key, unit in (
        ("CPU Mean", "cpu_mean_percent", "%"),
        ("CPU Peak", "cpu_peak_percent", "%"),
        ("GPU Mean", "gpu_mean_percent", "%"),
        ("GPU Peak", "gpu_peak_percent", "%"),
        ("RAM Peak", "ram_peak_mb", "MB"),
        ("SWAP Peak", "swap_peak_mb", "MB"),
    ):
        comparison_rows.append(metric_row(
            "Resources", metric,
            "benchmark 처리 중 시스템 전체 자원 사용량",
            float(old_resource[key]), float(resource[key]), unit,
        ))
    comparison_rows.append(metric_row(
        "Resources", "OOM",
        "Legacy-compatible field; Old/New 모두 kernel OOM detector가 아닌 완료 상태 기록",
        old_resource["oom"], resource["oom"], "boolean",
    ))
    write_csv(result_dir / "old_vs_new_metrics.csv", comparison_rows)

    old_e2e_by_id = {row["id"]: row for row in old_e2e}
    translation_comparison = []
    for row in rows:
        old = old_e2e_by_id[row["id"]]
        translation_comparison.append({
            "id": row["id"],
            "reference_ko": row["reference_ko"],
            "old_stt": old.get("stt_corrected", ""),
            "new_stt": row["stt_corrected"],
            "old_zh": old.get("zh", ""),
            "new_zh": row["translation_zh"],
            "old_vi": old.get("vi", ""),
            "new_vi": row["translation_vi"],
            "old_fallback": old.get("fallback_used", ""),
            "new_fallback": row["fallback_used"],
            "old_all_safe": old.get("all_safe", ""),
            "new_all_safe": row["all_safe"],
            "old_error": old.get("error", ""),
            "new_error": row["error"],
        })
    write_csv(result_dir / "old_vs_new_translation.csv", translation_comparison)

    summary_lines = [
        "SAYFE OLD VS NEW JETSON - 50 SENTENCE COMPARISON",
        "=" * 72,
        f"Result directory: {result_dir}",
        f"Input: N01-N20 and J01-J30 ({len(rows)} WAVs)",
        f"Old E2E successful: {len(old_successful)}/50",
        f"New E2E successful: {len(successful)}/50",
        f"New failures/blocks: {len(failures)}/50",
        f"Operational translations generated: {resource['operational_translation_generated']}/50",
        f"Safety-validated pass: {resource['safety_validated_pass']}/50",
        f"Blocked: {resource['blocked']}/50",
        f"Unchecked: {resource['unchecked']}/50",
        f"TTS generated: {resource['tts_generated']}/50",
        f"Safety-validated completion: {resource['safety_validated_completion']}/50",
        "",
        "Metric definitions",
        "- Raw CER = STT 원문과 정답의 글자 단위 오류율",
        "- Corrected CER = 현장용어/오인식 보정 이후 글자 단위 오류율",
        "- Raw WER = STT 원문과 정답의 단어 단위 오류율",
        "- Corrected WER = 보정 이후 단어 단위 오류율",
        "- P50 = 전체 측정값의 절반이 이 시간 이내 처리됨",
        "- P95 = 전체 측정값의 95%가 이 시간 이내 처리됨",
        "- ZH First Audio = WAV 입력부터 중국어 첫 TTS PCM 준비까지",
        "- VI First Audio = WAV 입력부터 베트남어 첫 TTS PCM 준비까지",
        "- Both Languages Ready = 두 언어 모두 첫 PCM이 준비될 때까지",
        "- E2E Complete = WAV 입력부터 ZH/VI TTS 전체 생성 완료까지",
        "- Initial Safety Pass = fallback 전 NLLB 원 번역의 Guard 통과",
        "- Fallback Count = 안전 의미 보강용 fallback 사용 문장 수",
        "- Final Safety Pass = 최종 ZH/VI 결과의 Guard 통과",
        "- Operational Translation Generated = ZH/VI 번역 텍스트가 모두 생성됨",
        "- Safety-validated Pass = all_safe가 명시적으로 True이고 추가 block 사유가 없음",
        "- Unchecked = all_safe가 None 또는 누락되어 안전성 판정이 완료되지 않음",
        "- TTS Generated = ZH/VI TTS 파일이 모두 실제 생성됨",
        "- Safety-validated Completion = Safety-validated Pass 이후 ZH/VI TTS 생성 완료",
        "- CPU/GPU/RAM/SWAP = benchmark 중 시스템 전체 자원 사용량",
        "",
        "[Speed]",
        "Metric | Old | New | Difference | Improvement",
    ]
    for item in comparison_rows:
        if item["section"] == "Speed" and any(
            item["metric"].endswith(suffix) for suffix in ("MEAN", "P50", "P95")
        ):
            summary_lines.append(
                f"{item['metric']} | {float(item['old_jetson']):.4f}s | "
                f"{float(item['new_jetson']):.4f}s | "
                f"{float(item['difference_new_minus_old']):+.4f}s | "
                f"{float(item['improvement']):+.2f}% latency reduction"
            )
    summary_lines += ["", "[Accuracy]", "Metric | Old | New | Change"]
    for item in comparison_rows:
        if item["section"] == "Accuracy":
            if item["metric"] in accuracy:
                summary_lines.append(
                    f"{item['metric']} | {float(item['old_jetson']):.2f}% | "
                    f"{float(item['new_jetson']):.2f}% | "
                    f"{float(item['difference_new_minus_old']):+.2f} percentage points"
                )
            else:
                summary_lines.append(
                    f"{item['metric']} | {item['old_jetson']} | {item['new_jetson']} | "
                    f"{item['difference_new_minus_old']}"
                )
    summary_lines += ["", "[Resources]", "Metric | Old | New"]
    for item in comparison_rows:
        if item["section"] == "Resources":
            summary_lines.append(
                f"{item['metric']} | {item['old_jetson']} {item['unit']} | "
                f"{item['new_jetson']} {item['unit']}"
            )
    summary_lines += [
        "",
        "Comparison notes",
        "- Latency improvement is calculated only here as (old-new)/old*100.",
        "- CER/WER change is reported in percentage points, not relative accuracy improvement.",
        "- Translation semantic BLEU or other invented accuracy scores are not used.",
        "- Old STT accuracy, old Translation safety, and old E2E speed came from separate legacy runs.",
        "- New latency statistics include successful full E2E rows only; blocked rows remain in detailed CSVs.",
        "- Verified translations bypass NLLB, so they are excluded from New Initial NLLB Safety Pass denominator.",
        "- RF/ALSA/nRF5340/BTD700 transmission time is excluded.",
        "- Old OOM was hard-coded False; New retains the legacy-compatible field and records this limitation.",
    ]
    (result_dir / "new_jetson_summary.txt").write_text(
        "\n".join(summary_lines) + "\n", encoding="utf-8"
    )

    optimization_lines = [
        "SAYFE OPTIMIZATION SUMMARY",
        "=" * 72,
        "STT Recovery / terminology normalization",
        "Old benchmark: normalizer-only E2E; current: Recovery -> normalizer -> construction rules.",
        f"Measured Corrected CER: {old_accuracy['Corrected CER']:.2f}% -> {accuracy['Corrected CER']:.2f}%.",
        f"Measured Corrected WER: {old_accuracy['Corrected WER']:.2f}% -> {accuracy['Corrected WER']:.2f}%.",
        "",
        "Verified Translation / semantic fail-closed",
        "Old benchmark: safety-aware NLLB/fallback; current: guarded verified lookup before NLLB plus final semantic block.",
        f"Verified used: {resource['verified_translation_count']}/50; fallback used: {new_fallback}/50; final safe: {new_final_both}/50.",
        f"Measured Translation wall Mean: {old_stats['Translation']['mean']:.4f}s -> {new_stats['Translation']['mean']:.4f}s.",
        "",
        "Parallel Piper / raw PCM first-ready",
        "Parallel --output_raw and first-ready measurement existed in the legacy baseline and remain enabled.",
        f"Measured TTS wall Mean: {old_stats['Parallel TTS']['mean']:.4f}s -> {new_stats['Parallel TTS']['mean']:.4f}s.",
        f"Measured Both Ready Mean: {old_stats['Both Languages Ready']['mean']:.4f}s -> {new_stats['Both Languages Ready']['mean']:.4f}s.",
        "",
        "NLLB CUDA / int8_float16 / preload",
        "These were already present in the old benchmark and remain present; they are not claimed as new A->C changes.",
        "",
        "Hardware/runtime",
        "Current environment records NVMe root, JetPack/L4T/CUDA and MAXN_SUPER in environment.txt.",
        "The old environment has no matching storage/version/power snapshot, so no isolated hardware causal claim is made.",
        "",
        "Causality limitation",
        "A->C is a total observed change. No fair B run exists, so individual changes are linked to their affected stage but not claimed as isolated causes.",
    ]
    (result_dir / "optimization_summary.txt").write_text(
        "\n".join(optimization_lines) + "\n", encoding="utf-8"
    )

    print(f"RESULT_DIR={result_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
