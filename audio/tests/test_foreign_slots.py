"""Slot routing contracts and before/after equivalence; memory sinks only."""
import ast
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import importlib.util
import io
import os
from pathlib import Path
import queue
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np
from src.audio import auracast_output as audio
from src.audio.foreign_slots import (
    KOREAN, KOREAN_LANGUAGE, SLOT_OUTPUTS, FOREIGN_A, FOREIGN_B,
    DEFAULT_FOREIGN_SLOTS, ForeignSlotAssignment, assignment_error,
    request_assignment, runtime_assignment,
)

ROOT = Path(__file__).resolve().parents[1]
BACKUP = Path((ROOT / 'output/foreign_slots_phase2/backup_path.txt').read_text().strip())
DEFAULT_ENV = {'SAYFE_FOREIGN_A': 'zh', 'SAYFE_FOREIGN_B': 'vi', 'SAYFE_LANGUAGES': 'ko,zh,vi'}


def compile_functions(path, names, ns):
    tree = ast.parse(path.read_text())
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), ns)
    return ns


def old_audio_module():
    spec = importlib.util.spec_from_file_location('phase2_old_audio', BACKUP / 'src/audio/auracast_output.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pcm(value):
    return np.full(audio.PCM_FRAMES_PER_CHUNK, value, dtype='<i2').tobytes()


def worker_namespace(path):
    from src.safety.normalizer import normalize_text
    from src.safety.construction_rules import normalize_construction_korean
    ns = {
        'Path': Path, 'time': time, 'datetime': datetime,
        'TTS_ROOT': Path('/unused'), 'OUTPUT_LANGUAGES': ('zh', 'vi'),
        'PTT_OUTPUTS': ('BIG0', 'BIG1'), 'PTT_BIG_OUTPUTS': ('BIG0', 'BIG1'),
        'run_one_tts': Mock(return_value=0.0), 'send_general_to_btd700': Mock(return_value=True),
        'normalize_text': normalize_text,
        'normalize_construction_korean': normalize_construction_korean,
        'translate_dual_safe': Mock(return_value={'zh': '原文', 'vi': 'Văn bản', 'all_safe': None, 'blocked': False}),
        'ThreadPoolExecutor': ThreadPoolExecutor, 'as_completed': as_completed,
        'get_auracast_playback': Mock(), 'run_one_tts_streaming': Mock(return_value=0.0),
        'append_csv': Mock(), 'print': Mock(), 'transcribe_audio': Mock(),
    }
    return compile_functions(path, ['process_wav'], ns)


class SlotDefinitionTests(unittest.TestCase):
    def test_defaults_and_fixed_outputs(self):
        self.assertEqual(DEFAULT_FOREIGN_SLOTS.as_dict(), {FOREIGN_A: 'zh', FOREIGN_B: 'vi'})
        self.assertEqual(SLOT_OUTPUTS, {KOREAN: 'BTD700', FOREIGN_A: 'LEFT', FOREIGN_B: 'RIGHT'})
        self.assertEqual(KOREAN_LANGUAGE, 'ko')
        self.assertEqual(runtime_assignment(DEFAULT_ENV), (DEFAULT_FOREIGN_SLOTS, None))

    def test_assignment_is_immutable(self):
        from dataclasses import FrozenInstanceError
        with self.assertRaises(FrozenInstanceError):
            DEFAULT_FOREIGN_SLOTS.foreign_a = 'ru'

    def test_capability_precedes_runtime_and_duplicate_checks(self):
        for assignment in (ForeignSlotAssignment('ru', 'vi'), ForeignSlotAssignment('zh', 'th'),
                           ForeignSlotAssignment('ru', 'th'), ForeignSlotAssignment('ru', 'ru')):
            error = assignment_error(assignment, require_default=True)
            self.assertEqual(error['status'], 'broadcast_pending')
            self.assertFalse(error['all_safe'])

    def test_duplicates_rejected(self):
        for language in ('zh', 'vi'):
            self.assertEqual(assignment_error(ForeignSlotAssignment(language, language))['status'], 'duplicate_language')

    def test_swap_is_structurally_supported_but_not_enabled_on_device(self):
        swapped = ForeignSlotAssignment('vi', 'zh')
        self.assertIsNone(assignment_error(swapped))
        self.assertEqual(swapped.slot_for('zh'), FOREIGN_B)
        self.assertEqual(assignment_error(swapped, require_default=True)['status'], 'unsupported_slot_assignment')

    def test_invalid_api_assignments(self):
        for value in ([], 'zh', {}, {FOREIGN_A: 'zh'}, {FOREIGN_A: [], FOREIGN_B: 'vi'},
                      {FOREIGN_A: 'ko', FOREIGN_B: 'vi'}, {FOREIGN_A: 'xx', FOREIGN_B: 'vi'}):
            self.assertEqual(request_assignment(value)[1]['status'], 'invalid_slot_assignment')

    def test_ko_source_unchanged_and_setup_keeps_zh_vi_slot_order(self):
        path = 'src/audio/korean_auracast_output.py'
        self.assertEqual((ROOT / path).read_bytes(), (BACKUP / path).read_bytes())
        from src.audio.broadcast_mode import BroadcastMode, transmitter_commands

        commands = transmitter_commands(BroadcastMode())
        self.assertLess(
            commands.index('nac broadcast_name "CHINESE              " 0'),
            commands.index('nac broadcast_name "VIETNAMESE           " 1'),
        )
        self.assertEqual(commands[-1], "nac start")
        for path in ('src/translation/verified_site_translations.py',
                     'src/translation/safety_guard.py', 'src/translation/safety_preprocessor.py',
                     'src/translation/safety_fallback.py', 'src/stt/construction_stt_recovery.py'):
            self.assertEqual((ROOT / path).read_bytes(), (BACKUP / path).read_bytes(), path)


class PcmSlotTests(unittest.TestCase):
    def capture(self, cls, routes, assignment=None):
        frames, done = [], threading.Event()
        def sink(frame):
            frames.append(frame)
            if len(frames) == 3:
                done.set()
        kwargs = {'sink': sink}
        if assignment is not None:
            kwargs['slot_assignment'] = assignment
        playback = cls(**kwargs)
        try:
            with playback._condition:
                for route, values in routes:
                    for value in values:
                        playback._put_chunk(route, pcm(value), block=False)
            self.assertTrue(done.wait(2), 'no memory-sink PCM')
            return frames[:3]
        finally:
            playback.stop()

    def test_default_both_channels_byte_identical_to_backup(self):
        before = self.capture(old_audio_module().AuracastPlaybackQueue,
                              [('zh', [100, 200, 300]), ('vi', [-100, -200, -300])])
        after = self.capture(audio.AuracastPlaybackQueue,
                             [(FOREIGN_A, [100, 200, 300]), (FOREIGN_B, [-100, -200, -300])])
        self.assertEqual(before, after)
        for i, frame in enumerate(after, 1):
            stereo = np.frombuffer(frame, dtype='<i2').reshape(-1, 2)
            self.assertTrue(np.all(stereo[:, 0] == i * 100))
            self.assertTrue(np.all(stereo[:, 1] == -i * 100))

    def test_default_one_channel_and_silence_identical(self):
        for lang, slot in [('zh', FOREIGN_A), ('vi', FOREIGN_B)]:
            self.assertEqual(
                self.capture(old_audio_module().AuracastPlaybackQueue, [(lang, [11, 22, 33])]),
                self.capture(audio.AuracastPlaybackQueue, [(slot, [11, 22, 33])]),
            )

    def test_legacy_language_calls_same_pcm(self):
        routes = [('zh', [9, 8, 7]), ('vi', [6, 5, 4])]
        self.assertEqual(self.capture(old_audio_module().AuracastPlaybackQueue, routes),
                         self.capture(audio.AuracastPlaybackQueue, routes))

    def test_language_is_not_physical_side(self):
        frames = self.capture(audio.AuracastPlaybackQueue,
                              [('zh', [1, 2, 3]), ('vi', [4, 5, 6])], ForeignSlotAssignment('vi', 'zh'))
        for i, frame in enumerate(frames):
            stereo = np.frombuffer(frame, dtype='<i2').reshape(-1, 2)
            self.assertTrue(np.all(stereo[:, 0] == i + 4))
            self.assertTrue(np.all(stereo[:, 1] == i + 1))

    def test_independent_bounded_queues_and_legacy_aliases(self):
        playback = audio.AuracastPlaybackQueue(sink=lambda frame: None, max_queue_seconds=0.02)
        try:
            self.assertIs(playback.zh_pcm_queue, playback.foreign_a_pcm_queue)
            self.assertIs(playback.vi_pcm_queue, playback.foreign_b_pcm_queue)
            self.assertIsNot(playback.foreign_a_pcm_queue, playback.foreign_b_pcm_queue)
            with playback._condition:
                playback._put_chunk(FOREIGN_A, pcm(1), block=False)
                self.assertEqual(playback.pending_slot_chunks(), {FOREIGN_A: 1, FOREIGN_B: 0})
                with self.assertRaises(queue.Full):
                    playback._put_chunk(FOREIGN_A, pcm(2), block=False)
                self.assertEqual(playback.foreign_a_pcm_queue.maxsize, 1)
                self.assertEqual(playback.foreign_b_pcm_queue.maxsize, 1)
        finally:
            playback.stop()

    def test_preemption_and_stale_generation_drop_match_backup(self):
        for cls, routes in [(old_audio_module().AuracastPlaybackQueue, ('zh', 'vi')),
                            (audio.AuracastPlaybackQueue, (FOREIGN_A, FOREIGN_B))]:
            playback = cls(sink=lambda frame: None)
            try:
                with playback._condition:
                    generation = playback.current_generation()
                    for route in routes:
                        playback._put_chunk(route, pcm(1))
                    self.assertEqual(playback.preempt(), generation + 1)
                    self.assertEqual(playback.pending_chunks(), {'zh': 0, 'vi': 0})
                    for route in routes:
                        self.assertEqual(playback.stream_raw_pcm(route, io.BytesIO(pcm(8)), 48000,
                                                                 generation=generation), 0)
                    self.assertEqual(playback.pending_chunks(), {'zh': 0, 'vi': 0})
            finally:
                playback.stop()

    def test_invalid_assignment_never_starts_queue_thread_or_device(self):
        with patch.object(audio.threading.Thread, 'start') as start, patch.object(audio.subprocess, 'Popen') as popen:
            for assignment in (ForeignSlotAssignment('ru', 'vi'), ForeignSlotAssignment('zh', 'th'),
                               ForeignSlotAssignment('zh', 'zh'), ForeignSlotAssignment('vi', 'zh')):
                with self.assertRaises(ValueError):
                    audio.AuracastPlaybackQueue(slot_assignment=assignment)
            start.assert_not_called()
            popen.assert_not_called()


class RuntimeSlotTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, DEFAULT_ENV)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_api_default_exports_slots_and_preserves_languages(self):
        from src.ui import safety_web as web
        with patch.object(web.subprocess, 'Popen') as launch, patch.object(web, 'broadcast_process', None), patch.dict(web.state):
            launch.return_value.pid = 123
            response = web.app.test_client().post('/api/start', json={})
            self.assertEqual(response.status_code, 200)
            env = launch.call_args.kwargs['env']
            self.assertEqual(env['SAYFE_FOREIGN_A'], 'zh')
            self.assertEqual(env['SAYFE_FOREIGN_B'], 'vi')
            self.assertEqual(env['SAYFE_LANGUAGES'], 'ko,zh,vi')

    def test_api_rejects_unsupported_duplicate_and_swap_before_launch(self):
        from src.ui import safety_web as web
        with patch.object(web.subprocess, 'Popen') as launch, patch.object(web, 'broadcast_process', None):
            for a, b, status in [('ru', 'vi', 'broadcast_pending'), ('zh', 'th', 'broadcast_pending'),
                                 ('ru', 'th', 'broadcast_pending'), ('zh', 'zh', 'duplicate_language'),
                                 ('vi', 'zh', 'unsupported_slot_assignment')]:
                response = web.app.test_client().post('/api/start', json={'foreign_slots': {FOREIGN_A: a, FOREIGN_B: b}})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json['status'], status)
                self.assertFalse(response.json['all_safe'])
            launch.assert_not_called()

    def test_direct_worker_and_controller_reject_before_any_startup(self):
        for key, value, status in [('SAYFE_FOREIGN_A', 'ru', 'broadcast_pending'),
                                   ('SAYFE_FOREIGN_B', 'th', 'broadcast_pending'),
                                   ('SAYFE_FOREIGN_B', 'zh', 'duplicate_language')]:
            for name in ('ui_gpu_worker.py', 'ui_mic_controller.py'):
                ns = compile_functions(ROOT / 'scripts' / name, ['main'],
                                       {'os': os, 'print': Mock(), 'SELECTED_LANGUAGES': {'ko', 'zh', 'vi'}})
                with patch.dict(os.environ, {key: value}):
                    self.assertIsNone(ns['main']())
                self.assertEqual(ns['print'].call_args.args[1]['status'], status)

    def test_ru_th_process_request_has_zero_tts_and_zero_queue_put(self):
        for key, lang in [('SAYFE_FOREIGN_A', 'ru'), ('SAYFE_FOREIGN_B', 'th')]:
            ns = worker_namespace(ROOT / 'scripts/ui_gpu_worker.py')
            playback = ns['get_auracast_playback'].return_value
            with patch.dict(os.environ, {key: lang}):
                self.assertEqual(ns['process_wav'](Path('/unused/input.wav')), 'broadcast_pending')
            ns['run_one_tts_streaming'].assert_not_called()
            ns['transcribe_audio'].assert_not_called()
            ns['get_auracast_playback'].assert_not_called()
            playback._put_chunk.assert_not_called()
            self.assertFalse(ns['append_csv'].call_args.args[0]['all_safe'])

    def test_ru_th_tts_entrypoints_never_lookup_voice_or_put_pcm(self):
        for key, lang in [('SAYFE_FOREIGN_A', 'ru'), ('SAYFE_FOREIGN_B', 'th')]:
            playback = Mock()
            fake_subprocess = Mock()
            # No MODELS is supplied: accessing it would fail instead of returning status.
            ns = compile_functions(ROOT / 'scripts/ui_gpu_worker.py', ['run_one_tts', 'run_one_tts_streaming'], {'subprocess': fake_subprocess})
            with patch.dict(os.environ, {key: lang}):
                for fn in ('run_one_tts', 'run_one_tts_streaming'):
                    result = ns[fn]('zh', 'text', Path('/unused.wav'), playback)
                    self.assertEqual(result['status'], 'broadcast_pending')
            self.assertEqual(playback.mock_calls, [])
            self.assertEqual(fake_subprocess.mock_calls, [])

    def test_worker_tts_routes_slots_with_unchanged_voice_and_text(self):
        models = {'zh': (Path('/zh.onnx'), Path('/zh.json')), 'vi': (Path('/vi.onnx'), Path('/vi.json'))}
        ns = compile_functions(ROOT / 'scripts/ui_gpu_worker.py', ['run_one_tts_streaming'],
                               {'MODELS': models, 'PIPER': Path('/piper'), 'PIPER_ENV': {}, 'print': Mock()})
        playback = Mock()
        playback.stream_slot_piper.return_value = (0.2, 3)
        for lang, slot in [('zh', FOREIGN_A), ('vi', FOREIGN_B)]:
            self.assertEqual(ns['run_one_tts_streaming'](lang, 'same-text', Path('/archive.wav'), playback), 0.2)
            args, kw = playback.stream_slot_piper.call_args
            self.assertEqual(args, (slot, 'same-text'))
            self.assertEqual(kw['model'], models[lang][0])
            self.assertEqual(kw['config'], models[lang][1])
        playback.stream_piper.assert_not_called()

    def test_default_process_gold_and_general_results_match_backup(self):
        from src.translation.verified_site_translations import VERIFIED_SITE_TRANSLATIONS
        for source in list(VERIFIED_SITE_TRANSLATIONS) + ['회의는 오후 세 시에 시작합니다.']:
            summaries = []
            for root in (BACKUP, ROOT):
                ns = worker_namespace(root / 'scripts/ui_gpu_worker.py')
                ns['transcribe_audio'].return_value = source
                result = ns['process_wav'](Path('/unused/input.wav'))
                row = ns['append_csv'].call_args.args[0].copy()
                for key in list(row):
                    if key == 'timestamp' or key.endswith('_sec'):
                        del row[key]
                calls = sorted((c.args[0], c.args[1], c.args[2]) for c in ns['run_one_tts_streaming'].call_args_list)
                summaries.append((result, row, calls, ns['translate_dual_safe'].call_count))
            self.assertEqual(*summaries, msg=source)

    def test_ui_labels_and_no_ru_th_broadcast_controls(self):
        from src.ui.safety_web import HTML
        for label in ('FOREIGN A', 'FOREIGN B', 'nRF LEFT', 'nRF RIGHT', 'BTD700'):
            self.assertIn(label, HTML)
        self.assertNotIn('id="lang-ru"', HTML)
        self.assertNotIn('id="lang-th"', HTML)


class FastPathSlotTests(unittest.TestCase):
    def test_default_fast_path_result_and_ko_ipc_identical(self):
        results = []
        for root in (BACKUP, ROOT):
            playback = Mock()
            playback.preempt.return_value = 7
            playback.enqueue_wav.side_effect = [2, 3]
            playback.enqueue_slot_wav.side_effect = [2, 3]
            playback.pending_chunks.return_value = {'zh': 2, 'vi': 3}
            paths = {lang: Path('/unused') / (lang + '.wav') for lang in ('ko', 'zh', 'vi')}
            ns = compile_functions(root / 'src/safety/fast_path.py', ['trigger_fast_path'],
                                   {'get_fast_path_wav_map': Mock(return_value=paths),
                                    'get_auracast_playback': Mock(return_value=playback),
                                    'request_korean_fast_path': Mock(return_value=True), 'print': Mock()})
            with patch.dict(os.environ, DEFAULT_ENV):
                results.append(ns['trigger_fast_path']('GAS_DANGER'))
            ns['request_korean_fast_path'].assert_called_once_with(paths['ko'])
            playback.preempt.assert_called_once()
            if root == ROOT:
                self.assertEqual([c.args for c in playback.enqueue_slot_wav.call_args_list],
                                 [(FOREIGN_A, paths['zh']), (FOREIGN_B, paths['vi'])])
                playback.enqueue_wav.assert_not_called()
        self.assertEqual(*results)

    def test_ru_th_fast_path_has_no_audio_or_preemption_or_ko_ipc(self):
        from src.safety import fast_path
        for key, lang in [('SAYFE_FOREIGN_A', 'ru'), ('SAYFE_FOREIGN_B', 'th')]:
            with patch.dict(os.environ, {**DEFAULT_ENV, key: lang}), patch.object(fast_path, 'get_fast_path_wav_map') as assets, patch.object(fast_path, 'get_auracast_playback') as playback, patch.object(fast_path, 'request_korean_fast_path') as ko:
                self.assertEqual(fast_path.trigger_fast_path('GAS_DANGER')['status'], 'broadcast_pending')
                assets.assert_not_called()
                playback.assert_not_called()
                ko.assert_not_called()


if __name__ == '__main__':
    unittest.main()
