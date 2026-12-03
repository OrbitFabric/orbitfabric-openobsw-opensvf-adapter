"""Experimental generic read-only existing-target binding for OpenOBSW SRDB.

The standalone helper is a source-laboratory path, not an Adapter Manager
invocation, compatibility release or spacecraft recovery policy. It consumes
validated OrbitFabric Core Integration Input Sets.

No hard-coded mission ID, target parameter/event names, numeric IDs, HK SIDs,
mode codes, severity or thresholds are used for individual bindings. A profile
asserts semantic equivalence, and the native pinned SRDB is verified against it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .core_input import load_core_input_set
from .model import AdapterFailure
from .native_source import CapturedFile, git_clean, git_head, read_tracked_file, yaml_mapping

KIND = "orbitfabric.openobsw_opensvf.existing_target_binding"
VERSION = "r1.08-candidate"
PROFILE_KIND = "orbitfabric.openobsw_opensvf.existing_target_binding_profile"
PROFILE_VERSION = "0.3-existing-target-candidate"
SCHEMA_PATH = (
    Path(__file__).resolve().parents[1] / "schemas/existing-target-profile-v0.3.schema.json"
)
INTEGRATION_ID = "orbitfabric-openobsw-opensvf"
TYPES = {
    "uint8": (1, 1, 8),
    "uint16": (2, 1, 16),
    "uint32": (4, 1, 32),
    "int8": (1, 2, 8),
    "int16": (2, 2, 16),
    "int32": (4, 2, 32),
    "float32": (4, 5, 1),
}
PUS_EVENT_SUBTYPES = {"INFO": 1, "LOW": 2, "MEDIUM": 3, "HIGH": 4}
SOURCE_SEVERITIES = {"info", "warning", "error", "critical"}
HEX_SHA = re.compile(r"^[0-9a-f]{40}$")
HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")


def need(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(f"R1-03 REJECTED: {message}")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_checkouts(obsw: Path, opensvf: Path, pins: dict[str, str]) -> None:
    for path, key in ((obsw, "openobsw_commit"), (opensvf, "opensvf_commit")):
        need(git_head(path) == pins[key], f"{key} source pin mismatch")
        git_clean(path)


def finite_number(value: Any, description: str) -> float:
    need(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value)),
        f"invalid finite number: {description}",
    )
    return float(value)


def equal_number(a: Any, b: Any, description: str) -> None:
    x, y = finite_number(a, description), finite_number(b, description)
    need(math.isclose(x, y, rel_tol=0.0, abs_tol=1e-8), f"{description} mismatch: {x} != {y}")


def exact_one(rows: list[dict[str, Any]], column: str, expected: Any, label: str) -> dict[str, Any]:
    hits = [x for x in rows if x.get(column) == expected]
    need(len(hits) == 1, f"{label}: expected exactly one {column}={expected!r}, found {len(hits)}")
    return hits[0]


def validate_profile(profile: dict[str, Any], schema: dict[str, Any]) -> None:
    Draft202012Validator.check_schema(schema)
    problems = sorted(Draft202012Validator(schema).iter_errors(profile), key=lambda x: str(x.path))
    need(not problems, f"profile schema: {problems[0].message if problems else ''}")
    need(
        profile["kind"] == PROFILE_KIND and profile["profile_version"] == PROFILE_VERSION,
        "profile kind/version",
    )
    need(profile["integration"]["id"] == INTEGRATION_ID, "integration authority")
    need(profile["intent"] == "read_only_existing_targets", "only read-only target reuse allowed")
    pins = profile["compatibility"]
    need(all(HEX_SHA.fullmatch(v) for v in pins.values()), "invalid source pin")
    sev = profile["severity_map"]
    need(
        set(sev) == SOURCE_SEVERITIES and set(sev.values()) <= set(PUS_EVENT_SUBTYPES),
        "invalid severity mapping",
    )
    ids: set[str] = set()
    sources: set[tuple[str, str]] = set()
    targets: set[tuple[str, int]] = set()
    for b in profile["bindings"]:
        ident = b["id"]
        src = (b["source"]["domain"], b["source"]["id"])
        target = (b["target"]["domain"], b["target"]["id"])
        need(ident not in ids, "duplicate binding id")
        need(src not in sources, "duplicate Core binding")
        need(target not in targets, "duplicate target binding")
        ids.add(ident)
        sources.add(src)
        targets.add(target)
        need(
            (src[0], target[0]) in (("telemetry", "parameter"), ("events", "event")),
            f"domain mismatch: {ident}",
        )
        k = b["verification"]["representation"]
        need(
            (src[0] == "events" and k == "event")
            or (src[0] == "telemetry" and k in {"scalar", "enum"}),
            f"representation mismatch: {ident}",
        )


def load_native(
    obsw: Path, commit: str,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    native: dict[str, list[dict[str, Any]]] = {}
    digests: dict[str, str] = {}
    for role in ("parameters", "hk_sets", "events"):
        captured = read_tracked_file(obsw, commit, f"srdb/data/{role}.yaml")
        document = yaml_mapping(captured.data, str(captured.path))
        need(
            isinstance(document, dict) and isinstance(document.get(role), list),
            f"native SRDB {role} invalid",
        )
        records = document[role]
        need(all(isinstance(x, dict) for x in records), f"invalid {role} row")
        for field in ("name", "id"):
            vals = [row.get(field) for row in records]
            need(len(vals) == len(set(vals)), f"duplicate native {role}.{field}")
        native[role] = records
        digests[role] = captured.sha256
    return native, digests


def native_type(record: dict[str, Any], name: str) -> tuple[str, int]:
    t = record.get("type")
    need(t in TYPES, f"unsupported native type: {name}: {t!r}")
    nbytes, ptc, pfc = TYPES[t]
    need(record.get("ptc") == ptc and record.get("pfc") == pfc, f"native PTC/PFC mismatch: {name}")
    return t, nbytes


def hk_observation(
    native: dict[str, list[dict[str, Any]]], param: dict[str, Any], sid: int
) -> dict[str, Any]:
    hk = exact_one(native["hk_sets"], "id", sid, "HK SID")
    members = hk.get("parameters")
    need(
        isinstance(members, list)
        and all(isinstance(s, str) for s in members)
        and len(members) == len(set(members)),
        "invalid HK members",
    )
    need(
        members.count(param["name"]) == 1,
        f"parameter {param['name']} not uniquely present in HK{sid}",
    )
    offset = 1  # native TM(3,25) application_data[0] is the HK set SID
    for member in members[: members.index(param["name"])]:
        _, width = native_type(exact_one(native["parameters"], "name", member, "parameter"), member)
        offset += width
    value_type, size = native_type(param, param["name"])
    return {
        "service": 3,
        "subservice": 25,
        "hk_sid": sid,
        "app_data_value_offset": offset,
        "width_bytes": size,
        "raw_type": value_type,
        "byte_order": "big",
    }


def check_scalar(
    core: dict[str, Any], native: dict[str, Any], spec: dict[str, Any], ident: str
) -> dict[str, Any]:
    typ, _ = native_type(native, ident)
    need(core.get("type") == typ, f"{ident} Core/native scalar type mismatch")
    source_unit = spec["source_unit"]
    target_unit = spec["target_unit"]
    need(
        core.get("unit") == source_unit and native.get("unit") == target_unit,
        f"{ident} unit mismatch",
    )
    conversion = spec.get("conversion")
    if conversion is None:
        need(source_unit == target_unit, f"{ident} unit conversion missing")
        need(not native.get("conversion"), f"{ident} native conversion unrepresented")
        slope, intercept = 1.0, 0.0
    else:
        need(conversion["type"] == "linear", f"{ident} unsupported conversion")
        native_conv = native.get("conversion")
        need(
            isinstance(native_conv, dict) and native_conv.get("type") == "linear",
            f"{ident} native conversion differs",
        )
        equal_number(native_conv.get("slope"), conversion["slope"], f"{ident} slope")
        equal_number(native_conv.get("offset"), conversion["offset"], f"{ident} offset")
        slope, intercept = float(conversion["slope"]), float(conversion["offset"])
        need(abs(slope) > 0.0, f"{ident} degenerate conversion")
    result: dict[str, Any] = {
        "source_unit": source_unit,
        "native_engineering_unit": target_unit,
        "native_engineering_slope": slope,
        "native_engineering_offset": intercept,
    }
    check = spec.get("limit_check")
    if check:
        ck = check["core_key"]
        nk = check["native_key"]
        need(
            ck in {"critical_high", "critical_low"} and nk in {"hard_high", "hard_low"},
            f"{ident} invalid limit pair",
        )
        need(
            (ck.endswith("high") and nk.endswith("high"))
            or (ck.endswith("low") and nk.endswith("low")),
            f"{ident} limit direction mismatch",
        )
        native_limit = native.get("limits", {}).get(nk)
        raw_limit = core.get("limits", {}).get(ck)
        equal_number(
            finite_number(raw_limit, f"{ident} Core limit") * slope + intercept,
            native_limit,
            f"{ident} native engineering limit",
        )
        result["limit_binding"] = {
            "core_key": ck,
            "native_key": nk,
            "raw": raw_limit,
            "native_engineering": native_limit,
        }
    fault = spec.get("fault_check")
    if fault:
        need(check is not None, f"{ident} fault check requires limit check")
        # Generic cross-entity constraint. No hardcoded thermal fault or mode.
        need(
            fault["operator"] == (">" if check["core_key"] == "critical_high" else "<"),
            f"{ident} fault operator inconsistent with critical limit",
        )
        result["fault_check"] = fault
    return result


def check_enum(
    core: dict[str, Any], native: dict[str, Any], spec: dict[str, Any], ident: str
) -> dict[str, Any]:
    need(core.get("type") == "enum", f"{ident} Core is not enum")
    native_t, _ = native_type(native, ident)
    need(
        native_t in {"uint8", "uint16", "uint32", "int8", "int16", "int32"},
        f"{ident} native enum encoding not integral",
    )
    labels = core.get("enum")
    need(
        isinstance(labels, list)
        and all(isinstance(s, str) for s in labels)
        and len(labels) == len(set(labels)),
        f"{ident} invalid Core enum",
    )
    enum_map = spec["enum_map"]
    need(set(enum_map) == set(labels), f"{ident} Core enum not fully mapped")
    rows = native.get("enumeration")
    need(
        isinstance(rows, list) and len(rows) == len({x.get("label") for x in rows}),
        f"{ident} invalid native enum",
    )
    native_enum = {r["label"]: r["value"] for r in rows}
    for label, code in enum_map.items():
        need(native_enum.get(label) == code, f"{ident} native enum code mismatch: {label}")
    need(len(set(enum_map.values())) == len(enum_map), f"{ident} duplicate enum values")
    return {"core_enum_to_native": enum_map}


def check_event(
    core: dict[str, Any],
    native: dict[str, Any],
    spec: dict[str, Any],
    sev_map: dict[str, str],
    ident: str,
) -> dict[str, Any]:
    severity = core.get("severity")
    need(
        severity in SOURCE_SEVERITIES and sev_map[severity] == native.get("severity"),
        f"{ident} Core/native severity mismatch",
    )
    need(native.get("safe_trigger") is spec["safe_trigger"], f"{ident} safe_trigger mismatch")
    aux = native.get("auxiliary_data") or []
    need(
        isinstance(aux, list) and all(isinstance(row, dict) for row in aux),
        f"{ident} invalid native event auxiliary data",
    )
    need(
        [row.get("type") for row in aux] == spec["aux_types"],
        f"{ident} event auxiliary types mismatch",
    )
    return {
        "service": 5,
        "subservice": PUS_EVENT_SUBTYPES[native["severity"]],
        "event_id": native["id"],
        "severity": native["severity"],
        "safe_trigger": native["safe_trigger"],
        "event_aux_types": spec["aux_types"],
    }


def resolve_bindings(
    core: Any,
    native: dict[str, list[dict[str, Any]]],
    profile: dict[str, Any],
    schema: dict[str, Any],
) -> list[dict[str, Any]]:
    validate_profile(profile, schema)
    result: list[dict[str, Any]] = []
    for b in sorted(profile["bindings"], key=lambda x: x["id"]):
        ref = b["source"]
        target = b["target"]
        semantic = core.semantic_object(ref["domain"], ref["id"])
        if target["domain"] == "parameter":
            record = exact_one(native["parameters"], "name", target["name"], "parameter")
            need(record["id"] == target["id"], f"{b['id']} parameter ID drift")
            value = (
                check_scalar(semantic, record, b["verification"], b["id"])
                if b["verification"]["representation"] == "scalar"
                else check_enum(semantic, record, b["verification"], b["id"])
            )
            value = {**hk_observation(native, record, target["hk_sid"]), **value}
        else:
            record = exact_one(native["events"], "name", target["name"], "event")
            need(record["id"] == target["id"], f"{b['id']} event ID drift")
            value = check_event(
                semantic, record, b["verification"], profile["severity_map"], b["id"]
            )
        result.append(
            {
                "binding_id": b["id"],
                "source": ref,
                "target": target,
                "disposition": "reuse_existing_read_only",
                "observation": value,
            }
        )
    # Source-to-source cross references in the mission model are inspected
    # only when explicitly asserted in a profile, never invented by adapter.
    for b in profile["bindings"]:
        assertion = b["verification"].get("fault_check")
        if assertion:
            fault = core.semantic_object("faults", assertion["id"])
            cond = fault.get("condition")
            need(
                isinstance(cond, dict) and cond.get("telemetry") == b["source"]["id"],
                f"{b['id']} fault telemetry mismatch",
            )
            need(
                cond.get("operator") == assertion["operator"], f"{b['id']} fault operator mismatch"
            )
            critical = core.semantic_object("telemetry", b["source"]["id"])["limits"][
                b["verification"]["limit_check"]["core_key"]
            ]
            equal_number(cond.get("value"), critical, f"{b['id']} fault threshold")
            if "emits_event" in assertion:
                need(
                    assertion["emits_event"] in fault.get("emits", []),
                    f"{b['id']} fault event emission mismatch",
                )
    return result


@dataclass(frozen=True)
class ProfileSnapshot:
    document: dict[str, Any]
    schema: dict[str, Any]
    profile_file: CapturedFile
    schema_file: CapturedFile

    def verify_unchanged(self) -> None:
        self.profile_file.verify_unchanged()
        self.schema_file.verify_unchanged()


def load_profile(
    path: Path, schema_path: Path, *, standalone: bool = False,
) -> ProfileSnapshot:
    schema_file = CapturedFile.read(schema_path)
    if standalone:
        need(schema_file.data == SCHEMA_PATH.read_bytes(), "unsupported standalone schema")
    profile_file = CapturedFile.read(path)
    document = yaml_mapping(profile_file.data, str(path))
    schema = json.loads(schema_file.data.decode("utf-8"))
    need(isinstance(schema, dict), "invalid profile/schema")
    try:
        validate_profile(document, schema)
    except SchemaError as exc:
        raise ValueError(f"Invalid binding profile schema: {exc.message}") from exc
    return ProfileSnapshot(document, schema, profile_file, schema_file)


def verify_native_inputs(
    obsw: Path, opensvf: Path, pins: dict[str, str], digests: dict[str, str],
) -> None:
    verify_checkouts(obsw, opensvf, pins)
    for role in ("parameters", "hk_sets", "events"):
        captured = read_tracked_file(obsw, pins["openobsw_commit"], f"srdb/data/{role}.yaml")
        need(captured.sha256 == digests[role], f"native SRDB changed after acquisition: {role}")


def expected_manifest(
    core_manifest: Path,
    profile_path: Path,
    obsw: Path,
    opensvf: Path,
    schema_path: Path,
    adapter_source: Path,
) -> dict[str, Any]:
    snapshot = load_profile(profile_path, schema_path, standalone=True)
    profile, schema = snapshot.document, snapshot.schema
    pins = profile["compatibility"]
    adapter_source = adapter_source.resolve()
    need(
        Path(__file__).resolve().is_relative_to(adapter_source),
        "candidate module is not installed inside the selected adapter checkout",
    )
    verify_checkouts(obsw, opensvf, pins)
    core = load_core_input_set(core_manifest)
    need(core.manifest.get("lint_result") == "passed", "Core lint must PASS without warnings")
    native, native_digests = load_native(obsw, pins["openobsw_commit"])
    bindings = resolve_bindings(core, native, profile, schema)
    verify_native_inputs(obsw, opensvf, pins, native_digests)
    snapshot.verify_unchanged()
    core.verify_unchanged()
    return {
        "kind": KIND,
        "version": VERSION,
        "result": "candidate_mapping_resolved",
        "no_new_allocations": True,
        "mission": core.mission,
        "profile": {"id": profile["profile"]["id"], "version": profile["profile"]["version"]},
        "sources": {
            "openobsw_commit": pins["openobsw_commit"],
            "opensvf_commit": pins["opensvf_commit"],
            "adapter_candidate_module_sha256": sha256(Path(__file__)),
            "core_manifest_sha256": core.manifest_sha256,
            "core_input_set_sha256": core.sha256,
            "profile_sha256": snapshot.profile_file.sha256,
            "profile_schema_sha256": snapshot.schema_file.sha256,
            "native_yaml_sha256": native_digests,
        },
        "bindings": bindings,
        "scope": {
            "adapter_mode": "isolated source candidate (not Adapter Manager operation)",
            "semantic_contract": "profile asserted, native SRDB verified, exact source pins",
            "runtime": "no spacecraft commands, no target mutation, not evidence custody",
            "limits": "openobsw host-SIL interpretation requires independent runtime proof",
        },
    }


def compare_manifest(candidate: Any, expected: dict[str, Any]) -> None:
    need(
        isinstance(candidate, dict) and candidate == expected,
        "binding manifest missing/altered/inconsistent with Core, profile or SRDB",
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--core-manifest", type=Path, required=True)
    p.add_argument("--profile", type=Path, required=True)
    p.add_argument("--openobsw", type=Path, required=True)
    p.add_argument("--opensvf", type=Path, required=True)
    p.add_argument("--schema", type=Path, required=True)
    p.add_argument(
        "--adapter-source",
        required=True,
        type=Path,
        help="candidate adapter source root containing the executing resolver",
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--verify", type=Path)
    a = p.parse_args()
    try:
        expected = expected_manifest(
            a.core_manifest.resolve(),
            a.profile.resolve(),
            a.openobsw.resolve(),
            a.opensvf.resolve(),
            a.schema.resolve(),
            a.adapter_source.resolve(),
        )
        if a.verify is not None:
            compare_manifest(json.loads(a.verify.read_text(encoding="utf-8")), expected)
            print(
                f"R1-03 BINDING ADMISSION: PASS ("
                f"{len(expected['bindings'])} reusable read-only targets; "
                f"mission={expected['mission']['id']})"
            )
        else:
            out = a.output.resolve()
            need(not out.exists(), f"refusing to overwrite: {out}")
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(expected, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            print(f"R1-03 BINDING CANDIDATE: WROTE {out} (NOT ADAPTER MANAGER QUALIFIED)")
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        OSError,
        AdapterFailure,
        subprocess.CalledProcessError,
        json.JSONDecodeError,
    ) as exc:
        print(f"R1-03 BLOCKED: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
