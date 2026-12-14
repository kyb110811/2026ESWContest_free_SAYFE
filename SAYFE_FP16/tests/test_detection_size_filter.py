import unittest

from detector import filter_small_detections


class DetectionSizeFilterTests(unittest.TestCase):
    def test_only_small_excavator_boxes_are_removed(self):
        rows = [
            {'class_name': 'excavator', 'bbox': [0, 0, 80, 80]},
            {'class_name': 'excavator', 'bbox': [0, 0, 200, 200]},
            {'class_name': 'person', 'bbox': [0, 0, 20, 90]},
            {'class_name': 'person', 'bbox': [0, 0, 50, 100]},
        ]
        self.assertEqual(filter_small_detections(rows, (640, 480)), rows[1:])

    def test_area_outside_frame_does_not_count(self):
        row = {'class_name': 'excavator', 'bbox': [-100, 0, 100, 20]}
        self.assertEqual(filter_small_detections([row], (640, 480)), [])


if __name__ == '__main__':
    unittest.main()
