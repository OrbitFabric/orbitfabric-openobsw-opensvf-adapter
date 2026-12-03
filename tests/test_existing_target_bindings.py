#!/usr/bin/env python3
"""Pure synthetic R1-04 tests; actual Core and pinned SRDB validated by --prepare."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from orbitfabric_openobsw_opensvf_adapter.adapter import existing_target_binding_v2 as mod

ROOT = Path(__file__).resolve().parent / "fixtures" / "existing_target_bindings"
SCHEMA = json.loads((ROOT / "docs/existing-target-profile.schema.json").read_text())
G1 = yaml.safe_load((ROOT / "profiles/g1-native-existing.yaml").read_text())
POWER = yaml.safe_load((ROOT / "profiles/power-native-existing.yaml").read_text())


class FakeCore:
    def __init__(self, mission: str):
        self.mission = {"id": mission, "model_version": "0.1.0"}
        if mission == "safe_thermal_evidence_demo":
            self.objects = {
                ("telemetry", "obc.temperature_raw"): {
                    "id": "obc.temperature_raw",
                    "type": "int16",
                    "unit": "raw_count",
                    "limits": {"critical_high": 1250},
                },
                ("telemetry", "obc.mode"): {
                    "id": "obc.mode",
                    "type": "enum",
                    "unit": "none",
                    "enum": ["NOMINAL", "SAFE"],
                },
                ("events", "obc.thermal_hard_limit"): {
                    "id": "obc.thermal_hard_limit",
                    "severity": "critical",
                },
                ("events", "obc.safe_entry"): {"id": "obc.safe_entry", "severity": "critical"},
                ("faults", "obc.thermal_high_fault"): {
                    "id": "obc.thermal_high_fault",
                    "condition": {
                        "telemetry": "obc.temperature_raw",
                        "operator": ">",
                        "value": 1250,
                    },
                    "emits": ["obc.thermal_hard_limit"],
                },
            }
        else:
            self.objects = {
                ("telemetry", "obc.bus_voltage_mv"): {
                    "id": "obc.bus_voltage_mv",
                    "type": "uint16",
                    "unit": "mV",
                    "limits": {"critical_low": 2800},
                },
                ("events", "obc.bus_voltage_low"): {
                    "id": "obc.bus_voltage_low",
                    "severity": "critical",
                },
                ("faults", "obc.low_voltage_fault"): {
                    "id": "obc.low_voltage_fault",
                    "condition": {
                        "telemetry": "obc.bus_voltage_mv",
                        "operator": "<",
                        "value": 2800,
                    },
                    "emits": ["obc.bus_voltage_low"],
                },
            }

    def semantic_object(self, domain: str, identifier: str) -> dict:
        return self.objects[(domain, identifier)]


def native_fixture() -> dict:
    return {
        "parameters": [
            {
                "id": 1,
                "name": "obc_temperature",
                "type": "int16",
                "ptc": 2,
                "pfc": 16,
                "unit": "degC",
                "conversion": {"type": "linear", "slope": 0.1, "offset": -40},
                "limits": {"hard_high": 85},
            },
            {
                "id": 2,
                "name": "obc_voltage_3v3",
                "type": "uint16",
                "ptc": 1,
                "pfc": 16,
                "unit": "mV",
                "limits": {"hard_low": 2800},
            },
            {
                "id": 3,
                "name": "obc_voltage_5v",
                "type": "uint16",
                "ptc": 1,
                "pfc": 16,
                "unit": "mV",
            },
            {"id": 4, "name": "obc_uptime", "type": "uint32", "ptc": 1, "pfc": 32, "unit": "s"},
            {
                "id": 0x4001,
                "name": "obc_mode",
                "type": "uint8",
                "ptc": 1,
                "pfc": 8,
                "enumeration": [
                    {"value": 0, "label": "STANDBY"},
                    {"value": 1, "label": "SAFE"},
                    {"value": 2, "label": "NOMINAL"},
                ],
            },
        ],
        "hk_sets": [
            {
                "id": 1,
                "name": "nominal_hk",
                "parameters": [
                    "obc_temperature",
                    "obc_voltage_3v3",
                    "obc_voltage_5v",
                    "obc_uptime",
                ],
            },
            {"id": 3, "name": "dhs_obc_hk", "parameters": ["obc_mode"]},
        ],
        "events": [
            {
                "id": 0x0051,
                "name": "temperature_hard_limit",
                "severity": "HIGH",
                "safe_trigger": True,
                "auxiliary_data": [{"name": "value", "type": "float32"}],
            },
            {"id": 0x0002, "name": "safe_mode_entry", "severity": "HIGH", "safe_trigger": False},
            {
                "id": 0x0020,
                "name": "power_fault_3v3",
                "severity": "HIGH",
                "safe_trigger": True,
                "auxiliary_data": [{"name": "value", "type": "float32"}],
            },
        ],
    }


class GenericBindingTests(unittest.TestCase):
    def setUp(self):
        self.g1 = copy.deepcopy(G1)
        self.power = copy.deepcopy(POWER)
        self.g1core = FakeCore("safe_thermal_evidence_demo")
        self.powercore = FakeCore("reference_power_monitor_demo")
        self.native = native_fixture()

    def run_g1(self):
        return mod.resolve_bindings(self.g1core, self.native, self.g1, SCHEMA)

    def run_power(self):
        return mod.resolve_bindings(self.powercore, self.native, self.power, SCHEMA)

    def test_old_profile_version_rejected(self):
        self.g1["profile_version"] = "0.2-existing-target-candidate"
        with self.assertRaises(ValueError):
            self.run_g1()

    def test_old_adapter_pin_rejected(self):
        self.g1["compatibility"]["adapter_commit"] = "e" * 40
        with self.assertRaises(ValueError):
            self.run_g1()

    def test_standalone_migration(self):
        self.g1core.manifest = {"lint_result": "passed"}
        self.g1core.sha256 = "f" * 64
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            inp = root / "input.json"
            inp.write_text("{}")
            self.g1core.manifest_sha256 = mod.sha256(inp)
            self.g1core.verify_unchanged = mock.Mock()
            profile = ROOT / "profiles/g1-native-existing.yaml"
            pins = self.g1["compatibility"]
            with (
                mock.patch.object(mod, "load_core_input_set", return_value=self.g1core),
                mock.patch.object(mod, "load_native", return_value=(self.native, {})),
                mock.patch.object(mod, "git_head", side_effect=[
                    pins["openobsw_commit"], pins["opensvf_commit"]
                ]) as head,
                mock.patch.object(mod, "git_clean"),
                mock.patch.object(mod, "verify_native_inputs"),
            ):
                value = mod.expected_manifest(
                    inp, profile, root / "obsw", root / "svf", mod.SCHEMA_PATH,
                    Path(mod.__file__).resolve().parents[3],
                )
                self.assertEqual(head.call_count, 2)
                self.assertEqual(value["version"], "r1.08-candidate")
                self.assertEqual(value["profile"]["version"], "0.2.0")
                self.assertNotIn("adapter_baseline_commit", value["sources"])
                self.assertEqual(value["sources"]["adapter_candidate_module_sha256"],
                                 mod.sha256(Path(mod.__file__)))
                self.assertEqual(value["bindings"], self.run_g1())

    def test_standalone_wrong_schema_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            schema = root / "schema.json"
            schema.write_text("{}")
            with self.assertRaisesRegex(ValueError, "unsupported standalone schema"):
                mod.expected_manifest(root, root, root, root, schema, root)

    def test_standalone_wrong_source_origin_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with self.assertRaisesRegex(ValueError, "selected adapter checkout"):
                mod.expected_manifest(
                    root, ROOT / "profiles/g1-native-existing.yaml", root, root,
                    mod.SCHEMA_PATH, root,
                )

    def test_two_different_missions_same_code(self):
        g1, power = self.run_g1(), self.run_power()
        self.assertEqual(len(g1), 4)
        self.assertEqual(len(power), 2)
        self.assertNotEqual(self.g1core.mission, self.powercore.mission)
        self.assertTrue(all(b["disposition"] == "reuse_existing_read_only" for b in g1 + power))

    def test_offset_is_derived_not_hardcoded(self):
        p = (
            self.run_power()[1]
            if self.run_power()[1]["source"]["domain"] == "telemetry"
            else self.run_power()[0]
        )
        self.assertEqual(p["observation"]["app_data_value_offset"], 3)
        self.assertEqual(p["observation"]["width_bytes"], 2)
        t = next(x for x in self.run_g1() if x["source"]["id"] == "obc.temperature_raw")
        self.assertEqual(t["observation"]["app_data_value_offset"], 1)

    def test_new_mission_can_use_different_binding_ids(self):
        self.power["bindings"][0]["id"] = "some.other.rail"
        self.assertEqual(len(self.run_power()), 2)

    def test_no_unknown_profile_field(self):
        self.g1["unexpected"] = 1
        with self.assertRaises(ValueError):
            self.run_g1()

    def test_duplicate_source_rejected(self):
        duplicate = copy.deepcopy(self.g1["bindings"][0])
        duplicate["id"] = "second"
        self.g1["bindings"].append(duplicate)
        with self.assertRaisesRegex(ValueError, "duplicate Core binding"):
            self.run_g1()

    def test_duplicate_target_rejected(self):
        dup = copy.deepcopy(self.g1["bindings"][0])
        dup["id"] = "second"
        dup["source"]["id"] = "other"
        self.g1["bindings"].append(dup)
        with self.assertRaisesRegex(ValueError, "duplicate target binding"):
            self.run_g1()

    def test_target_id_drift_rejected(self):
        self.power["bindings"][0]["target"]["id"] = 3
        with self.assertRaisesRegex(ValueError, "ID drift"):
            self.run_power()

    def test_native_type_drift_rejected(self):
        self.native["parameters"][0]["type"] = "uint16"
        with self.assertRaises(ValueError):
            self.run_g1()

    def test_native_conversion_drift_rejected(self):
        self.native["parameters"][0]["conversion"]["slope"] = 0.2
        with self.assertRaises(ValueError):
            self.run_g1()

    def test_native_threshold_drift_rejected(self):
        self.native["parameters"][1]["limits"]["hard_low"] = 2900
        with self.assertRaises(ValueError):
            self.run_power()

    def test_core_threshold_drift_rejected(self):
        self.g1core.objects[("telemetry", "obc.temperature_raw")]["limits"]["critical_high"] = 1200
        with self.assertRaises(ValueError):
            self.run_g1()

    def test_core_fault_threshold_drift_rejected(self):
        self.powercore.objects[("faults", "obc.low_voltage_fault")]["condition"]["value"] = 2700
        with self.assertRaises(ValueError):
            self.run_power()

    def test_core_event_severity_drift_rejected(self):
        self.g1core.objects[("events", "obc.safe_entry")]["severity"] = "info"
        with self.assertRaises(ValueError):
            self.run_g1()

    def test_native_mode_code_drift_rejected(self):
        self.native["parameters"][-1]["enumeration"][1]["value"] = 9
        with self.assertRaises(ValueError):
            self.run_g1()

    def test_native_event_aux_drift_rejected(self):
        self.native["events"][2]["auxiliary_data"][0]["type"] = "int16"
        with self.assertRaises(ValueError):
            self.run_power()

    def test_safe_trigger_drift_rejected(self):
        self.native["events"][0]["safe_trigger"] = False
        with self.assertRaises(ValueError):
            self.run_g1()

    def test_native_ptc_mismatch_rejected(self):
        self.native["parameters"][1]["ptc"] = 2
        with self.assertRaises(ValueError):
            self.run_power()

    def test_invalid_ref_domain_rejected(self):
        self.power["bindings"][0]["source"]["domain"] = "events"
        with self.assertRaises(ValueError):
            self.run_power()

    def test_unsupported_field_in_target_rejected(self):
        self.power["bindings"][0]["target"]["inject_fault"] = True
        with self.assertRaises(ValueError):
            self.run_power()

    def test_manifest_mutation_rejected(self):
        reference = {"bindings": self.run_g1(), "kind": mod.KIND}
        changed = copy.deepcopy(reference)
        changed["bindings"][0]["observation"]["event_id"] = 999
        with self.assertRaises(ValueError):
            mod.compare_manifest(changed, reference)

    def test_profile_source_pin_syntax_rejected(self):
        self.g1["compatibility"]["openobsw_commit"] = "abc"
        with self.assertRaises(ValueError):
            self.run_g1()

    def test_incomplete_event_mapping_rejected(self):
        self.power["severity_map"].pop("critical")
        with self.assertRaises(ValueError):
            self.run_power()

    def test_power_no_conversion_and_same_units(self):
        power = self.run_power()
        v = next(x for x in power if x["source"]["domain"] == "telemetry")
        self.assertEqual(v["observation"]["native_engineering_slope"], 1)
        self.assertEqual(v["observation"]["native_engineering_unit"], "mV")


if __name__ == "__main__":
    unittest.main(verbosity=2)
