import hashlib
import json
import math
import time
from pathlib import Path

from tracking import bbox_iou


def filter_small_detections(detections, size, min_excavator_area_ratio=.025):
    """Filter small excavator boxes without applying an area limit to people."""
    width, height = size
    kept = []
    for row in detections:
        if row['class_name'] != 'excavator':
            kept.append(row)
            continue
        x1, y1, x2, y2 = row['bbox']
        visible_width = max(0., min(x2, width) - max(x1, 0.))
        visible_height = max(0., min(y2, height) - max(y1, 0.))
        if visible_width * visible_height >= min_excavator_area_ratio * width * height:
            kept.append(row)
    return kept


def suppress_duplicate_persons(detections):
    """Suppress overlapping duplicate bodies and nested boxes at the same feet."""
    def duplicate(a, b):
        if bbox_iou(a,b) >= .7:
            return True
        overlap = max(0.,min(a[2],b[2])-max(a[0],b[0]))*max(0.,min(a[3],b[3])-max(a[1],b[1]))
        width,height = min(a[2]-a[0],b[2]-b[0]),min(a[3]-a[1],b[3]-b[1])
        area = min((a[2]-a[0])*(a[3]-a[1]),(b[2]-b[0])*(b[3]-b[1]))
        feet = math.hypot((a[0]+a[2]-b[0]-b[2])/2,a[3]-b[3])
        # Do not suppress a small person merely enclosed by a much larger box.
        return (area > 0 and overlap/area >= .95 and feet <= height*.1
                and width >= .6*max(a[2]-a[0],b[2]-b[0])
                and height >= .6*max(a[3]-a[1],b[3]-b[1]))

    kept = []
    for index in sorted(range(len(detections)), key=lambda i: -detections[i]['confidence']):
        row = detections[index]
        if row['class_name'] == 'person' and any(
                detections[j]['class_name'] == 'person'
                and duplicate(row['bbox'], detections[j]['bbox']) for j in kept):
            continue
        kept.append(index)
    return [detections[i] for i in sorted(kept)]


def suppress_cabin_persons(detections):
    """Drop weak, tiny person boxes enclosed within an excavator's cab area."""
    excavators = [row['bbox'] for row in detections if row['class_name'] == 'excavator']
    kept = []
    for row in detections:
        if row['class_name'] != 'person' or row['confidence'] > .5:
            kept.append(row)
            continue
        x1, y1, x2, y2 = row['bbox']
        inside_cab = False
        for ex1, ey1, ex2, ey2 in excavators:
            width, height = ex2 - ex1, ey2 - ey1
            if (width > 0 and height > 0
                    and ex1 + .15 * width <= x1 < x2 <= ex2 - .15 * width
                    and ey1 + .35 * height <= y1 < y2 <= ey1 + .82 * height
                    and x2 - x1 <= .12 * width
                    and y2 - y1 <= .20 * height
                    and ey2 - y2 >= .18 * height):
                inside_cab = True
                break
        if not inside_cab:
            kept.append(row)
    return kept


def is_oversized_person(row, size, max_height_ratio=.33, max_area_ratio=.025):
    """Flag near-camera hands and people while retaining their detection boxes."""
    width, height = size
    return (row['class_name'] == 'person' and
            ((row['bbox'][3] - row['bbox'][1]) / height >= max_height_ratio or
             (row['bbox'][2] - row['bbox'][0]) * (row['bbox'][3] - row['bbox'][1]) /
             (width * height) >= max_area_ratio))


def filter_oversized_persons(detections, size, max_height_ratio=.33, max_area_ratio=.025):
    return [row for row in detections if not is_oversized_person(
        row, size, max_height_ratio, max_area_ratio)]


def validate_model_config(config):
    iterations = config['warmup_iterations']
    if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 1:
        raise ValueError('Invalid model setting: warmup_iterations')
    imgsz = config['imgsz']
    shape = [imgsz, imgsz] if isinstance(imgsz, int) else imgsz
    if not isinstance(shape, list) or len(shape) != 2 or any(
        isinstance(value, bool) or not isinstance(value, int) or value < 1 or value % 32 for value in shape
    ):
        raise ValueError('imgsz must be a multiple of 32 or [height, width] with multiples of 32')
    confidence = config['confidence']
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError('confidence must be between 0 and 1')
    if isinstance(config['device'], bool) or config['device'] != 0:
        raise ValueError('GPU 0 is required')
    classes = config['classes']
    if not isinstance(classes, dict) or not classes:
        raise ValueError('Explicit model class names are required')
    if any(not str(k).isdigit() or not isinstance(v, str) or not v for k, v in classes.items()):
        raise ValueError('Invalid model class mapping')
    if len({int(k) for k in classes}) != len(classes):
        raise ValueError('Duplicate class IDs')
    roles = config.get('class_roles', classes)
    if (not isinstance(roles, dict) or set(roles) != set(classes)
            or sorted(roles.values()) not in (['person'], ['excavator', 'person'])):
        raise ValueError('One Person and optionally one machinery class are required')
    suffix = Path(config['path']).suffix
    if suffix not in {'.pt', '.engine'}:
        raise ValueError('Model must be a local .pt or .engine file')
    if not isinstance(config.get('rect', False), bool) or (suffix == '.engine' and config.get('rect', False)):
        raise ValueError('Static TensorRT engines require rect=false')
    precision = config.get('precision', 'FP32')
    if precision not in {'FP32', 'FP16'}:
        raise ValueError('Unsupported model precision')
    if suffix == '.pt' and precision != 'FP32':
        raise ValueError('PyTorch inference requires FP32')
    iou = config.get('iou', .7)
    if isinstance(iou, bool) or not isinstance(iou, (int, float)) or not math.isfinite(iou) or not 0 <= iou <= 1:
        raise ValueError('iou must be between 0 and 1')
    max_det = config.get('max_det', 300)
    if isinstance(max_det, bool) or not isinstance(max_det, int) or max_det < 1:
        raise ValueError('max_det must be a positive integer')
    if not isinstance(config.get('agnostic_nms', False), bool):
        raise ValueError('agnostic_nms must be boolean')


class JetsonYOLODetector:
    def __init__(self, config):
        validate_model_config(config)
        import torch
        from ultralytics import YOLO
        from multilabel_predictor import MultiLabelDetectionPredictor
        self.config = config
        self.input_size = [config['imgsz']] * 2 if isinstance(config['imgsz'], int) else list(config['imgsz'])
        path = Path(config['path'])
        if not path.is_file():
            raise FileNotFoundError(f'기존 모델 없음: {path}')
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if config.get('sha256') and digest != config['sha256']:
            raise ValueError('설정과 모델 SHA-256이 다릅니다. 모델을 자동 교체하지 않습니다')
        if not torch.cuda.is_available():
            raise RuntimeError('CUDA 사용 불가. 기존 환경을 변경하지 말고 호스트 장치 접근을 확인하세요')
        self.metadata = {'path': str(path.resolve()), 'sha256': digest, 'size_bytes': path.stat().st_size}
        if path.suffix == '.engine':
            import tensorrt
            with path.open('rb') as stream:
                length = int.from_bytes(stream.read(4), 'little')
                if not 0 < length < 100000:
                    raise ValueError('Ultralytics 엔진 메타데이터를 확인할 수 없습니다')
                engine_info = json.loads(stream.read(length))
            if engine_info.get('batch') != 1 or engine_info.get('imgsz') != self.input_size:
                raise ValueError('엔진 batch/imgsz와 설정이 다릅니다')
            quantize = engine_info.get('args', {}).get('quantize')
            if config.get('precision') == 'FP16' and quantize != 16:
                raise ValueError('FP16 export 메타데이터가 설정과 다릅니다')
            self.metadata.update(backend='TensorRT', tensorrt_version=tensorrt.__version__,
                                 engine_metadata=engine_info, engine_export_quantize_bits=quantize)
            names = {int(k): v for k, v in engine_info['names'].items()}
        elif path.suffix == '.pt':
            names = None
            self.metadata.update(backend='PyTorch', precision='FP32')
        else:
            raise ValueError('지원 모델은 기존 .engine 또는 .pt입니다')
        self.model = YOLO(str(path), task='detect')
        self.predictor_class = MultiLabelDetectionPredictor
        names = {int(k): v for k, v in (names if names is not None else self.model.names).items()}
        self.classes = {int(k): v for k, v in config['classes'].items()}
        self.roles = {int(k): v for k, v in config.get('class_roles', config['classes']).items()}
        for number, name in self.classes.items():
            if names.get(number) != name:
                raise ValueError(f'클래스 불일치: {number}: 기대 {name}, 모델 {names.get(number)}')
        self.predict_options = {'imgsz': config['imgsz'], 'conf': config['confidence'],
            'device': config['device'], 'classes': list(self.classes), 'rect': config.get('rect', False),
            'iou': config.get('iou', .7), 'max_det': config.get('max_det', 300),
            'agnostic_nms': config.get('agnostic_nms', False),
            'verbose': False, 'save': False, 'save_txt': False, 'save_crop': False, 'show': False}
        if path.suffix == '.pt':
            self.predict_options['quantize'] = 32
        self.metadata.update(class_names=names, selected_classes=self.classes, class_roles=self.roles,
                             gpu=torch.cuda.get_device_name(config['device']),
                             prediction_settings=dict(self.predict_options), rect=self.predict_options['rect'],
                             requested_imgsz=config['imgsz'], observed_tensor_shapes=[])
        self._hook_backend = None
        self._input_hook = None
        self.model.add_callback('on_predict_start', self._observe_backend)
        self._thread_ident = None

    def _observe_backend(self, predictor):
        if predictor.model is self._hook_backend:
            return
        if self._input_hook is not None:
            self._input_hook.remove()
        self._hook_backend = predictor.model
        self._input_hook = predictor.model.register_forward_pre_hook(self._record_input)

    def _record_input(self, backend, inputs):
        shape = list(inputs[0].shape)
        if self.metadata['backend'] == 'TensorRT' and shape != [1, 3, *self.input_size]:
            raise ValueError('실제 TensorRT 입력 형상이 설정과 다릅니다')
        self.metadata.update(actual_tensor_shape=shape, input_dtype=str(inputs[0].dtype))
        if shape not in self.metadata['observed_tensor_shapes']:
            self.metadata['observed_tensor_shapes'].append(shape)

    def warmup(self):
        import numpy as np
        started = time.monotonic_ns()
        frame = np.zeros((*self.input_size, 3), dtype=np.uint8)
        for _ in range(self.config['warmup_iterations']):
            self.detect(frame)
        self._thread_ident = None
        backend = self.model.predictor.model
        # backend.fp16은 입력 자료형이다. 엔진 내부 계층 정밀도를 증명하지 않는다.
        self.metadata.update(runtime_backend=type(getattr(backend, 'backend', backend)).__name__,
                             input_fp16=bool(backend.fp16), predictor_imgsz=list(self.model.predictor.imgsz),
                             warmup_input_shape=self.metadata.get('actual_tensor_shape'),
                             warmup_ms=(time.monotonic_ns() - started) / 1e6,
                             warmup_iterations=self.config['warmup_iterations'])
        if self.metadata['backend'] == 'TensorRT':
            outputs = set(backend.output_names)
            self.metadata.update(
                engine_export_quantize_bits=self.metadata['engine_metadata'].get('args', {}).get('quantize'),
                engine_layer_precision_verified=False,
                io_tensors=[{'name': name, 'dtype': np.dtype(binding.dtype).name,
                             'shape': list(binding.shape), 'mode': 'output' if name in outputs else 'input'}
                            for name, binding in backend.bindings.items()],
            )

    def detect(self, frame):
        import threading
        ident = threading.get_ident()
        if self._thread_ident is not None and self._thread_ident != ident:
            raise RuntimeError('모델은 단일 추론 작업자에서만 호출해야 합니다')
        self._thread_ident = ident
        start = time.monotonic_ns()
        prediction = self.model.predict(frame, predictor=self.predictor_class, **self.predict_options)[0]
        predicted = time.monotonic_ns()
        rows = [] if prediction.boxes is None else prediction.boxes.data.detach().cpu().numpy()
        detections = []
        for row in rows:
            x1, y1, x2, y2, score, cls = row[:6]
            cls = int(cls)
            if cls in self.classes and x2 > x1 and y2 > y1:
                detections.append({'class_id': cls, 'class_name': self.roles[cls],
                                   'model_class_name': self.classes[cls],
                                   'bbox': [float(x1), float(y1), float(x2), float(y2)],
                                   'confidence': float(score)})
        raw_count = len(detections)
        detections = filter_small_detections(detections, (frame.shape[1], frame.shape[0]))
        size_filtered_count = len(detections)
        detections = suppress_duplicate_persons(suppress_cabin_persons(detections))
        end = time.monotonic_ns()
        speed = prediction.speed or {}
        return {
            'detections': detections, 'inference_start_ns': start, 'inference_end_ns': end,
            'detection_filter_counts': {'model_candidates': raw_count,
                                        'small_excavator_removed': raw_count-size_filtered_count,
                                        'other_removed': size_filtered_count-len(detections)},
            'predict_call_ms': (predicted-start)/1e6, 'detector_ms': (end-start)/1e6,
            'extract_ms': (end-predicted)/1e6,
            'preprocess_ms': speed.get('preprocess'), 'inference_ms': speed.get('inference'),
            'postprocess_ms': speed.get('postprocess'),
            'input_shape_json': json.dumps(self.metadata.get('actual_tensor_shape')),
            'input_dtype': self.metadata.get('input_dtype'),
        }
