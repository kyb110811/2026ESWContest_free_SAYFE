"""Opposite camera arrival order must not fuse different workers."""
import unittest

from risk import RiskEngine
from state import RuntimeState


def person(track, x, y, state):
    return {'track_id': track, 'person_id': track, 'xy': [x, y],
            'eligible': True, 'state': state, 'observation_id': track}


def views(left, right):
    return {cid: {'valid': True, 'state': 'DANGER' if any(p['state'] == 'DANGER' for p in rows) else 'SAFE',
                  'reasons': [], 'frame_seq': 1, 'capture_ns': 1_000_000_000,
                  'assessment': {'persons': rows, 'state': 'SAFE', 'reasons': [],
                                 'danger_boxes': [{'bbox': [0, 0, 1, 1]}]}}
            for cid, rows in (('CAM1', left), ('CAM2', right))}


class CrossCameraMappingTests(unittest.TestCase):
    def test_opposite_detection_order_uses_ground_correspondence(self):
        engine = RiskEngine(['CAM1', 'CAM2'])
        scene = views([person('person11', .249, .100, 'SAFE'),
                       person('person12', .689, .012, 'DANGER')],
                      [person('person21', .539, .047, 'SAFE'),
                       person('person22', .113, .105, 'SAFE')])
        result = engine.project(scene, 1_000_000_000, include_history=False)
        self.assertEqual([(p['observations']['CAM1']['track_id'],
                           p['observations']['CAM2']['track_id']) for p in result['persons']],
                         [('person11', 'person22'), ('person12', 'person21')])
        labels = engine.tracker.shared_label_maps(scene)
        self.assertEqual(labels['CAM1'], {'person11': 'person1', 'person12': 'person2'})
        self.assertEqual(labels['CAM2'], {'person21': 'person2', 'person22': 'person1'})
        state = RuntimeState.__new__(RuntimeState)
        state.risk_engine = engine
        self.assertEqual(state._camera_labels('CAM2', 1_000_000_000, scene), labels['CAM2'])

    def test_missing_left_detection_does_not_renumber_right_as_person1(self):
        engine = RiskEngine(['CAM1', 'CAM2'])
        both = views([person('person11', .249, .100, 'SAFE'), person('person12', .689, .012, 'DANGER')],
                     [person('person21', .539, .047, 'SAFE'), person('person22', .113, .105, 'SAFE')])
        engine.project(both, 1_000_000_000, include_history=False)
        missing = views(both['CAM1']['assessment']['persons'], [person('person21', .540, .047, 'SAFE')])
        labels = engine.tracker.shared_label_maps(missing)
        self.assertEqual(labels['CAM2']['person21'], 'person2')

    def test_temporary_missing_ground_keeps_established_pair(self):
        engine = RiskEngine(['CAM1', 'CAM2'])
        both = views([person('person11', .249, .100, 'SAFE'), person('person12', .689, .012, 'DANGER')],
                     [person('person21', .539, .047, 'SAFE'), person('person22', .113, .105, 'SAFE')])
        engine.project(both, 1_000_000_000, include_history=False)
        for row in both['CAM2']['assessment']['persons']:
            row['xy'] = None
        labels = engine.tracker.shared_label_maps(both)
        self.assertEqual(labels['CAM1']['person11'], labels['CAM2']['person22'])
        self.assertEqual(labels['CAM1']['person12'], labels['CAM2']['person21'])

    def test_uncertain_single_view_pair_stays_separate(self):
        engine = RiskEngine(['CAM1', 'CAM2'])
        scene = views([person('person11', .1, .1, 'DANGER'), person('person12', .7, .1, 'SAFE')],
                      [person('person21', .4, .1, 'SAFE')])
        result = engine.project(scene, 1_000_000_000, include_history=False)
        self.assertEqual(len(result['persons']), 3)
        self.assertEqual(result['site_state'], 'DANGER')


if __name__ == '__main__':
    unittest.main()
