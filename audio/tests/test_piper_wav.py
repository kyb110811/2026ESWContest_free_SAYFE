"""No real subprocess, model load or playback in these synthesis contracts."""
import ast
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

from src.tts import piper_wav
from src.translation.language_support import get_language_capabilities

ROOT = Path(__file__).resolve().parents[1]
BACKUP = Path((ROOT / 'output/ru_th_tts_phase3/backup_path.txt').read_text().strip())


class PiperWavTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.model = self.root / 'fake.onnx'
        self.model.write_bytes(b'test-fixture')
        Path(str(self.model) + '.json').write_text(json.dumps({'audio': {'sample_rate': 22050}}))
        self.out = self.root / 'output.wav'
        self.models = patch.dict(piper_wav.VOICE_MODELS, {'ru': self.model})
        self.models.start()
        self.addCleanup(self.models.stop)

    def fake_run(self, command, **kwargs):
        with wave.open(str(self.out), 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(22050)
            wav.writeframes(b'\x01\x00' * 2205)
        return subprocess.CompletedProcess(command, 0, stderr='')

    def test_capability_separation(self):
        self.assertEqual(get_language_capabilities('ru'), {
            'translation_supported': True, 'tts_supported': True, 'broadcast_supported': False})
        self.assertEqual(get_language_capabilities('th'), {
            'translation_supported': True, 'tts_supported': True, 'broadcast_supported': False})

    def test_ru_wav_preserves_native_rate_and_never_claims_safety(self):
        with patch.object(piper_wav.subprocess, 'run', side_effect=self.fake_run) as run:
            result = piper_wav.synthesize_wav('ru', 'Тест.', self.out)
        self.assertTrue(result['ok'])
        self.assertEqual(result['sample_rate'], 22050)
        self.assertEqual(result['duration_sec'], 0.1)
        self.assertFalse(result['all_safe'])
        self.assertFalse(result['verified_translation_used'])
        self.assertFalse(result['broadcast_supported'])
        self.assertEqual(run.call_args.args[0], [str(piper_wav.PIPER), '--model', str(self.model),
                          '--config', str(self.model) + '.json', '--output_file', str(self.out)])
        self.assertEqual(run.call_args.kwargs['input'], 'Тест.\n')
        self.assertTrue(run.call_args.kwargs['env']['LD_LIBRARY_PATH'].startswith(str(piper_wav.PIPER_DIR)))

    def test_th_dispatch_uses_separate_wrapper(self):
        with patch('src.tts.piper_th_wav.synthesize_wav', return_value={'ok': True}) as thai:
            self.assertTrue(piper_wav.synthesize_wav('th', 'ทดสอบ', self.out)['ok'])
            thai.assert_called_once_with('ทดสอบ', self.out, timeout=90)
        self.assertFalse(self.out.exists())

    def test_th_runtime_isolation_and_native_wav(self):
        from src.tts import piper_th_wav as thai
        with patch.object(thai, 'MODEL', self.model), patch.object(
                thai.subprocess, 'run', side_effect=self.fake_run) as run, patch.dict(
                'os.environ', {'PYTHONPATH': '/bad', 'PYTHONHOME': '/bad',
                               'LD_LIBRARY_PATH': '/legacy', 'LD_PRELOAD': '/bad'}):
            result = piper_wav.synthesize_wav('th', 'ทดสอบ', self.out)
        self.assertTrue(result['ok'])
        self.assertEqual(result['sample_rate'], 22050)
        self.assertFalse(result['broadcast_supported'])
        self.assertFalse(result['verified_translation_used'])
        self.assertFalse(result['all_safe'])
        self.assertEqual(run.call_args.args[0][:5], [str(thai.PYTHON), '-I', '-B', '-m', 'piper'])
        for key in ('PYTHONPATH', 'PYTHONHOME', 'LD_LIBRARY_PATH', 'LD_PRELOAD'):
            self.assertNotIn(key, run.call_args.kwargs['env'])
        self.assertNotIn('--cuda', run.call_args.args[0])

    def test_th_missing_runtime_and_timeout_fail_closed(self):
        from src.tts import piper_th_wav as thai
        with patch.object(thai, 'MODEL', self.model):
            for exc in (FileNotFoundError('missing runtime'), subprocess.TimeoutExpired('piper', 90)):
                with patch.object(thai.subprocess, 'run', side_effect=exc):
                    result = piper_wav.synthesize_wav('th', 'ทดสอบ', self.out)
                self.assertFalse(result['ok'])
                self.assertFalse(result['broadcast_supported'])
                self.assertEqual(result['status'], 'tts_failed')

    def test_th_invalid_text_and_existing_output_do_not_launch(self):
        from src.tts import piper_th_wav as thai
        with patch.object(thai.subprocess, 'run') as run:
            self.assertEqual(piper_wav.synthesize_wav('th', ' ', self.out)['status'], 'invalid_text')
            self.out.write_bytes(b'keep')
            self.assertEqual(piper_wav.synthesize_wav('th', 'ทดสอบ', self.out)['status'], 'output_exists')
            run.assert_not_called()
        self.assertEqual(self.out.read_bytes(), b'keep')

    def test_unknown_and_empty_text_prevent_subprocess(self):
        with patch.object(piper_wav.subprocess, 'run') as run:
            self.assertEqual(piper_wav.synthesize_wav('xx', 'text', self.out)['status'], 'unsupported_language')
            self.assertEqual(piper_wav.synthesize_wav('ru', ' ', self.out)['status'], 'invalid_text')
            run.assert_not_called()

    def test_no_overwrite(self):
        self.out.write_bytes(b'keep')
        with patch.object(piper_wav.subprocess, 'run') as run:
            self.assertEqual(piper_wav.synthesize_wav('ru', 'text', self.out)['status'], 'output_exists')
            run.assert_not_called()
        self.assertEqual(self.out.read_bytes(), b'keep')

    def test_missing_model_returns_status(self):
        with patch.dict(piper_wav.VOICE_MODELS, {'ru': self.root / 'missing.onnx'}), patch.object(piper_wav.subprocess, 'run') as run:
            self.assertEqual(piper_wav.synthesize_wav('ru', 'text', self.out)['status'], 'model_unavailable')
            run.assert_not_called()

    def test_subprocess_failure_timeout_or_missing_wav_is_contained(self):
        for effect in (subprocess.TimeoutExpired('piper', 90), OSError('failed'),
                       subprocess.CompletedProcess([], -6, stderr='bad model'),
                       subprocess.CompletedProcess([], 0, stderr='')):
            with patch.object(piper_wav.subprocess, 'run') as run:
                if isinstance(effect, Exception):
                    run.side_effect = effect
                else:
                    run.return_value = effect
                result = piper_wav.synthesize_wav('ru', 'text', self.out)
                self.assertEqual(result['status'], 'tts_failed')
                self.assertFalse(result['all_safe'])

    def test_sample_rate_mismatch_is_rejected_without_resampling(self):
        Path(str(self.model) + '.json').write_text(json.dumps({'audio': {'sample_rate': 16000}}))
        with patch.object(piper_wav.subprocess, 'run', side_effect=self.fake_run):
            self.assertEqual(piper_wav.synthesize_wav('ru', 'text', self.out)['status'], 'invalid_wav')

    def test_existing_voice_paths_and_worker_command_unchanged(self):
        def models(root):
            tree = ast.parse((root / 'scripts/ui_gpu_worker.py').read_text())
            return next(ast.dump(n) for n in tree.body if isinstance(n, ast.Assign)
                        and any(isinstance(t, ast.Name) and t.id == 'MODELS' for t in n.targets))
        self.assertEqual(models(ROOT), models(BACKUP))
        def run_command(root):
            tree = ast.parse((root / 'scripts/ui_gpu_worker.py').read_text())
            fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'run_one_tts')
            return [ast.dump(n) for n in ast.walk(fn) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                    and n.func.value.id == 'subprocess']
        self.assertEqual(run_command(ROOT), run_command(BACKUP))
        for lang, voice in [('zh', 'zh_CN-huayan-medium.onnx'), ('vi', 'vi_VN-vais1000-medium.onnx')]:
            self.assertEqual(piper_wav.VOICE_MODELS[lang], ROOT / 'piper_models' / voice)

    def test_nllb_pcm_safety_and_ko_files_unchanged(self):
        for name in ('src/translation/nllb_engine.py',
                     'src/audio/korean_auracast_output.py',
                     'src/safety/fast_path.py', 'src/translation/verified_site_translations.py',
                     'src/translation/safety_guard.py', 'src/stt/construction_stt_recovery.py'):
            self.assertEqual((ROOT / name).read_bytes(), (BACKUP / name).read_bytes(), name)


if __name__ == '__main__':
    unittest.main()
