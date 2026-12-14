import csv
import tempfile
import unittest
from pathlib import Path
from src.ui.translation_history import read_translation_archive

class ArchiveTests(unittest.TestCase):
    def test_missing_file(self):
        self.assertEqual(read_translation_archive(Path('/nothing/not_a_real_sayfe_history.csv')), [])

    def test_latest_records_across_ui_sessions(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'safe_path_log.csv'
            with p.open('w', newline='', encoding='utf-8-sig') as f:
                w = csv.DictWriter(f, fieldnames=['timestamp','stt_raw','stt_corrected','zh','vi','status','input_wav'])
                w.writeheader()
                for n in range(8):
                    w.writerow({'timestamp':f'2026-10-3{n % 2}T12:00:0{n}', 'stt_raw': f'원문{n}', 'stt_corrected':f'보정{n}',
                                'zh':f'中文{n}','vi':f'Việt {n}', 'status':'ok', 'input_wav':'private_audio_file.wav'})
            rows = read_translation_archive(p, 3)
            self.assertEqual([r['stt_raw'] for r in rows], ['원문7', '원문6', '원문5'])
            self.assertNotIn('input_wav', rows[0])
            self.assertEqual(rows[0]['zh'], '中文7')
            self.assertEqual(rows[0]['vi'], 'Việt 7')

    def test_limit_clamped_and_malformed(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'safe_path_log.csv'
            p.write_text('timestamp,stt_raw\n' + ''.join(f't{i},s{i}\n' for i in range(70)), encoding='utf-8')
            self.assertEqual(len(read_translation_archive(p, 10000)), 50)
            self.assertEqual(len(read_translation_archive(p, -5)), 1)
            self.assertEqual(read_translation_archive(p, 'bad'), [])

if __name__ == '__main__': unittest.main()
