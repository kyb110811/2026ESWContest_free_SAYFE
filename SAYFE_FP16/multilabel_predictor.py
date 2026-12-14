"""Preserve person and machinery scores from the same YOLO candidate."""

from ultralytics.models.yolo.detect.predict import DetectionPredictor
from ultralytics.utils import nms, ops


class MultiLabelDetectionPredictor(DetectionPredictor):
    def postprocess(self, preds, img, orig_imgs, **kwargs):
        # The FP16 engine outputs [batch, 4 + classes, anchors]. Default YOLO
        # postprocessing selects only the strongest class at each anchor.
        # Keep both target classes before class-aware NMS when they overlap.
        if preds.shape[-1] == 6 or getattr(self.model, 'end2end', False):
            raise ValueError('Multi-label postprocessing requires raw per-class model scores')
        boxes = nms.non_max_suppression(
            preds, self.args.conf, kwargs.pop('iou', self.args.iou),
            self.args.classes, self.args.agnostic_nms,
            multi_label=True, max_det=self.args.max_det,
            nc=0 if self.args.task == 'detect' else len(self.model.names),
            rotated=self.args.task == 'obb',
        )
        if not isinstance(orig_imgs, list):
            orig_imgs = ops.convert_torch2numpy_batch(orig_imgs)[..., ::-1]
        return self.construct_results(boxes, img, orig_imgs, **kwargs)
