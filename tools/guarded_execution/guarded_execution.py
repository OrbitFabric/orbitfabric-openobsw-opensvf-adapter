"""Host-side guarded execution for existing_target_bindings (D2, controlled filesystem).

No Core monkeypatch, no adapter changes, no success receipt without semantic acceptance.
The caller supplies a trusted, independently qualified semantic oracle.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import sys
import zipfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from orbitfabric.conformance.integration_contracts import validate_result

PKG = 'orbitfabric_openobsw_opensvf_adapter'
OP = 'existing_target_bindings'
BIND = 'existing_target_bindings.json'
RESULT = 'integration_result.json'
MANIFEST = 'integration_package.json'
SOURCE_FILES = {'parameters', 'hk_sets', 'events'}


class GuardRejected(RuntimeError):
    def __init__(self, stage: str, reason: str):
        super().__init__(f'{stage}: {reason}')
        self.stage = stage
        self.reason = reason


def need(condition: Any, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(path: Path | str) -> Path:
    p = Path(path).expanduser().absolute()
    need(p == p.resolve() and '..' not in p.parts, f'unsafe alias: {p}')
    need(not any(x.is_symlink() for x in (p, *p.parents)), f'symlink path: {p}')
    return p


def read(path: Path | str) -> bytes:
    p = canonical(path)
    need(stat.S_ISREG(p.stat().st_mode), f'not a regular file: {p}')
    return p.read_bytes()


def unique(pairs: list) -> dict:
    obj = {}
    for key, value in pairs:
        need(key not in obj, f'duplicate JSON key: {key}')
        obj[key] = value
    return obj


def invalid(value: str) -> None:
    raise ValueError(f'nonfinite JSON value: {value}')


def parse(data: bytes) -> dict:
    obj = json.loads(data, object_pairs_hook=unique, parse_constant=invalid)
    need(isinstance(obj, dict), 'expected JSON object')
    # Also rejects floating overflow in otherwise syntactically valid JSON.
    json.dumps(obj, allow_nan=False)
    return obj


def same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(
        b, sort_keys=True, allow_nan=False)


def overlaps(a: Path, b: Path) -> bool:
    return a.is_relative_to(b) or b.is_relative_to(a)


def preflight_output(output: Path, workspace: Path, protected: list[Path]) -> None:
    need(workspace.is_dir(), 'controlled workspace must exist')
    need(output.parent == workspace, 'attempt must be a direct child of controlled workspace')
    need(not output.exists() and not output.is_symlink(), 'attempt output must be absent')
    for path in protected:
        for p in (path.absolute(), path.resolve()):
            need(not overlaps(output, p), f'output overlaps protected path: {p}')
    for ancestor in output.parents:
        need(not any((ancestor / x).exists() or (ancestor / x).is_symlink()
                     for x in (BIND, RESULT, '.binding-attempt')),
             f'nested prior attempt: {ancestor}')


def installed_identity(manager: Any, instance: str, wheel: Path, wheel_sha: str,
                       descriptor_sha: str) -> tuple[Any, dict[str, bytes], bytes]:
    record = manager.inspect(instance)
    need(record.instance_id == instance, 'wrong installed instance')
    need(record.artifact_sha256 == wheel_sha, 'wrong installed artifact digest')
    need(record.release_descriptor_sha256 == descriptor_sha, 'wrong descriptor digest')
    need(record.backend_id == 'python-wheel-managed-env', 'unsupported managed backend')
    need(record.artifact_id == 'python-wheel', 'wrong artifact id')
    need(record.source_coordinate.display() == 'github.com/OrbitFabric:orbitfabric/openobsw-opensvf',
         'wrong source coordinate')
    need(manager.verify(instance).passed, 'Manager verification failed')
    raw = read(wheel)
    need(sha(raw) == wheel_sha, 'wheel digest mismatch')
    manifest_path = canonical(record.manifest_path)
    package = manifest_path.parent
    install = canonical(record.install_root)
    need(package.name == PKG and package.is_relative_to(install), 'wrong package root')
    need(sha(read(record.release_descriptor_path)) == descriptor_sha, 'descriptor bytes differ')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = z.namelist()
        need(len(names) == len(set(names)) and z.testzip() is None, 'invalid wheel ZIP')
        files = {}
        for name in names:
            if not name.startswith(PKG + '/') or name.endswith('/'):
                continue
            rel = name.removeprefix(PKG + '/')
            p = Path(rel)
            need(not p.is_absolute() and '..' not in p.parts, 'unsafe wheel member')
            files[rel] = z.read(name)
    need(MANIFEST in files and sha(files[MANIFEST]) == record.manifest_sha256,
         'wheel/record manifest mismatch')
    actual = set()
    for p in package.rglob('*'):
        need(not p.is_symlink(), 'symlink in installed package')
        if '__pycache__' in p.relative_to(package).parts:
            continue
        if p.is_file():
            actual.add(p.relative_to(package).as_posix())
        else:
            need(p.is_dir(), 'nonregular installed member')
    need(actual == set(files), 'installed package inventory mismatch')
    for rel, data in files.items():
        need(read(package / rel) == data, f'installed bytes differ: {rel}')
    need(len(record.execution_argv_prefix) == 1, 'unexpected entrypoint prefix')
    launcher = canonical(record.execution_argv_prefix[0])
    need(launcher.is_relative_to(install), 'entrypoint escapes installed instance')
    return record, files, read(launcher)


def capture_inputs(core: Path, profile: Path, native: Mapping[str, Path]) -> tuple[dict, dict]:
    paths = {core: read(core), profile: read(profile)}
    manifest = parse(paths[core])
    need(manifest.get('kind') == 'orbitfabric.integration_input_set', 'invalid Core manifest kind')
    for surface in manifest['surfaces']:
        if surface['status'] != 'available':
            continue
        relative = Path(surface['path'])
        need(not relative.is_absolute() and '..' not in relative.parts, 'unsafe Core surface path')
        path = canonical(core.parent / relative)
        need(path.is_relative_to(core.parent), 'Core surface escapes input root')
        data = read(path)
        need(sha(data) == surface['sha256'], 'Core surface digest mismatch')
        paths[path] = data
    for role in SOURCE_FILES:
        path = canonical(native['openobsw'] / 'srdb/data' / (role + '.yaml'))
        need(path.is_relative_to(native['openobsw']), 'native source escapes checkout')
        paths[path] = read(path)
    return manifest, paths


def execute_guarded(
    manager: Any, instance: str, *, workspace: Path, output: Path,
    core_manifest: Path, profile: Path, wheel: Path, wheel_sha: str, descriptor_sha: str,
    semantic_oracle: Callable[..., Mapping[str, Any]], protected_paths: tuple[Path, ...] = (),
) -> dict:
    """Return acceptance receipt only after current successful Manager invocation and oracle.

    This API intentionally supports only existing_target_bindings and no operation inputs.
    On rejection, preserve all files; never manufacture a failed Integration Result.
    Caller owns workspace exclusively; hostile writers and crash durability are out of scope.
    """
    stage = 'PREFLIGHT'
    try:
        need(callable(semantic_oracle), 'trusted semantic oracle required')
        need(re.fullmatch('[0-9a-f]{64}', wheel_sha), 'invalid expected wheel digest')
        need(re.fullmatch('[0-9a-f]{64}', descriptor_sha), 'invalid expected descriptor digest')
        need(not os.environ.get('PYTHONPATH') and not os.environ.get('PYTHONHOME'),
             'unsafe child Python environment')
        output, workspace = canonical(output), canonical(workspace)
        core, profile, wheel = map(canonical, (core_manifest, profile, wheel))
        native = {n: canonical(os.environ[n.upper() + '_ROOT']) for n in ('openobsw', 'opensvf')}
        need(all(p.is_dir() for p in native.values()), 'native checkout missing')
        need(not overlaps(native['openobsw'], native['opensvf']), 'overlapping native checkouts')
        protected = [core.parent, profile, wheel, *native.values(),
                     Path(manager.state_root), Path(sys.prefix), Path(__file__).parent, *protected_paths]
        preflight_output(output, workspace, protected)
        record, files, launcher = installed_identity(manager, instance, wheel, wheel_sha,
                                                     descriptor_sha)
        protected.extend([Path(record.install_root), Path(record.release_descriptor_path)])
        preflight_output(output, workspace, protected)
        manifest, inputs = capture_inputs(core, profile, native)
        preflight_output(output, workspace, protected)
        output.mkdir(exist_ok=False)
        identity = (output.stat().st_dev, output.stat().st_ino)
        need(not any(output.iterdir()), 'attempt is not empty after acquisition')
        stage = 'TRANSPORT'
        report = manager.execute(instance, operation=OP, input_set_manifest=core,
                                 profile=profile, output_dir=output)
        stage = 'RESULT'
        need(canonical(output).is_dir() and (output.stat().st_dev, output.stat().st_ino) == identity,
             'attempt directory replaced')
        expected_argv = [*record.execution_argv_prefix, 'run', '--operation', OP,
                         '--input-set-manifest', str(core), '--profile', str(profile),
                         '--output-dir', str(output)]
        need(report.instance_id == instance and report.operation == OP, 'report identity mismatch')
        need(report.argv == expected_argv, 'dispatch argv mismatch')
        need(Path(report.result_path) == output / RESULT, 'result path mismatch')
        result_bytes = read(output / RESULT)
        result = parse(result_bytes)
        need(same(result, report.result), 'Manager report differs from result bytes')
        validate_result(parse(files[MANIFEST]), result)
        need(result['operation'] == {'id': OP}, 'result operation mismatch')
        need(result['adapter'] == parse(files[MANIFEST])['adapter'], 'result adapter mismatch')
        if report.returncode != 0:
            need(result['result'] == 'failed', 'nonzero child exit with success result')
            need(not result['artifacts'] and not result['mappings'] and not result['evidence'],
                 'failed result contains evidence')
            need({p.name for p in output.iterdir()} == {RESULT}, 'unexpected failed output inventory')
            need(all(read(path) == data for path, data in inputs.items()), 'input bytes changed')
            need(installed_identity(manager, instance, wheel, wheel_sha, descriptor_sha)
                 == (record, files, launcher), 'installed identity changed')
            raise GuardRejected('ADAPTER_FAILED', f'child exit {report.returncode}; conformant failure')
        need(result['result'] == 'succeeded', 'zero child exit without succeeded result')
        need({p.name for p in output.iterdir()} == {BIND, RESULT}, 'unexpected output inventory')
        binding_bytes = read(output / BIND)
        binding = parse(binding_bytes)
        records = result['artifacts']
        need(len(records) == 1, 'unexpected artifact count')
        artifact = records[0]
        need(artifact['id'] == 'binding.existing_native_targets' and artifact['path'] == BIND
             and artifact['status'] == 'generated' and artifact['sha256'] == sha(binding_bytes),
             'binding artifact identity mismatch')
        psha = sha(inputs[profile])
        need(result['inputs']['profile']['sha256'] == psha, 'result profile digest mismatch')
        need(result['inputs']['core_input_set']['sha256'] == manifest['input_set_sha256'],
             'result Core input set mismatch')
        need(result['inputs']['operation_inputs'] == [], 'unexpected operation inputs')
        src = binding['sources']
        expected = {'profile_sha256': psha, 'core_manifest_sha256': sha(inputs[core]),
                    'core_input_set_sha256': manifest['input_set_sha256'],
                    'adapter_candidate_version': record.release_version,
                    'adapter_operation_sha256': sha(files['adapter/existing_target_bindings_operation.py']),
                    'adapter_resolver_sha256': sha(files['adapter/existing_target_binding_v2.py']),
                    'profile_schema_sha256': sha(files['schemas/existing-target-profile-v0.3.schema.json']),
                    'native_yaml_sha256': {r: sha(inputs[native['openobsw'] / 'srdb/data' / (r + '.yaml')])
                                           for r in SOURCE_FILES}}
        need(all(src.get(k) == v for k, v in expected.items()), 'binding provenance mismatch')
        stage = 'SEMANTIC'
        oracle = dict(semantic_oracle(profile=profile, core=core.parent, wheel=wheel,
                                      wheel_sha=wheel_sha, installed=Path(record.manifest_path).parent,
                                      output=output))
        need(oracle.get('decision') == 'SEMANTIC_ORACLE_PASS', 'semantic acceptance absent')
        for key, value in {'wheel_sha256': wheel_sha, 'profile_sha256': psha,
                           'binding_sha256': sha(binding_bytes), 'result_sha256': sha(result_bytes)}.items():
            need(oracle.get(key) == value, f'oracle receipt mismatch: {key}')
        stage = 'FINAL_INTEGRITY'
        need(canonical(output).is_dir() and (output.stat().st_dev, output.stat().st_ino) == identity,
             'attempt directory replaced during oracle')
        need({p.name for p in output.iterdir()} == {BIND, RESULT}, 'output inventory changed')
        need(read(output / BIND) == binding_bytes and read(output / RESULT) == result_bytes,
             'output bytes changed')
        need(all(read(path) == data for path, data in inputs.items()), 'input bytes changed')
        after = installed_identity(manager, instance, wheel, wheel_sha, descriptor_sha)
        need(after == (record, files, launcher), 'installed identity changed')
        return {'decision': 'GUARDED_EXECUTION_PASS', 'instance_id': instance,
                'operation': OP, 'returncode': report.returncode, 'argv': report.argv,
                'output': str(output), 'wheel_sha256': wheel_sha,
                'descriptor_sha256': descriptor_sha, 'manifest_sha256': record.manifest_sha256,
                'binding_sha256': sha(binding_bytes), 'result_sha256': sha(result_bytes),
                'input_sha256': {str(p): sha(data) for p, data in inputs.items()},
                'semantic_oracle': oracle}
    except GuardRejected:
        raise
    except Exception as exc:
        raise GuardRejected(stage, f'{type(exc).__name__}: {exc}') from exc
