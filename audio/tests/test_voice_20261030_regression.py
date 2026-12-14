"""Recorded-text replay and synthetic adversarial tests; never run speech models.

The CSV has no rejected NLLB candidates for rows 2, 3, 9, 10. Empty strings
remain empty in replay; separate synthetic candidates exercise their fallback.
"""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests.test_field_semantics_regression import ENGINE
from tests.test_construction_stt_recovery import _compile_ui_process
from src.stt.construction_stt_recovery import recover_construction_stt
from src.safety.normalizer import normalize_text
from src.safety.construction_rules import normalize_construction_korean
from src.translation.safety_preprocessor import preprocess_for_translation
from src.translation.safety_guard import validate_translation
from src.translation.verified_site_translations import get_guarded_verified_translation

ROWS = json.loads((Path(__file__).parent / 'fixtures/voice_20261030.json').read_text())
PPE = '작업 전에 안전모와 안전대를 착용하세요.'
EXCAVATOR = '굴착기 작업 반경 안에 들어가지 마세요.'
FIRE = '화재가 발생했습니다. 작업을 중단하고 대피하세요.'
PPE_GOOD = ('作业前，请佩戴安全帽和安全带。',
            'Trước khi làm việc, hãy đội mũ bảo hộ và đeo dây an toàn.')
EXCAVATOR_GOOD = ('请勿进入挖掘机的作业范围内。',
                  'Không được đi vào phạm vi hoạt động của máy đào.')
FIRE_GOOD = ('发生火灾，请停止作业并立即撤离。',
             'Có cháy, hãy dừng công việc và sơ tán ngay.')


def processed(raw):
    recovered = recover_construction_stt(raw)['corrected']
    normalized = normalize_construction_korean(normalize_text(recovered))['normalized']
    return recovered, preprocess_for_translation(normalized)['processed']


class ObservedReplayTests(unittest.TestCase):
    def test_ten_stored_translations_are_rechecked_without_inventing_missing_outputs(self):
        for index, row in enumerate(ROWS, 1):
            with self.subTest(wav=row['input_wav']):
                recovered, source = processed(row['stt_raw'])
                verified = get_guarded_verified_translation(recovered)
                result = verified or validate_translation(source, row['zh'], row['vi'])
                self.assertEqual(result['all_safe'] is True, index in (1, 4))

    def test_recorded_unsafe_outputs_never_reach_foreign_tts(self):
        for row in ROWS[4:8]:
            with self.subTest(raw=row['stt_raw']):
                def replay(source):
                    _, source = processed(source)
                    return {**validate_translation(source, row['zh'], row['vi']),
                            'zh': row['zh'], 'vi': row['vi'], 'fallback_used': False}
                ns = _compile_ui_process(replay)
                ns['transcribe_audio'].return_value = row['stt_raw']
                self.assertEqual(ns['process_wav'](Path('/unused/replay.wav')), 'translation_blocked')
                ns['run_one_tts_streaming'].assert_not_called()
                evidence = json.loads(ns['append_csv'].call_args.args[0]['error'])
                self.assertEqual(evidence['raw_zh'], row['zh'])
                self.assertTrue(evidence['zh_missing'])

    def test_observed_excavator_term_requires_radius_and_prohibition(self):
        result = recover_construction_stt(ROWS[5]['stt_raw'])
        self.assertEqual(result['corrected'], '굴착기 작업 반경안에 들어가지 마세요.')
        for text in ('골척기 이름을 알려 주세요.', '골척기 작업 반경에 들어가세요.',
                     '골척기 작업 환경을 확인하세요.'):
            self.assertEqual(recover_construction_stt(text)['corrected'], text)

    def test_leveling_term_recovery_preserves_other_words(self):
        for prefix in ('', '여기 '):
            source = prefix + '나라시 가기 덜 됐어요. 다시 한 번 밀어 주세요.'
            self.assertEqual(recover_construction_stt(source)['corrected'],
                             prefix + '나라시까기 덜 됐어요. 다시 한 번 밀어 주세요.')

    def test_uncertain_actions_are_not_guessed(self):
        for row in (ROWS[1], ROWS[2], ROWS[4], ROWS[6], ROWS[7], ROWS[8]):
            raw = row['stt_raw']
            self.assertEqual(recover_construction_stt(raw)['corrected'], raw)
            self.assertIsNone(get_guarded_verified_translation(raw))

    def test_leveling_known_match_survives_spacing_and_punctuation(self):
        for source in ('나라시 까기 덜 됐어. 다시 한 번 밀어.',
                       '나라시가기 덜 됐어, 다시 한번 밀어.',
                       '나라시 까기 덜 됐어！ 다시 한 번 밀어。'):
            result = get_guarded_verified_translation(recover_construction_stt(source)['corrected'])
            self.assertIsNotNone(result)
            self.assertTrue(result['all_safe'])


class CommandMeaningTests(unittest.TestCase):
    def assert_safe(self, source, pair):
        self.assertIs(validate_translation(source, *pair)['all_safe'], True)

    def assert_both_blocked(self, source, pair):
        result = validate_translation(source, *pair)
        self.assertIs(result['zh_safe'], False)
        self.assertIs(result['vi_safe'], False)

    def test_ppe_synonyms_and_order(self):
        for pair in (PPE_GOOD,
                     ('工作之前，请系好安全带并戴好安全帽。',
                      'Hãy đeo dây đai an toàn và đội mũ an toàn trước khi bắt đầu công việc.')):
            self.assert_safe(PPE, pair)

    def test_ppe_omission_reversal_and_after_work_are_blocked(self):
        for pair in (
            ('作业前请佩戴安全帽。', 'Trước khi làm việc, hãy đội mũ bảo hộ.'),
            ('作业前不要佩戴安全帽和安全带。', 'Trước khi làm việc, đừng đội mũ bảo hộ và đeo dây an toàn.'),
            ('作业后请佩戴安全帽和安全带。', 'Sau khi làm việc, hãy đội mũ bảo hộ và đeo dây an toàn.'),
            ('作业前请携带安全帽和安全带。', 'Trước khi làm việc, hãy mang theo mũ bảo hộ và dây an toàn.'),
        ):
            self.assert_both_blocked(PPE, pair)

    def test_excavator_radius_synonyms(self):
        self.assert_safe(EXCAVATOR, EXCAVATOR_GOOD)
        self.assert_safe(EXCAVATOR, ('挖土机工作半径内禁止进入。',
                                    'Trong bán kính làm việc của máy xúc, cấm đi vào.'))

    def test_excavator_radius_target_and_polarity_are_mandatory(self):
        for pair in (
            ('请勿进入危险区域。', 'Không được đi vào khu vực nguy hiểm.'),
            ('请进入挖掘机作业范围。', 'Hãy đi vào phạm vi hoạt động của máy đào.'),
            ('请勿进入挖掘机。', 'Không được đi vào máy đào.'),
            ('不要停留。请进入挖掘机作业范围。', 'Đừng đứng lại. Hãy đi vào phạm vi hoạt động của máy đào.'),
            ('挖掘机作业范围很危险。请勿进入办公室。',
             'Phạm vi hoạt động của máy đào nguy hiểm. Không được đi vào văn phòng.'),
        ):
            self.assert_both_blocked(EXCAVATOR, pair)

    def test_fire_requires_stop_and_evacuation(self):
        self.assert_safe(FIRE, FIRE_GOOD)
        self.assert_safe(FIRE, ('发生火灾，立即撤离并停止工作。',
                               'Có hỏa hoạn, hãy sơ tán ngay và ngừng làm việc.'))
        for pair in (
            ('发生火灾，请立即撤离。', 'Có cháy, hãy sơ tán ngay.'),
            ('发生火灾，请停止作业。', 'Có cháy, hãy dừng công việc.'),
            ('发生火灾，不要停止作业，请撤离。', 'Có cháy, đừng dừng công việc, hãy sơ tán.'),
            ('发生火灾，停止作业，不要撤离。', 'Có cháy, dừng công việc, đừng sơ tán.'),
            ('发生火灾，停止作业。继续工作再撤离。',
             'Có cháy, dừng công việc. Tiếp tục làm việc rồi sơ tán.'),
        ):
            self.assert_both_blocked(FIRE, pair)

    def test_generic_entry_ban_cannot_borrow_unrelated_negation(self):
        self.assert_both_blocked('위험 구역에 들어가지 마세요.',
                                 ('不要停留。请进入危险区域。',
                                  'Đừng đứng lại. Hãy đi vào khu vực nguy hiểm.'))

    def test_approach_ban_cannot_be_reduced_to_entry_ban(self):
        self.assert_both_blocked('굴착기 작업 반경에 접근하지 마세요.', EXCAVATOR_GOOD)
        self.assert_safe('굴착기 작업 반경에 접근하지 마세요.',
                         ('请勿靠近挖掘机作业范围。',
                          'Không được tiếp cận phạm vi hoạt động của máy đào.'))

    def test_ppe_fallback_does_not_drop_extra_source_conditions(self):
        from src.translation.command_semantics import ppe_fallback
        for source in (PPE + ' 그리고 장비를 점검하세요.',
                       '작업 후에 안전모와 안전대를 착용하세요.',
                       '작업 전에 안전모와 안전대를 착용하지 마세요.',
                       '작업 전에 안전모와 안전대가 없으면 대피하세요.'):
            self.assertIsNone(ppe_fallback(source, 'zh'))
            self.assertIsNone(ppe_fallback(source, 'vi'))

    def test_uncertain_stt_cannot_pass_even_with_plausible_target(self):
        for row in (ROWS[4], ROWS[6], ROWS[7], ROWS[8]):
            _, source = processed(row['stt_raw'])
            pair = PPE_GOOD if row is ROWS[8] else FIRE_GOOD if '화제' in row['stt_raw'] else EXCAVATOR_GOOD
            self.assert_both_blocked(source, pair)

    def test_ppe_missing_one_item_is_repaired_as_complete_instruction(self):
        # Synthetic NLLB output: actual rejected candidates were not logged.
        with patch.object(ENGINE, 'translate_dual_batch', return_value={
            'zh': '请佩戴安全帽。', 'vi': 'Hãy đội mũ bảo hộ.', 'translation_time': 0.0,
        }):
            result = ENGINE.translate_dual_safe(PPE)
        self.assertTrue(result['all_safe'])
        self.assertTrue(result['fallback_used'])
        self.assertFalse(result['verified_translation_used'])
        self.assert_safe(PPE, (result['zh'], result['vi']))

    def test_ppe_good_translation_reaches_existing_two_outputs(self):
        with patch.object(ENGINE, 'translate_dual_batch', return_value={
            'zh': PPE_GOOD[0], 'vi': PPE_GOOD[1], 'translation_time': 0.0,
        }):
            ns = _compile_ui_process(ENGINE.translate_dual_safe)
            ns['transcribe_audio'].return_value = PPE
            self.assertEqual(ns['process_wav'](Path('/unused/ppe.wav')), 'ok')
            self.assertEqual(ns['run_one_tts_streaming'].call_count, 2)


class VadFrameBoundaryTests(unittest.TestCase):
    def test_start_chunk_is_saved_once_with_preroll_and_end_chunk_retained(self):
        import ast
        from collections import deque
        import io
        import struct
        import types
        import numpy as np

        path = Path(__file__).resolve().parents[1] / 'src/stt/vad_engine.py'
        tree = ast.parse(path.read_text())
        function = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                        and n.name == 'record_one_utterance')
        chunks = [struct.pack('<h', 1300 + i) * 512 for i in range(32)]
        for preroll, first in ((400, 0), (0, 11)):
            with self.subTest(preroll=preroll):
                process = Mock(stdout=io.BytesIO(b''.join(chunks)))
                process.poll.return_value = None
                vad = Mock(side_effect=[None] * 11 + [{'start': 0}] + [None] * 19 + [{'end': 0}])
                save = Mock()
                ns = dict(Path=Path, deque=deque, np=np, print=Mock(),
                          torch=Mock(from_numpy=lambda x: x), load_silero_vad=Mock(),
                          VADIterator=Mock(return_value=vad), time=Mock(),
                          subprocess=types.SimpleNamespace(Popen=Mock(return_value=process), PIPE=-1),
                          SAMPLE_RATE=16000, CHUNK_SAMPLES=512, THRESHOLD=.35,
                          MIN_SPEECH_MS=600, END_SILENCE_MS=900, PRE_ROLL_MS=preroll,
                          CAPTURE_DEVICE='mock-only', OUTPUT_DIR=Path('/unused'), save_wav=save)
                ns['time'].strftime.return_value = 'mock'
                exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), 'exec'), ns)
                ns['record_one_utterance']()
                self.assertEqual(save.call_args.args[1], chunks[first:])
                process.terminate.assert_called_once()


if __name__ == '__main__':
    unittest.main()
