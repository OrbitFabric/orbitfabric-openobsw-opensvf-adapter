"""C2 negative controls, independent of installed Core."""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

from tests.c2_wheel_fixture import make_wheel
from tools import build_release_bundle as builder
from tools import candidate_artifact as candidate


class C2Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.wheel = make_wheel(self.root)
        self.output = self.root / 'out'

    def args(self, *extra):
        return builder.parser().parse_args([
            '--wheel', str(self.wheel), '--publisher', 'orbitfabric', '--name',
            'openobsw-opensvf', '--output-dir', str(self.output), *extra])

    def reject(self, *extra):
        with self.assertRaises((ValueError, KeyError, zipfile.BadZipFile, OSError)):
            builder.build(self.args(*extra))
        self.assertFalse(self.output.exists())

    def test_real_structure_positive(self):
        builder.build(self.args())
        descriptor = json.loads((self.output / 'adapter-release.json').read_text())
        sha = hashlib.sha256(self.wheel.read_bytes()).hexdigest()
        self.assertEqual(descriptor['artifacts'][0]['sha256'], sha)
        self.assertEqual(len(list(self.output.iterdir())), 3)

    def test_release_only_empty_existing(self):
        self.output.mkdir()
        builder.build(self.args('--release-only'))
        self.assertEqual({p.name for p in self.output.iterdir()},
                         {'adapter-release.json', 'SHA256SUMS'})

    def test_fake(self):
        self.wheel.write_bytes(b'not a wheel')
        self.reject()

    def test_wrong_version(self):
        self.reject('--release-version', '9.9.9')

    def test_wrong_type(self):
        self.reject('--artifact-type', 'unknown')

    def test_wrong_digest(self):
        self.reject('--expected-wheel-sha256', '0' * 64)

    def test_wrong_filename(self):
        target = self.root / 'other-1.0-py3-none-any.whl'
        self.wheel.rename(target)
        self.wheel = target
        self.reject()

    def test_wrong_metadata(self):
        self.wheel = make_wheel(self.root, lambda e, i: e.update({
            i + 'METADATA': b'Name: other\nVersion: 0.1.2.dev0\n'}))
        self.reject()

    def test_changed_dependency_metadata(self):
        self.wheel = make_wheel(self.root, lambda e, i: e.update({
            i + 'METADATA': e[i + 'METADATA'] + b'Requires-Dist: unexpected>=1\n'}))
        self.reject()

    def test_duplicate_metadata(self):
        self.wheel = make_wheel(self.root, lambda e, i: e.update({
            'other.dist-info/METADATA': b'Name: other\n'}))
        self.reject()

    def test_duplicate_member(self):
        with warnings.catch_warnings(), zipfile.ZipFile(self.wheel, 'a') as z:
            warnings.simplefilter('ignore')
            z.writestr(z.namelist()[0], b'other')
        self.reject()

    def test_unsafe_member(self):
        self.wheel = make_wheel(self.root, lambda e, i: e.update({'../bad': b'x'}))
        self.reject()

    def test_wrong_entrypoint(self):
        self.wheel = make_wheel(self.root, lambda e, i: e.update({
            i + 'entry_points.txt': b'[console_scripts]\nwrong = other:main\n'}))
        self.reject()

    def test_unexpected_top_level(self):
        self.wheel = make_wheel(self.root, lambda e, i: e.update({'evil.py': b'x'}))
        self.reject()

    def test_wrong_record(self):
        with zipfile.ZipFile(self.wheel, 'a') as z:
            z.writestr('extra', b'x')
        self.reject()

    def test_bad_record_digest(self):
        with zipfile.ZipFile(self.wheel) as z:
            entries = {n: z.read(n) for n in z.namelist()}
        record = next(n for n in entries if n.endswith('/RECORD'))
        entries[record] = entries[record].replace(b'sha256=', b'sha256=X', 1)
        with zipfile.ZipFile(self.wheel, 'w') as z:
            for n, data in entries.items():
                z.writestr(n, data)
        self.reject()

    def test_manifest_mismatch(self):
        manifest = self.root / 'integration_package.json'
        manifest.write_text('{}')
        self.reject('--manifest', str(manifest))

    def test_zero_and_multiple_candidates(self):
        with self.assertRaises(ValueError):
            candidate.select(self.root / 'missing')
        shutil.copyfile(self.wheel, self.root / 'other.whl')
        with self.assertRaises(ValueError):
            candidate.select(self.root)

    def test_handoff(self):
        sha = hashlib.sha256(self.wheel.read_bytes()).hexdigest()
        self.assertEqual(candidate.select(self.root, expected=sha), self.wheel)
        with self.assertRaises(ValueError):
            candidate.select(self.root, expected='0' * 64)

    def test_reuse_both_modes(self):
        for first, second in [((), ('--release-only',)), (('--release-only',), ())]:
            builder.build(self.args(*first))
            before = {p.name: p.read_bytes() for p in self.output.iterdir()}
            with self.assertRaisesRegex(ValueError, 'absent or empty'):
                builder.build(self.args(*second))
            self.assertEqual(before, {p.name: p.read_bytes() for p in self.output.iterdir()})
            shutil.rmtree(self.output)

    def test_sentinel(self):
        self.output.mkdir()
        sentinel = self.output / 'unrelated'
        sentinel.write_bytes(b'keep')
        with self.assertRaisesRegex(ValueError, 'absent or empty'):
            builder.build(self.args())
        self.assertEqual(sentinel.read_bytes(), b'keep')
        self.assertEqual(list(self.output.iterdir()), [sentinel])

    def test_overlap(self):
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            builder.build(self.args('--output-dir', str(self.root)))

    def test_write_failure(self):
        with patch.object(builder, 'write_sha256_summary', side_effect=OSError('injected')):
            self.reject()
        self.assertFalse(list(self.root.glob('.release-stage-*')))

    def test_late_wheel_mutation(self):
        original = builder.write_sha256_summary

        def mutate(*args):
            original(*args)
            self.wheel.write_bytes(b'changed')

        with patch.object(builder, 'write_sha256_summary', side_effect=mutate):
            self.reject()
        self.assertFalse(list(self.root.glob('.release-stage-*')))

    def test_symlink_output(self):
        other = self.root / 'other'
        other.mkdir()
        self.output.symlink_to(other, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'Symlink'):
            builder.build(self.args())
        self.assertEqual(list(other.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
