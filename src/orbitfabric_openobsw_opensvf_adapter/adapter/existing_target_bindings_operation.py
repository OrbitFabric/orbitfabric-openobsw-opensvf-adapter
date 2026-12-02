"""Experimental Core-conformant operation: bind existing OpenOBSW native resources.

This is a non-released v0.1.2.dev0 candidate. Requires explicit, pinned,
read-only native checkouts via OPENOBSW_ROOT and OPENSVF_ROOT. It must not be
confused with proof of native campaign execution or original wire-TM custody.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from . import existing_target_binding_v2 as native
from .artifact_support import artifact_record, write_json
from .core_input import load_core_input_set
from .model import ADAPTER_ID, ADAPTER_VERSION, INTEGRATION_ID, RESULT_VERSION, AdapterFailure

SCHEMA_PATH = native.SCHEMA_PATH
ARTIFACT = Path("existing_target_bindings.json")
OPERATION = "existing_target_bindings"


def _environment_checkout(key: str) -> Path:
    value = os.getenv(key, "").strip()
    if not value:
        raise ValueError(f"required native runtime source path not set: {key}")
    p = Path(value).expanduser().resolve()
    if not p.is_dir():
        raise ValueError(f"native source path is not a directory: {key}={p}")
    return p


def _run(manifest_path: Path, profile_path: Path, output_dir: Path) -> dict[str, Any]:
    # The source profile is distinct from the old additive-project Profile:
    # no misleading allocation/reuse conflation or fallback parser.
    profile_path = profile_path.resolve()
    core = load_core_input_set(manifest_path.resolve())
    if core.manifest.get("lint_result") != "passed":
        raise ValueError("Core lint must PASS without warnings for read-only native binding")
    snapshot = native.load_profile(profile_path, SCHEMA_PATH)
    profile, schema = snapshot.document, snapshot.schema
    pins = profile["compatibility"]
    obsw = _environment_checkout("OPENOBSW_ROOT")
    svf = _environment_checkout("OPENSVF_ROOT")
    native.verify_checkouts(obsw, svf, pins)
    srdb, srdb_digests = native.load_native(obsw, pins["openobsw_commit"])
    bindings = native.resolve_bindings(core, srdb, profile, schema)
    if not bindings:
        raise ValueError("profile must resolve at least one existing target")

    native.verify_native_inputs(obsw, svf, pins, srdb_digests)
    snapshot.verify_unchanged()
    core.verify_unchanged()
    payload = {
        "kind": native.KIND,
        "version": native.VERSION,
        "result": "existing_native_targets_resolved",
        "no_new_allocations": True,
        "mission": core.mission,
        "profile": {"id": profile["profile"]["id"], "version": profile["profile"]["version"]},
        "sources": {
            "adapter_candidate_version": ADAPTER_VERSION,
            "adapter_operation_sha256": native.sha256(Path(__file__)),
            "adapter_resolver_sha256": native.sha256(Path(native.__file__)),
            "core_manifest_sha256": core.manifest_sha256,
            "core_input_set_sha256": core.sha256,
            "profile_sha256": snapshot.profile_file.sha256,
            "profile_schema_sha256": snapshot.schema_file.sha256,
            "openobsw_commit": pins["openobsw_commit"],
            "opensvf_commit": pins["opensvf_commit"],
            "native_yaml_sha256": srdb_digests,
        },
        "bindings": bindings,
        "scope": {
            "target_operation": "read_only_existing_targets",
            "native_owner": "openobsw/native SRDB; openSVF owns simulation and PUS acquisition",
            "semantic_authority": "Core input set plus explicit reviewer-authored profile",
            "non_claims": [
                "not additive SRDB contribution",
                "not spacecraft recovery authorization",
                "not original wire telemetry custody",
                "not openSVF native campaign verification",
            ],
        },
    }
    if output_dir.exists() and any(output_dir.iterdir()):
        # Avoid stale/partial output being mistaken for fresh evidence.
        raise ValueError(f"operation output directory must be new or empty: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / ARTIFACT, payload)

    mapping_records = [
        {
            "id": f"mapping.{item['binding_id']}",
            "sources": [item["source"]],
            "profile_bindings": [item["binding_id"]],
            "targets": [
                {
                    "namespace": "obsw-srdb",
                    "kind": item["target"]["domain"],
                    "id": item["target"]["name"],
                }
            ],
        }
        for item in bindings
    ]
    return {
        "kind": "orbitfabric.integration_result",
        "result_version": RESULT_VERSION,
        "result": "succeeded",
        "integration": {"id": INTEGRATION_ID, "schema_version": "0.1-candidate"},
        "adapter": {"id": ADAPTER_ID, "version": ADAPTER_VERSION},
        "operation": {"id": OPERATION},
        "mission": {
            "status": "available",
            "id": core.mission["id"],
            "model_version": core.mission["model_version"],
            "reason": None,
        },
        "inputs": {
            "core_input_set": {
                "status": "available",
                "kind": core.manifest["kind"],
                "version": core.manifest["input_set_version"],
                "sha256": core.sha256,
                "reason": None,
            },
            "profile": {
                "status": "available",
                "kind": profile["kind"],
                "profile_version": profile["profile_version"],
                "id": profile["profile"]["id"],
                "version": profile["profile"]["version"],
                "sha256": snapshot.profile_file.sha256,
                "reason": None,
            },
            "operation_inputs": [],  # Core 0.2 permits only `scenario` role; do not invent one.
        },
        "capabilities": ["profile_validation", "projection", "artifact_generation", "traceability"],
        "artifacts": [
            artifact_record(
                artifact_id="binding.existing_native_targets",
                kind=native.KIND,
                media_type="application/json",
                relative_path=ARTIFACT,
                output_dir=output_dir,
                mapping_ids=[item["id"] for item in mapping_records],
            )
        ],
        "mappings": mapping_records,
        "resolutions": [],
        "diagnostics": [],
        "coverage": {
            "status": "complete",
            "scope": {"domains": sorted({b["source"]["domain"] for b in bindings})},
            "reason": None,
            "summary": {"reuse_existing_read_only": len(bindings)},
            "records": [
                {
                    "source": b["source"],
                    "state": "reused_existing_read_only",
                    "mappings": [f"mapping.{b['binding_id']}"],
                    "profile_bindings": [b["binding_id"]],
                    "diagnostics": [],
                    "reason": None,
                }
                for b in bindings
            ],
        },
        "evidence": [
            {
                "kind": "orbitfabric.openobsw_opensvf.existing_target_binding_receipt",
                "status": "source_checked_candidate",
                "native_source_commits": {
                    "openobsw": pins["openobsw_commit"],
                    "opensvf": pins["opensvf_commit"],
                },
                "no_new_allocations": True,
                "bindings": len(bindings),
            }
        ],
        "external_tools": [],
    }


def run_existing_target_bindings(
    manifest_path: Path, profile_path: Path, output_dir: Path
) -> dict[str, Any]:
    try:
        return _run(manifest_path, profile_path, output_dir)
    except AdapterFailure:
        raise
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        OSError,
        subprocess.CalledProcessError,
    ) as exc:
        raise AdapterFailure("OFI-EXISTING-001", "input_compatibility", str(exc)) from exc


__all__ = ["run_existing_target_bindings"]
