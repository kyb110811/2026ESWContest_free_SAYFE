import unittest
import time

import numpy as np

from AudioDetection.core import AudioState, EventDetector
from AudioDetection.runtime import AudioRuntime
from AudioDetection.settings import load_config


class ExplosionAggregationTests(unittest.TestCase):
    def setUp(self):
        self.labels = [
            'Background noise', 'Explosion', 'Bang', 'Cap gun',
            'Machine gun', 'Smash, crash', 'Generic impact sounds', 'Siren',
        ]
        self.detector = EventDetector(self.labels, load_config())

    def test_related_scores_trigger_one_explosion_event_and_keep_raw_inputs(self):
        scores = [.8, .04, .04, .08, .08, .08, .2, .01]
        adjusted = self.detector.adjusted_scores(scores)
        self.assertAlmostEqual(adjusted[1], .32)
        self.assertAlmostEqual(adjusted[6], .2)
        hazards, events = self.detector.update(scores, 0, 'CAM1')
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['label'], 'Explosion')
        self.assertEqual(events[0]['trigger'], 'threshold')
        self.assertAlmostEqual(hazards[0]['score'], .32)

    def test_generic_impact_is_not_added_and_sum_is_capped(self):
        scores = [.8, .01, .01, .01, .01, .01, .8, .01]
        self.assertAlmostEqual(self.detector.adjusted_scores(scores)[1], .05)
        self.assertEqual(self.detector.update(scores, 0, 'CAM1')[1], [])
        scores = [.01, .8, .7, .7, .7, .7, .01, .01]
        self.assertEqual(self.detector.adjusted_scores(scores)[1], 1.0)

    def test_lower_threshold_detects_explosion_below_louder_background(self):
        config = load_config()
        self.assertEqual((config['device'], config['cpu_threads']), ('cpu', 1))
        self.assertEqual(config['decision_seconds'], 1.5)
        self.assertEqual(config['danger_threshold'], .25)
        quiet = [.9, .24, 0, 0, 0, 0, 0, 0]
        loud = [.9, .26, 0, 0, 0, 0, 0, 0]
        self.assertEqual(self.detector.update(quiet, 0, 'CAM1')[1], [])
        events = self.detector.update(loud, 1, 'CAM1')[1]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['trigger'], 'threshold')

    def test_published_result_and_event_use_combined_score(self):
        config = load_config()
        state = AudioState(config)
        runtime = AudioRuntime(config, state)
        stamp = time.monotonic_ns()
        microphone = runtime.microphones['CAM1']
        microphone.buffer.append(np.zeros(16000, dtype=np.float32), stamp)
        state.cameras['CAM1'].update(capture_status='CAPTURING', capture_ns=stamp)
        scores = np.array([.8, .04, .04, .08, .08, .08, .2, .01])
        runtime.publish(self.labels, self.detector, 'CAM1', microphone.buffer.snapshot(),
                        scores, stamp, stamp + 1_000_000)
        result = state.cameras['CAM1']['result']
        self.assertAlmostEqual(result['scores'][1], .32)
        self.assertTrue(result['danger'])
        self.assertAlmostEqual(result['hazards'][0]['score'], .32)
        self.assertEqual(state.events[0]['kind'], 'audio_danger_started')
        self.assertAlmostEqual(state.events[0]['score'], .32)


if __name__ == '__main__':
    unittest.main()
