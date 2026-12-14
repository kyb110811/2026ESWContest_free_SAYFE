import unittest
from types import SimpleNamespace

import numpy as np
import torch

from multilabel_predictor import MultiLabelDetectionPredictor


class MultiLabelPredictorTests(unittest.TestCase):
    def test_person_and_machinery_survive_same_candidate(self):
        predictions = torch.zeros((1, 15, 1), dtype=torch.float32)
        predictions[0, :4, 0] = torch.tensor([100, 100, 80, 80])
        predictions[0, 4 + 5, 0] = .74
        predictions[0, 4 + 8, 0] = .68
        predictor = SimpleNamespace(
            args=SimpleNamespace(conf=.25, iou=.7, classes=[5, 8],
                                 agnostic_nms=False, max_det=300, task='detect'),
            model=SimpleNamespace(end2end=False, names={5: 'Person', 8: 'machinery'}),
            construct_results=lambda boxes, *_args, **_kwargs: boxes,
        )
        result = MultiLabelDetectionPredictor.postprocess(
            predictor, predictions, None, [np.zeros((480, 640, 3), dtype=np.uint8)])
        self.assertEqual({int(row[5]) for row in result[0]}, {5, 8})


if __name__ == '__main__':
    unittest.main()
