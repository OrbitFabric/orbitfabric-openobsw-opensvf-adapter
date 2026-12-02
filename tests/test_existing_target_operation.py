#!/usr/bin/env python3
"""Synthetic R1-04 operation tests; Core conformance uses real Core on WSL."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orbitfabric_openobsw_opensvf_adapter.adapter import existing_target_bindings_operation as op

ROOT = Path(__file__).resolve().parent / "fixtures" / "existing_target_bindings"
MOD = Path(__file__).with_name("test_existing_target_bindings.py")
spec = importlib.util.spec_from_file_location("r104_generic_binding_fixtures", MOD)
assert spec and spec.loader
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class OperationTests(unittest.TestCase):
    def run_case(self, case: str, *, corrupt: str | None = None):
        profile = (
            ROOT
            / "profiles"
            / ("g1-native-existing.yaml" if case == "g1" else "power-native-existing.yaml")
        )
        mission_name = (
            "safe_thermal_evidence_demo" if case == "g1" else "reference_power_monitor_demo"
        )
        native = fixture.native_fixture()
        core = fixture.FakeCore(mission_name)
        core.manifest = {
            "kind": "orbitfabric.integration_input_set",
            "input_set_version": "0.1-candidate",
            "lint_result": "passed",
        }
        core.sha256 = "f" * 64
        if corrupt == "native_id":
            native["parameters"][0 if case == "g1" else 1]["id"] = 9999
        if corrupt == "core_limit":
            key = "obc.temperature_raw" if case == "g1" else "obc.bus_voltage_mv"
            limit = "critical_high" if case == "g1" else "critical_low"
            core.objects[("telemetry", key)]["limits"][limit] += 100
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "obsw").mkdir()
            (root / "svf").mkdir()
            inp = root / "input.json"
            inp.write_text('{"mock":"synthetic-only"}\n')
            core.manifest_sha256 = op.native.sha256(inp)
            core.verify_unchanged = mock.Mock()
            out = root / "result"
            with (
                mock.patch.object(op, "load_core_input_set", return_value=core),
                mock.patch.object(
                    op.native, "load_native", return_value=(native, {"parameters": "a" * 64})
                ),
                mock.patch.object(
                    op.native,
                    "git_head",
                    side_effect=[
                        "a4c56715cbf57e34d7812b71a4d5f32cf9285b18",
                        "9bf3f3a29696f695a6406080ad4436cb4a5154fc",
                    ],
                ),
                mock.patch.object(op.native, "git_clean"),
                mock.patch.object(op.native, "verify_native_inputs"),
                mock.patch.dict(
                    "os.environ",
                    {"OPENOBSW_ROOT": str(root / "obsw"), "OPENSVF_ROOT": str(root / "svf")},
                ),
            ):
                if corrupt:
                    with self.assertRaises(op.AdapterFailure):
                        op.run_existing_target_bindings(inp, profile, out)
                    self.assertFalse((out / op.ARTIFACT).exists())
                else:
                    result = op.run_existing_target_bindings(inp, profile, out)
                    manifest = json.loads((out / op.ARTIFACT).read_text())
                    self.assertEqual(len(result["mappings"]), 4 if case == "g1" else 2)
                    self.assertEqual(len(manifest["bindings"]), 4 if case == "g1" else 2)
                    self.assertEqual(result["result"], "succeeded")
                    self.assertEqual(result["operation"], {"id": "existing_target_bindings"})
                    self.assertEqual(result["inputs"]["operation_inputs"], [])
                    self.assertEqual(manifest["sources"]["core_input_set_sha256"], "f" * 64)
                    self.assertTrue(manifest["no_new_allocations"])
                    self.assertEqual(result["adapter"]["version"], "0.1.2.dev0")
                    self.assertEqual(manifest["version"], "r1.08-candidate")
                    self.assertEqual(manifest["profile"]["version"], "0.2.0")
                    self.assertNotIn("adapter_source_baseline_commit", manifest["sources"])
                    self.assertEqual(result["inputs"]["profile"]["profile_version"],
                                     "0.3-existing-target-candidate")
                    self.assertEqual(result["inputs"]["profile"]["version"], "0.2.0")
                    self.assertEqual(manifest["sources"]["adapter_operation_sha256"],
                                     op.native.sha256(Path(op.__file__)))
                    self.assertEqual(manifest["sources"]["adapter_resolver_sha256"],
                                     op.native.sha256(Path(op.native.__file__)))

    def test_g1_operation_success(self):
        self.run_case("g1")

    def test_power_operation_success(self):
        self.run_case("power")

    def test_native_id_drift_rejected(self):
        self.run_case("power", corrupt="native_id")

    def test_core_limit_drift_rejected(self):
        self.run_case("g1", corrupt="core_limit")


if __name__ == "__main__":
    unittest.main(verbosity=2)
