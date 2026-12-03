"""C3.2A entrypoint custody tests; success/write faults use controlled fixtures."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orbitfabric_openobsw_opensvf_adapter.adapter import cli
from orbitfabric_openobsw_opensvf_adapter.adapter import output_custody as custody
from orbitfabric_openobsw_opensvf_adapter.adapter.model import AdapterFailure


class CustodyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        self.manifest = self.inputs / "manifest.json"
        self.manifest.write_text('{}')
        self.profile = self.root / "profile.yaml"
        self.profile.write_text('{}')
        self.obsw = self.root / "obsw"
        self.svf = self.root / "svf"
        self.obsw.mkdir()
        self.svf.mkdir()
        self.out = self.root / "out"
        env = mock.patch.dict('os.environ', {
            'OPENOBSW_ROOT': str(self.obsw), 'OPENSVF_ROOT': str(self.svf),
        })
        env.start()
        self.addCleanup(env.stop)

    def invoke(self, out=None, operation=cli.BINDING_OPERATION, extra=()):
        args = ['run', '--operation', operation,
                '--input-set-manifest', str(self.manifest), '--profile', str(self.profile),
                '--output-dir', str(self.out if out is None else out), *extra]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli.main(args)

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes()
                for p in self.root.rglob('*') if p.is_file() and not p.is_symlink()}

    def result(self):
        return json.loads((self.out / custody.RESULT).read_bytes())

    def assert_refused(self, out=None, operation=cli.BINDING_OPERATION, extra=()):
        before = self.snapshot()
        with mock.patch.object(cli, 'run_existing_target_bindings') as runner:
            self.assertEqual(self.invoke(out, operation, extra), 1)
            runner.assert_not_called()
        self.assertEqual(before, self.snapshot())

    def occupy(self, name, content=b'previous\n'):
        self.out.mkdir(exist_ok=True)
        (self.out / name).write_bytes(content)

    def test_sentinel_only(self):
        self.occupy('sentinel')
        self.assert_refused()

    def test_old_result_and_binding_preserved(self):
        self.occupy(custody.RESULT, b'{"result":"succeeded"}')
        self.occupy(custody.ARTIFACT)
        self.occupy('sentinel')
        self.assert_refused()

    def test_old_result_only(self):
        self.occupy(custody.RESULT)
        self.assert_refused()

    def test_invalid_operation_input_occupied(self):
        self.occupy(custody.RESULT)
        self.assert_refused(extra=('--operation-input', 'unexpected', str(self.profile)))

    def test_historical_to_binding(self):
        self.occupy(custody.RESULT, b'{"operation":{"id":"project"}}')
        self.assert_refused()

    def test_binding_to_historical(self):
        self.occupy(custody.RESULT, b'{"operation":{"id":"existing_target_bindings"}}')
        self.occupy(custody.ARTIFACT)
        for op in (cli.PROJECT_OPERATION, cli.VERIFICATION_OPERATION):
            self.assert_refused(operation=op)

    def test_failed_binding_marker_to_historical(self):
        self.occupy(custody.RESULT, b'{"operation":{"id":"existing_target_bindings"}}')
        self.assert_refused(operation=cli.PROJECT_OPERATION)

    def test_output_file(self):
        self.out.write_bytes(b'protected')
        self.assert_refused()

    def test_output_alias(self):
        self.out.symlink_to(self.obsw, target_is_directory=True)
        self.assert_refused()
        self.assert_refused(self.out / 'new' / 'nested')
        self.assertFalse((self.obsw / 'new').exists())

    def test_both_native_roots(self):
        for native in (self.obsw, self.svf):
            self.assert_refused(native / 'new' / 'nested')
            self.assertFalse((native / 'new').exists())

    def test_protected_inputs_both_directions(self):
        for path in (self.inputs / 'new', self.inputs, self.root, self.profile):
            self.assert_refused(path)
        self.assertFalse((self.inputs / 'new').exists())

    def test_fresh_invalid_actual_operation(self):
        self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.result()['result'], 'failed')
        self.assertEqual(self.result()['diagnostics'][0]['code'], 'OFI-INPUT-MANIFEST-001')
        self.assertEqual(set(self.out.iterdir()), {self.out / custody.RESULT})

    def test_empty_invalid_operation_input(self):
        self.out.mkdir()
        self.assertEqual(self.invoke(extra=('--operation-input', 'x', str(self.profile))), 1)
        self.assertEqual(self.result()['diagnostics'][0]['code'], 'OFI-OPINPUT-002')
        self.assertEqual(set(self.out.iterdir()), {self.out / custody.RESULT})

    @staticmethod
    def success(_manifest, _profile, stage):
        (stage / custody.ARTIFACT).write_bytes(b'fixture binding\n')
        return {'result': 'succeeded', 'operation': {'id': cli.BINDING_OPERATION},
                'artifacts': [{'id': 'binding.existing_native_targets',
                               'status': 'generated', 'path': custody.ARTIFACT.as_posix(),
                               'sha256': hashlib.sha256(b'fixture binding\n').hexdigest()}]}

    def test_publish_result_last(self):
        events = []
        def publish(stage, output, relative):
            events.append(relative)
            self.assertFalse((output / custody.RESULT).exists())
            custody.publish_file(stage, output, relative)
        with mock.patch.object(cli, 'run_existing_target_bindings', side_effect=self.success):
            with mock.patch.object(cli, 'publish_file', side_effect=publish):
                self.assertEqual(self.invoke(), 0)
        self.assertEqual(events, [custody.ARTIFACT, custody.RESULT])
        self.assertEqual(set(self.out.iterdir()), {self.out / custody.ARTIFACT,
                                                   self.out / custody.RESULT})
        self.assert_refused()

    def test_partial_artifact_generation(self):
        def failure(_manifest, _profile, stage):
            (stage / custody.ARTIFACT).write_bytes(b'partial')
            raise AdapterFailure('OFI-TEST', 'execution', 'injected')
        with mock.patch.object(cli, 'run_existing_target_bindings', side_effect=failure):
            self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.result()['result'], 'failed')
        self.assertEqual(set(self.out.iterdir()), {self.out / custody.RESULT})

    def test_result_publication_failure(self):
        def publish(stage, output, relative):
            if relative == custody.RESULT and json.loads((stage / relative).read_bytes())[
                'result'
            ] == 'succeeded':
                raise OSError('injected success result publication fault')
            custody.publish_file(stage, output, relative)
        with mock.patch.object(cli, 'run_existing_target_bindings', side_effect=self.success):
            with mock.patch.object(cli, 'publish_file', side_effect=publish):
                self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.result()['result'], 'failed')
        self.assertEqual(set(self.out.iterdir()), {self.out / custody.RESULT})

    def test_unwritable_result_transport_failure(self):
        with mock.patch.object(cli, 'write_result', side_effect=OSError('injected')):
            self.assertEqual(self.invoke(), 1)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_historical_same_operation_rerun_preserves_sentinel(self):
        self.occupy(custody.RESULT, b'{"operation":{"id":"project"}}')
        self.occupy('sentinel')
        with mock.patch.object(cli, 'run_project', return_value={'result': 'succeeded'}) as run:
            self.assertEqual(self.invoke(operation=cli.PROJECT_OPERATION), 0)
            run.assert_called_once()
        self.assertEqual((self.out / 'sentinel').read_bytes(), b'previous\n')

    def test_staged_attempt_refused(self):
        self.out.mkdir()
        (self.out / custody.STAGE).mkdir()
        self.assert_refused()
        self.assertTrue((self.out / custody.STAGE).is_dir())

    def test_artifact_digest_mismatch(self):
        def mismatch(manifest, profile, stage):
            result = self.success(manifest, profile, stage)
            result['artifacts'][0]['sha256'] = '0' * 64
            return result
        with mock.patch.object(cli, 'run_existing_target_bindings', side_effect=mismatch):
            self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.result()['result'], 'failed')
        self.assertEqual(set(self.out.iterdir()), {self.out / custody.RESULT})

    def test_historical_verification_rerun(self):
        self.occupy(custody.RESULT, b'{"operation":{"id":"verification_projection"}}')
        self.occupy('sentinel')
        with mock.patch.object(cli, 'run_verification_projection',
                               return_value={'result': 'succeeded'}) as run:
            self.assertEqual(self.invoke(operation=cli.VERIFICATION_OPERATION,
                                         extra=('--operation-input', 'scenario',
                                                str(self.profile))), 0)
            run.assert_called_once()
        self.assertEqual((self.out / 'sentinel').read_bytes(), b'previous\n')

    def test_nested_attempt_refusal(self):
        self.occupy(custody.RESULT)
        self.assert_refused(self.out / 'new' / 'nested')
        self.assertFalse((self.out / 'new').exists())

    def test_cleanup_failure_revokes_success(self):
        with mock.patch.object(cli, 'run_existing_target_bindings', side_effect=self.success):
            with mock.patch.object(cli, 'discard_stage', side_effect=OSError('injected')):
                self.assertEqual(self.invoke(), 1)
        self.assertFalse((self.out / custody.RESULT).exists())
        self.assertFalse((self.out / custody.ARTIFACT).exists())
        self.assertTrue((self.out / custody.STAGE).is_dir())
        self.assert_refused()

    def test_unknown_content_in_historical_cleanup_tree_preserved(self):
        for operation, relative in (
            (cli.PROJECT_OPERATION, Path('obsw_srdb_contribution')),
            (cli.VERIFICATION_OPERATION, Path('verification_projection')),
        ):
            with self.subTest(operation=operation):
                out = self.root / operation
                (out / relative).mkdir(parents=True)
                (out / relative / 'unrelated.txt').write_bytes(b'preserve')
                self.assert_refused(out, operation=operation)
