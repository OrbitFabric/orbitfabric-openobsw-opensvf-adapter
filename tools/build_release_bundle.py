from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

if __package__:
    from .candidate_artifact import digest, validate
    from .check_adapter_consistency import ROOT, need
else:
    from candidate_artifact import digest, validate
    from check_adapter_consistency import ROOT, need


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def discover_manifest(root: Path) -> Path:
    matches = sorted((root / "src").glob("*/integration_package.json"))
    if len(matches) != 1:
        raise ValueError(
            "Expected exactly one namespaced integration_package.json under src/, "
            f"found {len(matches)}"
        )
    return matches[0]


def project_version(pyproject_path: Path) -> str:
    payload = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    version = payload.get("project", {}).get("version")
    if not isinstance(version, str) or not version:
        raise ValueError("pyproject.toml must define a non-empty project.version")
    return version


def build_release_descriptor(
    *,
    wheel: Path,
    manifest: Path,
    authority: str,
    publisher: str,
    name: str,
    release_version: str,
    artifact_id: str,
    artifact_type: str,
) -> dict[str, Any]:
    return {
        "kind": "orbitfabric.adapter_release",
        "descriptor_version": "0.1-candidate",
        "source_coordinate": {
            "authority": authority,
            "publisher": publisher,
            "name": name,
        },
        "release_version": release_version,
        "artifacts": [
            {
                "id": artifact_id,
                "artifact_type": artifact_type,
                "filename": wheel.name,
                "sha256": sha256_file(wheel),
                "size": wheel.stat().st_size,
            }
        ],
        "integration_package": {"sha256": sha256_file(manifest)},
    }


def build_project_lock(
    *,
    descriptor: dict[str, Any],
    descriptor_sha256: str,
    artifact_id: str,
    backend_id: str,
) -> dict[str, Any]:
    artifacts = {
        artifact["id"]: artifact
        for artifact in descriptor["artifacts"]
        if isinstance(artifact, dict) and isinstance(artifact.get("id"), str)
    }
    artifact = artifacts.get(artifact_id)
    if artifact is None:
        raise ValueError(f"Artifact id is not present in Release Descriptor: {artifact_id}")

    return {
        "kind": "orbitfabric.adapter_project_lock",
        "lock_version": "0.1-candidate",
        "adapters": [
            {
                "source_coordinate": descriptor["source_coordinate"],
                "release_version": descriptor["release_version"],
                "release_descriptor": {"sha256": descriptor_sha256},
                "artifact": {
                    "id": artifact_id,
                    "sha256": artifact["sha256"],
                },
                "installation_backend": {"id": backend_id},
            }
        ],
    }


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_sha256_summary(path: Path, entries: list[tuple[str, str]]) -> None:
    path.write_text(
        "\n".join(f"{digest}  {name}" for digest, name in entries) + "\n",
        encoding="utf-8",
    )


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description=(
            "Build an exact OrbitFabric Adapter Release Descriptor and, unless "
            "--release-only is used, a project-specific Adapter Project Lock."
        )
    )
    result.add_argument("--wheel", type=Path, required=True)
    result.add_argument("--authority", default="github.com/OrbitFabric")
    result.add_argument("--publisher", required=True)
    result.add_argument("--name", required=True)
    result.add_argument("--output-dir", type=Path, default=Path("generated/release"))
    result.add_argument("--manifest", type=Path)
    result.add_argument("--pyproject", type=Path, default=Path("pyproject.toml"))
    result.add_argument("--release-version")
    result.add_argument("--expected-wheel-sha256")
    result.add_argument("--artifact-id", default="python-wheel")
    result.add_argument("--artifact-type", default="python-wheel")
    result.add_argument("--backend-id", default="python-wheel-managed-env")
    result.add_argument(
        "--release-only",
        action="store_true",
        help=(
            "Build publisher-owned release material only: adapter-release.json and "
            "a SHA256SUMS file for the wheel and Release Descriptor."
        ),
    )
    return result


def build(args):
    wheel = args.wheel.absolute()
    need(wheel.is_file(), f"Wheel does not exist: {wheel}")
    wheel_sha, wheel_size, project, package = validate(
        wheel, expected=args.expected_wheel_sha256)
    manifest = (args.manifest or discover_manifest(ROOT)).absolute()
    need(manifest.is_file() and not manifest.is_symlink(), "Invalid external manifest")
    need(manifest.name == "integration_package.json", "Manifest filename mismatch")
    manifest_bytes = manifest.read_bytes()
    need(manifest_bytes == (package / "integration_package.json").read_bytes(),
         "External/embedded manifest mismatch")
    need(args.pyproject.read_bytes() == (ROOT / "pyproject.toml").read_bytes()
         and project_version(args.pyproject) == project["version"], "Project metadata mismatch")
    version = project["version"]
    need(args.release_version is None or args.release_version == version,
         "Release version mismatch")
    need(args.artifact_type == "python-wheel", "Unsupported artifact type")
    required = [args.authority, args.publisher, args.name, args.artifact_id]
    if not args.release_only:
        required.append(args.backend_id)
    need(all(isinstance(v, str) and v.strip() for v in required), "Empty release identity")
    dest = args.output_dir.absolute()
    need(not dest.is_symlink(), "Symlink output destination")
    dest = dest.resolve()
    need(not any(p.resolve().is_relative_to(dest) for p in (wheel, manifest, args.pyproject)),
         "Output overlaps release input")
    need(not dest.is_relative_to(package.resolve()), "Output overlaps packaged source")
    need(not dest.exists() or (dest.is_dir() and not any(dest.iterdir())),
         "Output destination must be absent or empty")
    # Use a private sibling stage; no accepted output until all files are complete.
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".release-stage-", dir=dest.parent))
    try:
        descriptor = build_release_descriptor(
            wheel=wheel, manifest=manifest, authority=args.authority.strip(),
            publisher=args.publisher.strip(), name=args.name.strip(), release_version=version,
            artifact_id=args.artifact_id.strip(), artifact_type=args.artifact_type)
        need(descriptor["artifacts"][0]["sha256"] == wheel_sha
             and descriptor["artifacts"][0]["size"] == wheel_size
             and descriptor["integration_package"]["sha256"] == digest(manifest_bytes),
             "Release input changed after validation")
        descriptor_path = stage / "adapter-release.json"
        write_json(descriptor_path, descriptor)
        descriptor_sha = sha256_file(descriptor_path)
        entries = [(wheel_sha, wheel.name), (descriptor_sha, descriptor_path.name)]
        if not args.release_only:
            lock = build_project_lock(descriptor=descriptor, descriptor_sha256=descriptor_sha,
                                      artifact_id=args.artifact_id.strip(),
                                      backend_id=args.backend_id.strip())
            lock_path = stage / "adapter-project-lock.json"
            write_json(lock_path, lock)
            entries.extend([(sha256_file(lock_path), lock_path.name),
                            (digest(manifest_bytes), manifest.name)])
        write_sha256_summary(stage / "SHA256SUMS", entries)
        need(sha256_file(wheel) == wheel_sha and manifest.read_bytes() == manifest_bytes,
             "Release input changed during construction")
        need(not dest.is_symlink() and (not dest.exists() or
             (dest.is_dir() and not any(dest.iterdir()))), "Output destination changed")
        stage.rename(dest)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    print(f"Release Descriptor: {dest / 'adapter-release.json'}")
    if not args.release_only:
        print(f"Project Lock: {dest / 'adapter-project-lock.json'}")
    print(f"SHA-256 summary: {dest / 'SHA256SUMS'}")


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        build(args)
    except Exception as exc:
        print(f"Release bundle: FAIL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
