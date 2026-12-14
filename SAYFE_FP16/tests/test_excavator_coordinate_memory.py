"""Missing excavator views retain one mapped axis only while another view sees it."""
import unittest

from risk import RiskEngine


HORIZONTAL_DC = [[0, 100], [100, 100], [100, 0], [0, 0]]
VERTICAL_DC = [[0, 0], [0, 100], [100, 100], [100, 0]]


def view(cid, seq, excavator_xy=None, person=None, held=False, revision=1, corners=None):
    if corners is None:
        corners = VERTICAL_DC if cid == 'CAM1' else HORIZONTAL_DC
    danger_boxes = [{'bbox': [1, 1, 2, 2]}] if excavator_xy is not None else []
    assessment = {'state': 'DANGER' if person else 'UNKNOWN',
                  'persons': [person] if person else [], 'danger_boxes': danger_boxes}
    result = {'valid': True, 'state': assessment['state'], 'assessment': assessment,
              'frame_seq': seq, 'capture_ns': seq * 1_000_000_000,
              'ground': {'valid': True, 'calibration': {'calibration_id': cid, 'revision': revision,
                                                     'image_points': corners},
                         'excavators': ([{'xy': excavator_xy, 'within_calibration': True}]
                                        if excavator_xy is not None else [])}}
    if held:
        result['raw_assessment'] = {'state': 'UNKNOWN', 'persons': [], 'danger_boxes': []}
    return result


PERSON = {'track_id': 'track1', 'person_id': 'person1', 'state': 'DANGER', 'xy': [.4, .3]}


class ExcavatorCoordinateMemoryTests(unittest.TestCase):
    def test_current_calibration_assigns_horizontal_cam1_x_and_vertical_cam2_y(self):
        engine = RiskEngine(['CAM1', 'CAM2'])
        engine.update({'CAM1': view('CAM1', 1, [.75, .2], corners=HORIZONTAL_DC),
                       'CAM2': view('CAM2', 1, [.2, .55], corners=VERTICAL_DC)}, 1_000_000_000)
        self.assertEqual(engine.last_excavator_axis, {'CAM1': 'x', 'CAM2': 'y'})
        missing = {'CAM1': view('CAM1', 2, person=PERSON, held=True, corners=HORIZONTAL_DC),
                   'CAM2': view('CAM2', 2, [.2, .55], corners=VERTICAL_DC)}
        result, _ = engine.update(missing, 2_000_000_000)
        self.assertEqual(result['site_state'], 'SAFE')
        self.assertTrue(result['persons'][0]['ground_clearance_override'])

        recaptured = {'CAM1': view('CAM1', 3, [.4, .2], person=PERSON, corners=HORIZONTAL_DC),
                      'CAM2': view('CAM2', 3, [.2, .3], corners=VERTICAL_DC)}
        result, _ = engine.update(recaptured, 3_000_000_000)
        self.assertEqual(result['site_state'], 'DANGER')

    def test_recalibration_swaps_axes_and_same_direction_disables_distance_override(self):
        engine = RiskEngine(['CAM1', 'CAM2'])
        engine.update({'CAM1': view('CAM1', 1, [.75, .2], corners=HORIZONTAL_DC),
                       'CAM2': view('CAM2', 1, [.2, .55], corners=VERTICAL_DC)}, 1_000_000_000)
        swapped = {'CAM1': view('CAM1', 2, [.2, .55], person=PERSON,
                                revision=2, corners=VERTICAL_DC),
                   'CAM2': view('CAM2', 2, [.75, .2], revision=2, corners=HORIZONTAL_DC)}
        result, _ = engine.update(swapped, 2_000_000_000)
        self.assertEqual(engine.last_excavator_axis, {'CAM1': 'y', 'CAM2': 'x'})
        self.assertEqual(result['site_state'], 'SAFE')
        self.assertTrue(result['persons'][0]['ground_clearance_override'])

        ambiguous = {'CAM1': view('CAM1', 3, [.75, .2], person=PERSON,
                                  revision=3, corners=HORIZONTAL_DC),
                     'CAM2': view('CAM2', 3, [.75, .2], revision=3, corners=HORIZONTAL_DC)}
        result, _ = engine.update(ambiguous, 3_000_000_000)
        self.assertIsNone(result['persons'][0]['ground_distance_m'])
        self.assertEqual(result['site_state'], 'DANGER')

    def test_missing_axis_is_reused_until_recaptured(self):
        engine = RiskEngine(['CAM1', 'CAM2'])
        engine.update({'CAM1': view('CAM1', 1, [.2, .55]),
                       'CAM2': view('CAM2', 1, [.75, .2])}, 1_000_000_000)
        missing = {'CAM1': view('CAM1', 2, person=PERSON, held=True),
                   'CAM2': view('CAM2', 2, [.75, .2])}
        result, _ = engine.update(missing, 2_000_000_000)
        self.assertEqual(result['site_state'], 'SAFE')
        self.assertTrue(result['persons'][0]['ground_clearance_override'])
        self.assertEqual(engine.last_excavator_xy['CAM1'], [.2, .55])

        recaptured = {'CAM1': view('CAM1', 3, [.2, .3], person=PERSON),
                      'CAM2': view('CAM2', 3, [.4, .2])}
        result, _ = engine.update(recaptured, 3_000_000_000)
        self.assertEqual(result['site_state'], 'DANGER')
        self.assertEqual(engine.last_excavator_xy['CAM1'], [.2, .3])

    def test_no_current_excavator_means_unknown_even_with_cached_coordinates(self):
        engine = RiskEngine(['CAM1', 'CAM2'])
        engine.update({'CAM1': view('CAM1', 1, [.2, .55]),
                       'CAM2': view('CAM2', 1, [.75, .2])}, 1_000_000_000)
        missing = {'CAM1': view('CAM1', 2, person=PERSON, held=True),
                   'CAM2': view('CAM2', 2)}
        result, _ = engine.update(missing, 2_000_000_000)
        self.assertEqual(result['site_state'], 'UNKNOWN')
        self.assertEqual(result['risk'], 'UNKNOWN')
        self.assertEqual(result['persons'][0]['state'], 'UNKNOWN')
        self.assertEqual(result['judged_person_count'], 0)
        self.assertTrue(result['observation_fault'])

    def test_missing_x_axis_is_reused_from_cam2(self):
        engine = RiskEngine(['CAM1', 'CAM2'])
        engine.update({'CAM1': view('CAM1', 1, [.2, .3]),
                       'CAM2': view('CAM2', 1, [.75, .2])}, 1_000_000_000)
        missing = {'CAM1': view('CAM1', 2, [.2, .3]),
                   'CAM2': view('CAM2', 2, person=PERSON, held=True)}
        result, _ = engine.update(missing, 2_000_000_000)
        self.assertEqual(result['site_state'], 'SAFE')
        self.assertTrue(result['persons'][0]['ground_clearance_override'])
        self.assertEqual(engine.last_excavator_xy['CAM2'], [.75, .2])

        recaptured = {'CAM1': view('CAM1', 3, [.2, .3]),
                      'CAM2': view('CAM2', 3, [.4, .2], person=PERSON)}
        result, _ = engine.update(recaptured, 3_000_000_000)
        self.assertEqual(result['site_state'], 'DANGER')
        self.assertEqual(engine.last_excavator_xy['CAM2'], [.4, .2])

    def test_calibration_change_discards_missing_axis(self):
        engine = RiskEngine(['CAM1', 'CAM2'])
        engine.update({'CAM1': view('CAM1', 1, [.2, .55]),
                       'CAM2': view('CAM2', 1, [.75, .2])}, 1_000_000_000)
        changed = {'CAM1': view('CAM1', 2, person=PERSON, held=True, revision=2),
                   'CAM2': view('CAM2', 2, [.75, .2])}
        result, _ = engine.update(changed, 2_000_000_000)
        self.assertNotIn('CAM1', engine.last_excavator_xy)
        self.assertIsNone(result['persons'][0]['ground_distance_m'])
        self.assertEqual(result['site_state'], 'DANGER')


if __name__ == '__main__':
    unittest.main()
