"""Model-free phase 1 contracts. No worker, UI server, TTS or device startup."""
import ast
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def functions_from(relative, names, namespace):
    tree = ast.parse((ROOT / relative).read_text())
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), relative, 'exec'), namespace)
    return namespace


def engine_module():
    spec = importlib.util.spec_from_file_location('phase1_engine_test', ROOT / 'src/translation/nllb_engine.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict('sys.modules', {'ctranslate2': SimpleNamespace(),
                                  'transformers': SimpleNamespace(AutoTokenizer=None)}):
        spec.loader.exec_module(module)
    return module


class TextTranslationTests(unittest.TestCase):
    def setUp(self):
        self.engine = engine_module()
        tokenizer = Mock()
        tokenizer.return_value = {'input_ids': [1]}
        tokenizer.unk_token_id = -1
        tokenizer.convert_tokens_to_ids.side_effect = lambda x: x
        tokenizer.convert_ids_to_tokens.side_effect = lambda x: x
        tokenizer.decode.side_effect = lambda tokens, **kw: ' '.join(tokens)
        translator = Mock()
        translator.translate_batch.side_effect = lambda source, **kw: [
            SimpleNamespace(hypotheses=[[prefix[0], 'raw-result']])
            for prefix in kw['target_prefix']
        ]
        self.tokenizer, self.translator = tokenizer, translator
        self.engine.load_model = Mock(return_value=(tokenizer, translator))

    def test_codes_and_inference_parameters(self):
        result = self.engine.translate_text_batch('회의는 오후 세 시에 시작합니다.')
        self.assertEqual(set(result['translations']), {'zh', 'vi', 'ru', 'th'})
        args, kw = self.translator.translate_batch.call_args
        self.assertEqual(kw['target_prefix'], [['zho_Hans'], ['vie_Latn'], ['rus_Cyrl'], ['tha_Thai']])
        self.assertEqual(len(args[0]), 4)
        self.assertEqual(kw['beam_size'], 1)
        self.assertEqual(kw['max_decoding_length'], 48)
        self.assertEqual(kw['repetition_penalty'], 1.05)
        self.assertEqual(self.tokenizer.src_lang, 'kor_Hang')

    def test_gold_input_is_never_verified_in_text_api(self):
        from src.translation.verified_site_translations import VERIFIED_SITE_TRANSLATIONS
        for source in VERIFIED_SITE_TRANSLATIONS:
            result = self.engine.translate_text_batch(source, ('ru', 'th'))
            self.assertFalse(result['all_safe'])
            self.assertFalse(result['verified_translation_used'])
            self.assertFalse(result['broadcast_supported'])
            self.assertEqual(result['safety_status'], 'unverified')
            self.assertEqual(result['tts_status'], {'ru': 'unsupported_tts', 'th': 'unsupported_tts'})

    def test_selection_order_and_deduplication(self):
        result = self.engine.translate_text_batch('일반 문장', ('th', 'ru', 'th'))
        self.assertEqual(list(result['translations']), ['th', 'ru'])

    def test_bad_selection_rejected_before_model_load(self):
        for selected in ((), ('xx',), ('ru', 'xx'), 'ru'):
            with self.assertRaises(ValueError):
                self.engine.translate_text_batch('일반 문장', selected)
        with self.assertRaises(ValueError):
            self.engine.translate_text_batch('   ')
        self.engine.load_model.assert_not_called()

    def test_missing_token_and_incomplete_results_fail(self):
        self.tokenizer.convert_tokens_to_ids.return_value = -1
        self.tokenizer.convert_tokens_to_ids.side_effect = None
        with self.assertRaises(ValueError):
            self.engine.translate_text_batch('일반 문장', ('th',))
        self.translator.translate_batch.assert_not_called()
        self.tokenizer.convert_tokens_to_ids.side_effect = lambda x: x
        self.translator.translate_batch.side_effect = lambda *a, **k: []
        with self.assertRaises(RuntimeError):
            self.engine.translate_text_batch('일반 문장', ('ru',))

    def test_legacy_dual_still_has_only_zh_vi(self):
        result = self.engine.translate_dual_batch('일반 문장')
        self.assertEqual(set(result), {'source', 'zh', 'vi', 'translation_time', 'device'})
        self.assertEqual(self.translator.translate_batch.call_args.kwargs['target_prefix'],
                         [['zho_Hans'], ['vie_Latn']])


class UnsupportedBroadcastTests(unittest.TestCase):
    def test_api_rejects_text_only_selections_without_launch(self):
        from src.ui import safety_web as web
        with patch.object(web.subprocess, 'Popen') as launch, patch.object(web, 'broadcast_process', None):
            client = web.app.test_client()
            for languages in (['ru'], ['th'], ['ru', 'th'], ['ko', 'zh', 'vi', 'ru']):
                response = client.post('/api/start', json={'languages': languages})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json['status'], 'broadcast_pending')
                self.assertFalse(response.json['all_safe'])
            launch.assert_not_called()

    def test_existing_ui_language_selections(self):
        from itertools import combinations
        from src.ui import safety_web as web
        for count in (1, 2, 3):
            for languages in combinations(('ko', 'zh', 'vi'), count):
                with patch.object(web.subprocess, 'Popen') as launch, patch.object(web, 'broadcast_process', None), patch.dict(web.state):
                    launch.return_value.pid = 123
                    response = web.app.test_client().post('/api/start', json={'languages': list(languages)})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json['languages'], list(languages))
                    self.assertEqual(launch.call_args.kwargs['env']['SAYFE_LANGUAGES'], ','.join(languages))

    def test_worker_selection_does_not_route_ru_th(self):
        tree = ast.parse((ROOT / 'scripts/ui_gpu_worker.py').read_text())
        nodes = [n for n in tree.body if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id in ('SELECTED_LANGUAGES', 'OUTPUT_LANGUAGES') for t in n.targets)]
        for selection, expected in [('ko,zh,vi', ('zh', 'vi')), ('zh', ('zh',)), ('vi', ('vi',)), ('ko', ()), ('ru,th', ()), ('zh,ru', ('zh',))]:
            ns = {'os': os}
            with patch.dict(os.environ, {'SAYFE_LANGUAGES': selection}):
                exec(compile(ast.Module(body=nodes, type_ignores=[]), 'selection', 'exec'), ns)
            self.assertEqual(ns['OUTPUT_LANGUAGES'], expected)
            self.assertEqual(ns['SELECTED_LANGUAGES'], set(selection.split(',')))

    def test_direct_worker_and_controller_reject_before_startup(self):
        for selected in ({'ru'}, {'th'}, {'ko', 'zh', 'vi', 'ru'}):
            ns = functions_from('scripts/ui_gpu_worker.py', ['main'],
                                {'SELECTED_LANGUAGES': selected, 'print': Mock()})
            # No hardware globals are supplied: reaching one would fail the test.
            self.assertIsNone(ns['main']())
            self.assertEqual(ns['print'].call_args.args[1]['status'], 'broadcast_pending')
            ns = functions_from('scripts/ui_mic_controller.py', ['main'], {'os': os, 'print': Mock()})
            with patch.dict(os.environ, {'SAYFE_LANGUAGES': ','.join(selected)}):
                self.assertIsNone(ns['main']())
            self.assertEqual(ns['print'].call_args.args[1]['status'], 'broadcast_pending')

    def test_no_tts_model_or_playback_access_for_ru_th(self):
        ns = functions_from('scripts/ui_gpu_worker.py', ['run_one_tts', 'run_one_tts_streaming'], {})
        for lang in ('ru', 'th'):
            for function in ('run_one_tts', 'run_one_tts_streaming'):
                status = ns[function](lang, 'unverified', Path('/unused.wav'), None)
                self.assertEqual(status['status'], 'broadcast_pending')
                self.assertFalse(status['all_safe'])


class RemovedLanguageTests(unittest.TestCase):
    """Migration contract: infer removed codes from the pre-change snapshot."""
    def setUp(self):
        backup = Path((ROOT / 'output/th_replacement/backup_path.txt').read_text().strip())
        tree = ast.parse((backup / 'src/translation/nllb_engine.py').read_text())
        previous = next(ast.literal_eval(n.value) for n in tree.body
                        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
                        and n.target.id == 'LANGUAGES')
        self.engine = engine_module()
        self.removed = set(previous) - set(self.engine.LANGUAGES)
        self.assertEqual(len(self.removed), 1)
        self.engine.load_model = Mock(side_effect=AssertionError('must not load a model'))

    def test_removed_code_is_not_translation_or_capability_language(self):
        from src.translation.language_support import SUPPORTED_LANGUAGES, TEXT_ONLY_LANGUAGES
        self.assertEqual(SUPPORTED_LANGUAGES, ('ko', 'zh', 'vi', 'ru', 'th'))
        self.assertEqual(TEXT_ONLY_LANGUAGES, ())
        for code in self.removed:
            self.assertNotIn(code, SUPPORTED_LANGUAGES)
            self.assertNotIn(code, TEXT_ONLY_LANGUAGES)
            with self.assertRaises(ValueError):
                self.engine.translate_text_batch('일반 문장', [code])
        self.engine.load_model.assert_not_called()

    def test_removed_api_language_or_slot_never_launches(self):
        from src.ui import safety_web as web
        with patch.object(web.subprocess, 'Popen') as launch, patch.object(web, 'broadcast_process', None):
            for code in self.removed:
                for selected in ([code], ['ko', 'zh', 'vi', code]):
                    response = web.app.test_client().post('/api/start', json={'languages': selected})
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.json['status'], 'unsupported_language')
                response = web.app.test_client().post('/api/start', json={
                    'foreign_slots': {'FOREIGN_A': code, 'FOREIGN_B': 'vi'}})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json['status'], 'invalid_slot_assignment')
            launch.assert_not_called()

    def test_removed_worker_controller_and_tts_requests_rejected(self):
        for code in self.removed:
            ns = functions_from('scripts/ui_gpu_worker.py', ['main'],
                                {'SELECTED_LANGUAGES': {'ko', code}, 'print': Mock()})
            self.assertIsNone(ns['main']())
            self.assertEqual(ns['print'].call_args.args[1]['status'], 'unsupported_language')
            ns = functions_from('scripts/ui_mic_controller.py', ['main'], {'os': os, 'print': Mock()})
            with patch.dict(os.environ, {'SAYFE_LANGUAGES': 'ko,' + code}):
                self.assertIsNone(ns['main']())
            self.assertEqual(ns['print'].call_args.args[1]['status'], 'unsupported_language')
            ns = functions_from('scripts/ui_gpu_worker.py', ['run_one_tts', 'run_one_tts_streaming'], {})
            playback = Mock()
            for name in ('run_one_tts', 'run_one_tts_streaming'):
                result = ns[name](code, 'text', Path('/unused.wav'), playback)
                self.assertEqual(result['status'], 'unsupported_language')
                self.assertFalse(result['all_safe'])
            self.assertEqual(playback.mock_calls, [])

    def test_legacy_nllb_functions_and_runtime_configuration_unchanged(self):
        backup = Path((ROOT / 'output/th_replacement/backup_path.txt').read_text().strip())
        def functions(path):
            return {n.name: ast.dump(n) for n in ast.parse(path.read_text()).body
                    if isinstance(n, ast.FunctionDef) and n.name != 'translate_text_batch'}
        self.assertEqual(functions(backup / 'src/translation/nllb_engine.py'),
                         functions(ROOT / 'src/translation/nllb_engine.py'))


if __name__ == '__main__':
    unittest.main()
