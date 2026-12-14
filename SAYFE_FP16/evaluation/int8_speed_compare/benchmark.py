"""Compare three TensorRT engines with identical frames and inference options."""
import gc
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("YOLO_CONFIG_DIR", str(ROOT / "ultralytics_config"))
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "matplotlib_config"))
os.environ.setdefault("CUDA_CACHE_DISABLE", "1")
(ROOT / "ultralytics_config" / "Ultralytics").mkdir(parents=True, exist_ok=True)
(ROOT / "matplotlib_config").mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT.parent / "SAYFE_yeongjun_FP16"))

import cv2
import torch
from ultralytics import YOLO
from multilabel_predictor import MultiLabelDetectionPredictor

ENGINES = {
    "FP32": ROOT.parent / "SAYFE_yeongjun_FP32/models/yolo26m_480x640_fp32_strict.engine",
    "FP16": ROOT.parent / "SAYFE_yeongjun_FP16/models/yolo26m_480x640_fp16.engine",
    "INT8": ROOT / "yolo26m_480x640_int8.engine",
}
OPTIONS = dict(imgsz=(480, 640), conf=.25, device=0, classes=[5, 8], rect=False,
               iou=.7, max_det=300, agnostic_nms=False, verbose=False,
               save=False, save_txt=False, save_crop=False, show=False)
WARMUP = 8
FRAMES_PER_CAMERA = 80


def wrap_engine():
    """Add Ultralytics metadata so its standard predictor can load the raw TRT plan."""
    raw = ROOT / "yolo26m_480x640_int8.plan"
    target = ENGINES["INT8"]
    if not raw.exists():
        target.rename(raw)
    source = ENGINES["FP16"]
    with source.open("rb") as stream:
        length = int.from_bytes(stream.read(4), "little")
        metadata = json.loads(stream.read(length))
    metadata["args"]["quantize"] = 8
    metadata["engine_build"] = {"tool": "TensorRT 10.3 Python builder",
                                "calibration": "8 saved camera frames; speed test only",
                                "int8_enabled": True, "fp16_fallback_enabled": True}
    encoded = json.dumps(metadata, separators=(",", ":")).encode()
    with target.open("wb") as output, raw.open("rb") as stream:
        output.write(len(encoded).to_bytes(4, "little"))
        output.write(encoded)
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            output.write(chunk)
    return target


def input_frames():
    images = sorted((ROOT / "calibration_images").glob("*"))
    by_camera = {camera: [] for camera in ("CAM1", "CAM2")}
    for path in images:
        for camera in by_camera:
            if camera in path.name:
                frame = cv2.imread(str(path), cv2.IMREAD_COLOR)
                if frame is None or frame.shape[:2] != (480, 640):
                    raise ValueError(f"Bad test frame: {path}")
                by_camera[camera].append(frame)
    if any(len(rows) != 4 for rows in by_camera.values()):
        raise ValueError("Expected 4 recorded frames per camera")
    return by_camera


def evaluate(name, path, frames):
    model = YOLO(str(path), task="detect")
    sequence = [(camera, frames[camera][i % len(frames[camera])])
                for i in range(FRAMES_PER_CAMERA) for camera in ("CAM1", "CAM2")]
    for _, frame in sequence[:WARMUP]:
        model.predict(frame, predictor=MultiLabelDetectionPredictor, **OPTIONS)
    torch.cuda.synchronize()
    inference_ms, detector_ms, preprocess_ms, postprocess_ms = [], [], [], []
    started = time.perf_counter()
    for _, frame in sequence:
        begin = time.perf_counter()
        result = model.predict(frame, predictor=MultiLabelDetectionPredictor, **OPTIONS)[0]
        torch.cuda.synchronize()
        detector_ms.append((time.perf_counter() - begin) * 1000)
        for key, bucket in (("inference", inference_ms), ("preprocess", preprocess_ms),
                            ("postprocess", postprocess_ms)):
            bucket.append(float(result.speed[key]))
    elapsed = time.perf_counter() - started
    row = {"engine_path": str(path), "size_bytes": path.stat().st_size,
           "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
           "input_shape": [1, 3, 480, 640], "warmup_frames": WARMUP,
           "measured_frames": len(sequence), "elapsed_s": elapsed,
           "inference_ms_mean": statistics.mean(inference_ms),
           "detector_ms_mean": statistics.mean(detector_ms),
           "preprocess_ms_mean": statistics.mean(preprocess_ms),
           "postprocess_ms_mean": statistics.mean(postprocess_ms),
           "total_fps": len(sequence) / elapsed,
           "camera_fps": {camera: FRAMES_PER_CAMERA / elapsed for camera in frames}}
    del model
    gc.collect()
    torch.cuda.empty_cache()
    return row


def main():
    wrap_engine()
    frames = input_frames()
    trial_order = (("FP32", "FP16", "INT8"),
                   ("FP16", "INT8", "FP32"),
                   ("INT8", "FP32", "FP16"))
    trials = {name: [] for name in ENGINES}
    for index, order in enumerate(trial_order, start=1):
        print(f"trial {index}: {' '.join(order)}", flush=True)
        for name in order:
            row = evaluate(name, ENGINES[name], frames)
            trials[name].append(row)
            print(name, row['inference_ms_mean'], row['total_fps'], flush=True)
    result = {}
    for name, rows in trials.items():
        elapsed = sum(row['elapsed_s'] for row in rows)
        result[name] = {**rows[0],
                        'measured_frames': sum(row['measured_frames'] for row in rows),
                        'elapsed_s': elapsed,
                        'inference_ms_mean': statistics.mean(row['inference_ms_mean'] for row in rows),
                        'detector_ms_mean': statistics.mean(row['detector_ms_mean'] for row in rows),
                        'preprocess_ms_mean': statistics.mean(row['preprocess_ms_mean'] for row in rows),
                        'postprocess_ms_mean': statistics.mean(row['postprocess_ms_mean'] for row in rows),
                        'total_fps': sum(row['measured_frames'] for row in rows) / elapsed,
                        'camera_fps': {camera: FRAMES_PER_CAMERA * len(rows) / elapsed for camera in frames},
                        'trials': rows}
    (ROOT / "comparison.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
