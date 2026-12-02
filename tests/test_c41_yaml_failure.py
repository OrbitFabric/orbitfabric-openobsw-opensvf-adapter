"""R3-03 parser regression and historical failure-transport fixtures."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orbitfabric_openobsw_opensvf_adapter.adapter import cli
from orbitfabric_openobsw_opensvf_adapter.adapter.io import load_yaml
from orbitfabric_openobsw_opensvf_adapter.adapter.model import AdapterFailure
from orbitfabric_openobsw_opensvf_adapter.adapter.native_source import yaml_mapping

INVALID = {
    'complex-sequence': ('bindings:\n  ? [a, b]\n  : value\n', 'not hashable'),
    'complex-mapping': ('bindings:\n  ? {a: b}\n  : value\n', 'not hashable'),
    'nested-complex': ('bindings:\n  - source:\n      ? [a, b]\n      : value\n', 'not hashable'),
    'duplicate': ('kind: a\nkind: b\n', 'Duplicate YAML mapping key'),
    'nested-duplicate': ('bindings:\n  source: a\n  source: b\n', 'Duplicate YAML mapping key'),
    'nonmapping': ('[a, b]\n', 'Expected YAML mapping document'),
    'malformed': ('bindings: [\n', 'Cannot parse Projection Profile'),
}


class HistoricalYamlTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.profile = self.root / 'profile.yaml'
        self.inputs = self.root / 'inputs'
        self.inputs.mkdir()
        self.core = self.inputs / 'manifest.json'
        self.core.write_text('{}')
        self.scenario = self.inputs / 'scenario.yaml'
        self.scenario.write_text('{}')
        patch = mock.patch.dict('os.environ', {'OPENOBSW_ROOT': '', 'OPENSVF_ROOT': ''})
        patch.start()
        self.addCleanup(patch.stop)

    def check_loader(self, case):
        data, diagnostic = INVALID[case]
        self.profile.write_text(data)
        with self.assertRaises(AdapterFailure) as caught:
            load_yaml(self.profile)
        self.assertEqual(caught.exception.code, 'OFI-PROFILE-DOCUMENT-001')
        self.assertEqual(caught.exception.phase, 'profile_schema')
        self.assertIn(diagnostic, caught.exception.message)

    def test_sequence_key(self):
        self.check_loader('complex-sequence')

    def test_mapping_key(self):
        self.check_loader('complex-mapping')

    def test_nested_key(self):
        self.check_loader('nested-complex')

    def test_duplicate(self):
        self.check_loader('duplicate')

    def test_nested_duplicate(self):
        self.check_loader('nested-duplicate')

    def test_nonmapping(self):
        self.check_loader('nonmapping')

    def test_malformed(self):
        self.check_loader('malformed')

    def test_valid_document_unchanged(self):
        self.profile.write_text('bindings:\n  - source: a\n    target: b\nmode: 1\n')
        self.assertEqual(load_yaml(self.profile), {
            'bindings': [{'source': 'a', 'target': 'b'}], 'mode': 1,
        })

    def test_native_loader_still_rejects_complex_keys(self):
        for case in ('complex-sequence', 'complex-mapping', 'nested-complex'):
            with self.subTest(case=case):
                with self.assertRaisesRegex(ValueError, 'not hashable'):
                    yaml_mapping(INVALID[case][0].encode(), 'fixture')

    def test_historical_transport(self):
        # Only the preceding Core input loader is substituted here; the CLI,
        # profile loader, output reset and failure publication are real.
        for operation in (cli.PROJECT_OPERATION, cli.VERIFICATION_OPERATION):
            for case, (data, diagnostic) in INVALID.items():
                for rerun in (False, True):
                    with self.subTest(operation=operation, case=case, rerun=rerun):
                        output = self.root / f'{operation}-{case}-{rerun}'
                        output.mkdir()
                        sentinel = output / 'sentinel.txt'
                        sentinel.write_bytes(b'preserve')
                        result = output / 'integration_result.json'
                        if rerun:
                            result.write_text(json.dumps({
                                'operation': {'id': operation}, 'result': 'succeeded',
                            }))
                            relative = (
                                'flight_software/mission_contract.h'
                                if operation == cli.PROJECT_OPERATION
                                else 'verification_projection/verification_projection_plan.json'
                            )
                            prior_artifact = output / relative
                            prior_artifact.parent.mkdir()
                            prior_artifact.write_text('old artifact')
                        self.profile.write_text(data)
                        args = ['run', '--operation', operation,
                                '--input-set-manifest', str(self.core),
                                '--profile', str(self.profile), '--output-dir', str(output)]
                        if operation == cli.VERIFICATION_OPERATION:
                            args += ['--operation-input', 'scenario', str(self.scenario)]
                        with mock.patch(
                            'orbitfabric_openobsw_opensvf_adapter.adapter.preflight.'
                            'load_core_input_set', return_value=object(),
                        ):
                            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                                self.assertEqual(cli.main(args), 1)
                        self.assertNotIn('Traceback', stderr.getvalue())
                        payload = json.loads(result.read_bytes())
                        self.assertEqual(payload['result'], 'failed')
                        self.assertEqual(payload['operation'], {'id': operation})
                        self.assertEqual(payload['diagnostics'][0]['code'],
                                         'OFI-PROFILE-DOCUMENT-001')
                        self.assertIn(diagnostic, payload['diagnostics'][0]['message'])
                        for key in ('artifacts', 'mappings', 'resolutions', 'evidence'):
                            self.assertEqual(payload[key], [])
                        self.assertEqual(sentinel.read_bytes(), b'preserve')
                        self.assertEqual({p for p in output.rglob('*') if p.is_file()},
                                         {sentinel, result})


if __name__ == '__main__':
    unittest.main()
