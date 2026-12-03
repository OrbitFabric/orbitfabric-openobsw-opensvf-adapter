"""Real pinned Manager dispatch with fixture child and verification; no native execution."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from orbitfabric.adapter_manager.manager import AdapterManager
from orbitfabric.adapter_manager.models import InstalledAdapterRecord

from guarded_execution import BIND, OP, PKG, RESULT, GuardRejected, execute_guarded, sha

BASE = Path(os.environ['R108C32D_BASELINE']).resolve()


def load(p):
    return json.loads(p.read_bytes())


def dump(p, obj):
    p.write_text(json.dumps(obj, indent=2, sort_keys=True) + '\n')


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.attempts = self.root / 'attempts'
        self.attempts.mkdir()
        self.out = self.attempts / 'attempt'
        self.manager = AdapterManager(self.root / 'state')
        original = load(BASE / 'release-proof/remove.json')
        self.instance = original['instance_id']
        install = self.root / 'state/instances' / self.instance
        self.package = install / 'site-packages' / PKG
        self.package.mkdir(parents=True)
        self.wheel = next((BASE / 'bundle').glob('*.whl'))
        with zipfile.ZipFile(self.wheel) as z:
            for name in z.namelist():
                if name.startswith(PKG + '/') and not name.endswith('/'):
                    p = self.package / name.removeprefix(PKG + '/')
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(z.read(name))
        launcher = install / 'launcher'
        launcher.write_text('fixture launcher')
        descriptor = install / 'release_descriptor.json'
        shutil.copyfile(BASE / 'release-proof/adapter-release.json', descriptor)
        original.update(install_root=str(install), manifest_path=str(self.package / 'integration_package.json'),
                        release_descriptor_path=str(descriptor), execution_argv_prefix=[str(launcher)])
        self.record = InstalledAdapterRecord.model_validate(original)
        self.manager.inventory.add(self.record)
        self.verify = patch.object(self.manager, '_verify_record', return_value=SimpleNamespace(passed=True))
        self.verify.start()
        self.addCleanup(self.verify.stop)
        self.native = {n: self.root / n for n in ('openobsw', 'opensvf')}
        for p in self.native.values():
            p.mkdir()
        data = self.native['openobsw'] / 'srdb/data'
        data.mkdir(parents=True)
        for role in ('parameters', 'hk_sets', 'events'):
            (data / (role + '.yaml')).write_text(role + ': []\n')
        env = dict(os.environ)
        env.pop('PYTHONPATH', None)
        env.pop('PYTHONHOME', None)
        env.update({n.upper() + '_ROOT': str(p) for n, p in self.native.items()})
        e = patch.dict(os.environ, env, clear=True)
        e.start()
        self.addCleanup(e.stop)
        # Use the exact frozen Core set and profile.
        with zipfile.ZipFile(next((BASE / 'oracle').glob('*.zip'))) as z:
            prefix = 'R108C31B_SEMANTIC_ORACLE/reference/g1/'
            for n in z.namelist():
                if n.startswith(prefix + 'core/') and not n.endswith('/'):
                    p = self.root / n.removeprefix(prefix)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(z.read(n))
            self.profile = self.root / 'profile.yaml'
            self.profile.write_bytes(z.read(prefix + 'profile-v03.yaml'))
        self.core = self.root / 'core/integration_input_manifest.json'
        self.binding = load(BASE / 'migration-proof/g1-installed' / BIND)
        self.result = load(BASE / 'migration-proof/g1-installed' / RESULT)
        self.binding['sources']['native_yaml_sha256'] = {
            p.stem: sha(p.read_bytes()) for p in data.iterdir()}
        self.rc = 0
        self.mode = 'success'
        self.mutate = None
        self.oracle_calls = 0
        self.child = patch('orbitfabric.adapter_manager.manager.subprocess.run', side_effect=self.child_run)
        self.mock_child = self.child.start()
        self.addCleanup(self.child.stop)

    def child_run(self, argv, **kwargs):
        out = Path(argv[argv.index('--output-dir') + 1])
        self.assertTrue(out.is_dir())
        self.assertEqual(list(out.iterdir()), [])
        b, r = copy.deepcopy(self.binding), copy.deepcopy(self.result)
        if self.mode == 'missing':
            pass
        elif self.mode == 'failed':
            shutil.copyfile(BASE / 'migration-proof/g1-legacy-rejected' / RESULT, out / RESULT)
        elif self.mode == 'other':
            shutil.copyfile(BASE / 'migration-proof/custody-cases/project' / RESULT, out / RESULT)
        else:
            if self.mutate:
                self.mutate(b, r)
            if self.mode != 'missing-artifact':
                dump(out / BIND, b)
                r['artifacts'][0]['sha256'] = sha((out / BIND).read_bytes())
            if self.mode == 'wrong-digest':
                r['artifacts'][0]['sha256'] = '0' * 64
            dump(out / RESULT, r)
            if self.mode == 'extra':
                (out / 'unrelated').write_text('extra')
            if self.mode == 'symlink':
                (out / BIND).rename(out / 'other')
                (out / BIND).symlink_to(out / 'other')
        return subprocess.CompletedProcess(argv, self.rc, '', '')

    def oracle(self, **kw):
        self.oracle_calls += 1
        return {'decision': 'SEMANTIC_ORACLE_PASS', 'wheel_sha256': kw['wheel_sha'],
                'profile_sha256': sha(kw['profile'].read_bytes()),
                'binding_sha256': sha((kw['output'] / BIND).read_bytes()),
                'result_sha256': sha((kw['output'] / RESULT).read_bytes())}

    def invoke(self, **kw):
        args = dict(workspace=self.attempts, output=self.out, core_manifest=self.core,
                    profile=self.profile, wheel=self.wheel, wheel_sha=self.record.artifact_sha256,
                    descriptor_sha=self.record.release_descriptor_sha256, semantic_oracle=self.oracle)
        args.update(kw)
        return execute_guarded(self.manager, self.instance, **args)

    def reject(self, stage, **kw):
        with self.assertRaises(GuardRejected) as cm:
            self.invoke(**kw)
        self.assertEqual(cm.exception.stage, stage, str(cm.exception))
        return cm.exception

    def test_fresh_identical_bytes_two_attempts(self):
        a = self.invoke()
        b = self.invoke(output=self.attempts / 'second')
        self.assertEqual(a['decision'], 'GUARDED_EXECUTION_PASS')
        self.assertEqual(a['binding_sha256'], b['binding_sha256'])
        self.assertEqual(a['result_sha256'], b['result_sha256'])
        self.assertEqual(self.mock_child.call_count, 2)

    def test_occupied_stale_success_and_sentinel(self):
        self.out.mkdir()
        dump(self.out / RESULT, self.result)
        dump(self.out / BIND, self.binding)
        (self.out / 'sentinel').write_text('keep')
        before = {p.name: p.read_bytes() for p in self.out.iterdir()}
        self.reject('PREFLIGHT')
        self.mock_child.assert_not_called()
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.out.iterdir()})

    def test_occupied_empty_or_file_or_sentinel(self):
        self.out.mkdir()
        self.reject('PREFLIGHT')
        (self.out / 'sentinel').write_text('keep')
        self.reject('PREFLIGHT')
        self.out = self.attempts / 'file'
        self.out.write_text('keep')
        self.reject('PREFLIGHT')
        self.mock_child.assert_not_called()

    def test_alias_and_missing_parent(self):
        self.out.symlink_to(self.native['openobsw'] / 'absent')
        self.reject('PREFLIGHT')
        self.reject('PREFLIGHT', output=self.attempts / 'missing/child')
        self.assertFalse((self.attempts / 'missing').exists())
        self.mock_child.assert_not_called()

    def test_protected_native_core_and_manager_state(self):
        for p in (*self.native.values(), self.core.parent, self.manager.state_root):
            with self.subTest(p=p):
                self.reject('PREFLIGHT', workspace=p, output=p / 'new')
                self.assertFalse((p / 'new').exists())
        self.mock_child.assert_not_called()

    def test_nested_prior_attempt(self):
        self.out.mkdir()
        dump(self.out / RESULT, self.result)
        self.reject('PREFLIGHT', workspace=self.out, output=self.out / 'child')
        self.mock_child.assert_not_called()

    def test_wrong_wheel_and_installed_bytes(self):
        self.reject('PREFLIGHT', wheel_sha='0' * 64)
        (self.package / 'adapter/native_source.py').write_text('altered')
        self.reject('PREFLIGHT')
        self.mock_child.assert_not_called()

    def test_nonzero_success(self):
        self.rc = 1
        self.assertIn('nonzero child exit', self.reject('RESULT').reason)
        self.assertEqual(self.oracle_calls, 0)

    def test_zero_missing_result(self):
        self.mode = 'missing'
        self.reject('TRANSPORT')
        self.assertEqual(self.oracle_calls, 0)

    def test_wrong_operation(self):
        self.mode = 'other'
        self.assertIn('result operation mismatch', self.reject('RESULT').reason)

    def test_zero_failed(self):
        self.mode = 'failed'
        self.reject('RESULT')

    def test_nonzero_failed(self):
        self.mode = 'failed'
        self.rc = 1
        self.reject('ADAPTER_FAILED')
        self.assertEqual(self.oracle_calls, 0)

    def test_missing_artifact(self):
        self.mode = 'missing-artifact'
        self.reject('RESULT')

    def test_wrong_digest(self):
        self.mode = 'wrong-digest'
        self.assertIn('artifact identity mismatch', self.reject('RESULT').reason)

    def test_extra_and_symlink(self):
        self.mode = 'extra'
        self.reject('RESULT')
        self.mode = 'symlink'
        self.reject('RESULT', output=self.attempts / 'second')

    def test_wrong_input(self):
        self.mutate = lambda b, r: r['inputs']['profile'].update(sha256='0' * 64)
        self.reject('RESULT')

    def test_rehashed_provenance(self):
        self.mutate = lambda b, r: b['sources'].update(core_manifest_sha256='0' * 64)
        self.assertIn('binding provenance mismatch', self.reject('RESULT').reason)

    def test_oracle_required(self):
        self.reject('PREFLIGHT', semantic_oracle=None)
        self.mock_child.assert_not_called()

    def test_oracle_rejection(self):
        self.reject('SEMANTIC', semantic_oracle=lambda **kw: {'decision': 'REJECT'})

    def test_oracle_wrong_receipt(self):
        def oracle(**kw):
            r = self.oracle(**kw)
            r['binding_sha256'] = '0' * 64
            return r
        self.reject('SEMANTIC', semantic_oracle=oracle)

    def test_late_output_mutation(self):
        def oracle(**kw):
            r = self.oracle(**kw)
            (kw['output'] / BIND).write_text('{}')
            return r
        self.reject('FINAL_INTEGRITY', semantic_oracle=oracle)

    def test_late_input_mutation(self):
        def oracle(**kw):
            r = self.oracle(**kw)
            self.profile.write_text('changed')
            return r
        self.reject('FINAL_INTEGRITY', semantic_oracle=oracle)

    def test_late_installed_mutation(self):
        def oracle(**kw):
            r = self.oracle(**kw)
            (self.package / 'adapter/native_source.py').write_text('changed')
            return r
        self.reject('FINAL_INTEGRITY', semantic_oracle=oracle)

    def test_wrong_manager_report(self):
        real_execute = self.manager.execute
        def changed(*a, **kw):
            r = real_execute(*a, **kw)
            r.operation = 'project'
            return r
        with patch.object(self.manager, 'execute', side_effect=changed):
            self.reject('RESULT')

    def test_wrong_report_path(self):
        real_execute = self.manager.execute
        def changed(*a, **kw):
            r = real_execute(*a, **kw)
            r.result_path = self.root / RESULT
            return r
        with patch.object(self.manager, 'execute', side_effect=changed):
            self.assertIn('result path mismatch', self.reject('RESULT').reason)

    def test_wrong_report_payload(self):
        real_execute = self.manager.execute
        def changed(*a, **kw):
            r = real_execute(*a, **kw)
            r.result['result'] = 'failed'
            return r
        with patch.object(self.manager, 'execute', side_effect=changed):
            self.assertIn('differs from result bytes', self.reject('RESULT').reason)

    def test_wrong_descriptor(self):
        self.reject('PREFLIGHT', descriptor_sha='0' * 64)
        self.mock_child.assert_not_called()

    def test_core_surface_drift(self):
        (self.core.parent / 'entity_index.json').write_text('{}')
        self.assertIn('Core surface digest mismatch', self.reject('PREFLIGHT').reason)
        self.mock_child.assert_not_called()

    def test_late_wheel_digest_rejected(self):
        copy_wheel = self.root / self.wheel.name
        shutil.copyfile(self.wheel, copy_wheel)
        def oracle(**kw):
            r = self.oracle(**kw)
            with kw['wheel'].open('ab') as stream:
                stream.write(b'changed')
            return r
        self.assertIn('wheel digest mismatch', self.reject('FINAL_INTEGRITY',
                      wheel=copy_wheel, semantic_oracle=oracle).reason)

    def test_attempt_acquisition_failure_no_dispatch(self):
        original = Path.mkdir
        def mkdir(path, *args, **kwargs):
            if path == self.out:
                raise PermissionError('fixture no write permission')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'mkdir', mkdir):
            self.reject('PREFLIGHT')
        self.mock_child.assert_not_called()
        self.assertFalse(self.out.exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
