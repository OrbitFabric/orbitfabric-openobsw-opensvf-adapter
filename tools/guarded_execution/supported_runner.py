#!/usr/bin/env python3
"""Supported host entry point for the two reviewed existing-target binding lanes.

Not part of the adapter wheel. No raw Manager fallback or caller-selected callback.
The reviewed external oracle pack is admitted by its fixed digest; future oracle
versions require an explicit review. Controlled single-writer workspace only.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import zipfile
from functools import partial
from pathlib import Path

from orbitfabric.adapter_manager.manager import AdapterManager

from guarded_execution import GuardRejected, canonical, execute_guarded, read, sha

GUARD_SHA = 'b37141f691b296d6771a85774ac7ef07bbef6b54f68bed568af357c92ff6cc0b'
ORACLE_SHA = '69becd5feb19e28c202b1747951ffdefc4986a9e52e7bdde346d62dc21f30fc1'
ORACLE_DIR = 'R108C31B_SEMANTIC_ORACLE'
HERE = Path(__file__).resolve().parent


def admit_oracle(archive: Path, root: Path) -> None:
    """Verify every extracted regular file against the admitted ZIP, not its own seal alone."""
    archive, root = canonical(archive), canonical(root)
    if sha(read(archive)) != ORACLE_SHA or root.name != ORACLE_DIR or not root.is_dir():
        raise ValueError('unadmitted oracle identity')
    with zipfile.ZipFile(archive) as z:
        expected = {}
        for item in z.infolist():
            path = Path(item.filename)
            if path.is_absolute() or '..' in path.parts or path.parts[0] != ORACLE_DIR:
                raise ValueError('unsafe oracle member')
            if item.is_dir():
                continue
            rel = path.relative_to(ORACLE_DIR)
            if rel in expected:
                raise ValueError('duplicate oracle member')
            expected[rel] = z.read(item)
    observed = set()
    for path in root.rglob('*'):
        if path.is_symlink():
            raise ValueError('oracle symlink')
        if path.is_dir():
            continue
        rel = path.relative_to(root)
        observed.add(rel)
        if rel not in expected or read(path) != expected[rel]:
            raise ValueError(f'oracle member drift: {rel}')
    if observed != set(expected):
        raise ValueError('oracle inventory mismatch')


def execute_supported(manager, instance: str, *, lane: str, oracle_archive: Path,
                      oracle_root: Path, **guard_args) -> dict:
    """Run the reviewed guard with its mandatory frozen semantic oracle."""
    if lane not in ('g1', 'power') or 'semantic_oracle' in guard_args:
        raise GuardRejected('PREFLIGHT', 'unsupported lane or oracle override')
    try:
        runner_digest = sha(read(Path(__file__)))
        if sha(read(HERE / 'guarded_execution.py')) != GUARD_SHA:
            raise ValueError('guard source identity drift')
        admit_oracle(oracle_archive, oracle_root)
        sys.dont_write_bytecode = True
        spec = importlib.util.spec_from_file_location(
            '_r108_admitted_oracle', canonical(oracle_root) / 'oracle.py')
        if spec is None or spec.loader is None:
            raise ValueError('oracle load failed')
        oracle = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(oracle)
    except Exception as exc:
        raise GuardRejected('PREFLIGHT', str(exc)) from exc
    protected = (*guard_args.pop('protected_paths', ()), oracle_archive, oracle_root, HERE)
    receipt = execute_guarded(manager, instance, semantic_oracle=partial(oracle.compare, lane),
                              protected_paths=protected, **guard_args)
    try:
        if receipt.get('decision') != 'GUARDED_EXECUTION_PASS' or (
                receipt.get('semantic_oracle', {}).get('lane') != lane):
            raise ValueError('unsupported semantic receipt')
        admit_oracle(oracle_archive, oracle_root)
        if sha(read(Path(__file__))) != runner_digest:
            raise ValueError('runner source identity drift')
        if sha(read(HERE / 'guarded_execution.py')) != GUARD_SHA:
            raise ValueError('guard source identity drift')
    except Exception as exc:
        raise GuardRejected('FINAL_INTEGRITY', str(exc)) from exc
    return {**receipt, 'supported_lane': lane, 'guard_sha256': GUARD_SHA,
            'oracle_archive_sha256': ORACLE_SHA,
            'runner_sha256': runner_digest,
            'supported_path': 'tools/guarded_execution/supported_runner.py'}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--instance', required=True)
    parser.add_argument('--lane', choices=('g1', 'power'), required=True)
    for name in ('state-root', 'workspace', 'output', 'core-manifest', 'profile', 'wheel',
                 'oracle-archive', 'oracle-root'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--wheel-sha', required=True)
    parser.add_argument('--descriptor-sha', required=True)
    args = vars(parser.parse_args())
    instance = args.pop('instance')
    try:
        state = canonical(args.pop('state_root'))
        if not state.is_dir():
            raise ValueError('existing Manager state root required')
        manager = AdapterManager(state)
        result = execute_supported(manager, instance, **args)
    except (GuardRejected, ValueError, OSError) as exc:
        print(json.dumps({'decision': 'GUARD_REJECTED', 'stage': getattr(exc, 'stage', 'PREFLIGHT'),
                          'reason': str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
