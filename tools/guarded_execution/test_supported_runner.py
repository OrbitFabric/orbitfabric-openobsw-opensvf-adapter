"""Focused admission controls; mocked dispatch only where explicitly indicated."""
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from guarded_execution import GuardRejected
from supported_runner import ORACLE_DIR, admit_oracle, execute_supported

BASE = Path(os.environ['R108C32D_BASELINE'])


class SupportedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = BASE / 'oracle/R108C31B_SEMANTIC_ORACLE.zip'
        self.root = Path(temp.name) / ORACLE_DIR
        with zipfile.ZipFile(self.archive) as z:
            z.extractall(self.root.parent)

    def test_exact_oracle(self):
        admit_oracle(self.archive, self.root)

    def test_modified_code(self):
        p = self.root / 'oracle.py'
        p.write_bytes(p.read_bytes() + b'\n# altered\n')
        with patch('supported_runner.execute_guarded') as call:
            with self.assertRaises(GuardRejected):
                execute_supported(None, 'fixture', lane='g1', oracle_archive=self.archive,
                                  oracle_root=self.root)
            call.assert_not_called()

    def test_extra_file(self):
        (self.root / 'extra.py').write_text('pass\n')
        with self.assertRaises(ValueError):
            admit_oracle(self.archive, self.root)

    def test_missing_file(self):
        (self.root / 'oracle.py').unlink()
        with self.assertRaises(ValueError):
            admit_oracle(self.archive, self.root)

    def test_wrong_archive(self):
        wrong = self.root.parent / 'wrong.zip'
        wrong.write_bytes(self.archive.read_bytes() + b'altered')
        with self.assertRaises(ValueError):
            admit_oracle(wrong, self.root)

    def test_override_refused(self):
        with patch('supported_runner.execute_guarded') as call:
            with self.assertRaises(GuardRejected):
                execute_supported(None, 'fixture', lane='g1', oracle_archive=self.archive,
                                  oracle_root=self.root, semantic_oracle=lambda **_: {})
            call.assert_not_called()

    def test_lane_refused(self):
        with self.assertRaises(GuardRejected):
            execute_supported(None, 'fixture', lane='other', oracle_archive=self.archive,
                              oracle_root=self.root)

    def test_mandatory_callback(self):
        with patch('supported_runner.execute_guarded', return_value={'decision': 'GUARDED_EXECUTION_PASS',
                                                        'semantic_oracle': {'lane': 'power'}}) as call:
            r = execute_supported(None, 'fixture', lane='power', oracle_archive=self.archive,
                                  oracle_root=self.root)
            self.assertEqual(call.call_args.kwargs['semantic_oracle'].args, ('power',))
            self.assertEqual(r['supported_lane'], 'power')
            self.assertEqual(r['semantic_oracle']['lane'], 'power')  # fixture only


if __name__ == '__main__':
    unittest.main()
