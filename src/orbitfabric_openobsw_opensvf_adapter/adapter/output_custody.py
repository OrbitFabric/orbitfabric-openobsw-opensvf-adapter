"""Output custody on a controlled, non-hostile filesystem."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from .artifact_support import (
    CONTRIBUTION_FILES,
    CONTRIBUTION_MANIFEST_PATH,
    CONTRIBUTION_ROOT,
    FLIGHT_CONTRACT_PATH,
)
from .opensvf_materializer import CAMPAIGN_REL, MANIFEST_REL, PROCEDURE_REL, SPACECRAFT_REL
from .preflight import (
    VERIFICATION_MATERIALIZATION_ROOT,
    VERIFICATION_PLAN_PATH,
    VERIFICATION_ROOT,
)

ARTIFACT = Path("existing_target_bindings.json")
RESULT = Path("integration_result.json")
STAGE = Path(".binding-attempt")
VERIFICATION = VERIFICATION_ROOT
REMOVABLE_FILES = {
    CONTRIBUTION_ROOT: {CONTRIBUTION_MANIFEST_PATH, *CONTRIBUTION_FILES.values()},
    VERIFICATION: {
        VERIFICATION_PLAN_PATH,
        *(VERIFICATION_MATERIALIZATION_ROOT / p for p in
          (CAMPAIGN_REL, MANIFEST_REL, PROCEDURE_REL, SPACECRAFT_REL)),
    },
}


def checked_output(path: Path, protected: list[Path]) -> Path:
    """Reject unsafe output paths before filesystem mutations."""
    path = path.absolute()
    if ".." in path.parts or path != path.resolve():
        raise ValueError(f"Unsafe output alias: {path}")
    for component in (path, *path.parents):
        if component.is_symlink():
            raise ValueError(f"Symlink in output path: {component}")
        if component.exists() and not component.is_dir():
            raise ValueError(f"Expected directory: {component}")
    for ancestor in path.parents:
        if any((ancestor / p).exists() or (ancestor / p).is_symlink()
               for p in (RESULT, ARTIFACT, STAGE)):
            raise ValueError(f"Output is nested inside a prior attempt: {ancestor}")
    for item in protected:
        for candidate in (item.absolute(), item.resolve()):
            if path.is_relative_to(candidate) or candidate.is_relative_to(path):
                raise ValueError(f"Output overlaps protected path: {candidate}")
    return path


def protected_paths(manifest: Path, profile: Path, inputs: list[Path]) -> list[Path]:
    paths = [manifest.absolute().parent, manifest.resolve().parent, profile, *inputs,
             Path(__file__).resolve().parents[1]]
    for name in ("OPENOBSW_ROOT", "OPENSVF_ROOT"):
        value = os.environ.get(name, "").strip()
        if value:
            paths.append(Path(value).expanduser())
    return paths


def historical_guard(output: Path, operation: str) -> None:
    """Preserve same-operation reruns; never reset binding or cross-operation output."""
    if not output.exists():
        return
    if any((output / p).exists() or (output / p).is_symlink() for p in (ARTIFACT, STAGE)):
        raise ValueError("Output contains binding evidence or a binding attempt")
    marker = output / RESULT
    if marker.is_symlink():
        raise ValueError("Result is a symlink")
    if marker.exists():
        if not marker.is_file():
            raise ValueError("Result is not a regular file")
        prior = json.loads(marker.read_bytes())
        if not isinstance(prior, dict) or prior.get("operation") != {"id": operation}:
            raise ValueError("Output belongs to a different or unidentified operation")
    header = output / FLIGHT_CONTRACT_PATH
    if header.exists() and not header.is_file():
        raise ValueError(f"Expected historical header file: {header}")
    for relative in (FLIGHT_CONTRACT_PATH.parent, CONTRIBUTION_ROOT, VERIFICATION):
        root = output / relative
        if root.is_symlink():
            raise ValueError(f"Symlink in owned output: {root}")
        if root.exists():
            if not root.is_dir() or any(p.is_symlink() for p in root.rglob("*")):
                raise ValueError(f"Unsafe owned output: {root}")
            if (relative == VERIFICATION) != (operation == "verification_projection"):
                raise ValueError(f"Output belongs to another operation: {root}")
            # The historical reset deletes these two entire trees. Refuse rather
            # than delete any unrelated content inside them.
            if relative in REMOVABLE_FILES:
                files = REMOVABLE_FILES[relative]
                dirs = {parent for f in files for parent in f.parents}
                for item in root.rglob("*"):
                    rel = item.relative_to(output)
                    if not ((item.is_file() and rel in files)
                            or (item.is_dir() and rel in dirs)):
                        raise ValueError(f"Unidentified content in owned output: {item}")


def acquire_binding(output: Path) -> Path:
    if output.exists() and any(output.iterdir()):
        raise ValueError("Binding output directory must be new or empty")
    output.mkdir(parents=True, exist_ok=True)
    stage = output / STAGE
    stage.mkdir()  # fixed exclusive claim for cooperating callers
    if set(output.iterdir()) != {stage}:
        stage.rmdir()
        raise ValueError("Binding output directory is no longer empty")
    return stage


def validate_binding(stage: Path, payload: dict) -> None:
    if payload.get("result") != "succeeded" or payload.get("operation") != {
        "id": "existing_target_bindings"
    }:
        raise ValueError("Binding operation returned no matching success result")
    if set(stage.iterdir()) != {stage / ARTIFACT}:
        raise ValueError("Unexpected staged binding artifact set")
    source = stage / ARTIFACT
    if source.is_symlink() or not source.is_file():
        raise ValueError("Staged binding is not a regular file")
    records = payload.get("artifacts")
    if not isinstance(records, list) or len(records) != 1 or not isinstance(records[0], dict):
        raise ValueError("Binding result must declare exactly one artifact")
    record = records[0]
    if (
        record.get("id") != "binding.existing_native_targets"
        or record.get("status") != "generated"
        or record.get("path") != ARTIFACT.as_posix()
        or record.get("sha256") != hashlib.sha256(source.read_bytes()).hexdigest()
    ):
        raise ValueError("Staged binding artifact identity mismatch")


def publish_file(stage: Path, output: Path, relative: Path) -> None:
    source = stage / relative
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Missing or unsafe staged file: {relative}")
    # Same filesystem, atomic no-clobber publication of a completed regular file.
    os.link(source, output / relative)


def discard_stage(stage: Path) -> None:
    shutil.rmtree(stage)
