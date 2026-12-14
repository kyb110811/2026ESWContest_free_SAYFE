"""Build a speed-test INT8 TensorRT engine from the shared YOLO26m ONNX.

The eight available camera frames are only enough to establish numeric ranges,
not to validate detection accuracy or safety use.
"""
from pathlib import Path

import cv2
import numpy as np
import tensorrt as trt
import torch


ROOT = Path(__file__).resolve().parent
ONNX = ROOT.parent / "SAYFE_yeongjun_FP32/models/yolo26m.onnx"
ENGINE = ROOT / "yolo26m_480x640_int8.plan"
CACHE = ROOT / "calibration.cache"
IMAGES = sorted((ROOT / "calibration_images").glob("*"))


class CameraCalibrator(trt.IInt8EntropyCalibrator2):
    def __init__(self):
        super().__init__()
        self.images = iter(IMAGES)
        self.device_buffer = torch.empty((1, 3, 480, 640), dtype=torch.float32, device="cuda")
        self.count = 0

    def get_batch_size(self):
        return 1

    def get_batch(self, names):
        path = next(self.images, None)
        if path is None:
            return None
        bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if bgr is None:
            raise RuntimeError(f"Cannot read calibration image: {path}")
        rgb = cv2.cvtColor(cv2.resize(bgr, (640, 480)), cv2.COLOR_BGR2RGB)
        chw = np.ascontiguousarray(rgb.transpose(2, 0, 1), dtype=np.float32) / 255.0
        self.device_buffer.copy_(torch.from_numpy(chw).unsqueeze(0))
        self.count += 1
        print(f"calibrating {self.count}/{len(IMAGES)}: {path.name}", flush=True)
        return [int(self.device_buffer.data_ptr())]

    def read_calibration_cache(self):
        return CACHE.read_bytes() if CACHE.exists() else None

    def write_calibration_cache(self, data):
        CACHE.write_bytes(data)
        print(f"wrote calibration cache: {len(data)} bytes", flush=True)


def main():
    if len(IMAGES) != 8:
        raise RuntimeError(f"Expected 8 camera frames, found {len(IMAGES)}")
    logger = trt.Logger(trt.Logger.INFO)
    builder = trt.Builder(logger)
    network = builder.create_network(1 << int(trt.NetworkDefinitionCreationFlag.EXPLICIT_BATCH))
    parser = trt.OnnxParser(network, logger)
    if not parser.parse(ONNX.read_bytes()):
        raise RuntimeError("ONNX parse failed: " + "; ".join(str(parser.get_error(i))
                        for i in range(parser.num_errors)))
    print("input", network.get_input(0).name, network.get_input(0).shape, flush=True)
    config = builder.create_builder_config()
    config.set_flag(trt.BuilderFlag.INT8)
    config.set_flag(trt.BuilderFlag.FP16)  # FP16 fallback for layers without INT8 kernels.
    config.clear_flag(trt.BuilderFlag.TF32)
    config.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, 1 << 30)
    config.builder_optimization_level = 3
    config.profiling_verbosity = trt.ProfilingVerbosity.DETAILED
    calibrator = CameraCalibrator()
    config.int8_calibrator = calibrator
    serialized = builder.build_serialized_network(network, config)
    if serialized is None:
        raise RuntimeError("TensorRT build failed")
    ENGINE.write_bytes(bytes(serialized))
    print(f"wrote engine: {ENGINE} ({ENGINE.stat().st_size} bytes)", flush=True)


if __name__ == "__main__":
    main()
