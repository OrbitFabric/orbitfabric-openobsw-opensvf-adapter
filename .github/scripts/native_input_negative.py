#!/usr/bin/env python3
"""Direct installed negative input proof; uses disposable copies, never upstream edits."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path

import yaml

PKG = 'orbitfabric_openobsw_opensvf_adapter'
OP = 'existing_target_bindings'
PINS = {'openobsw': 'a4c56715cbf57e34d7812b71a4d5f32cf9285b18',
        'opensvf': '9bf3f3a29696f695a6406080ad4436cb4a5154fc'}


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write('\n')


def inventory(root):
    result = {}
    for directory, dirs, files in os.walk(root, followlinks=False):
        here = Path(directory)
        if here == root:
            dirs[:] = [d for d in dirs if d != '.git']
            files = [f for f in files if f != '.git']
        for name in sorted(dirs + files):
            path = here / name
            mode = path.lstat().st_mode
            row = {'mode': stat.S_IMODE(mode)}
            if stat.S_ISLNK(mode):
                row.update(kind='symlink', target=os.readlink(path))
            elif stat.S_ISDIR(mode):
                row.update(kind='directory')
            elif stat.S_ISREG(mode):
                row.update(kind='file', sha256=sha(path))
            else:
                raise RuntimeError(f'Unexpected native object: {path}')
            result[path.relative_to(root).as_posix()] = row
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--wheel', type=Path, required=True)
    parser.add_argument('--wheel-sha', required=True)
    parser.add_argument('--oracle', type=Path, required=True)
    for arg in ('host', 'entry', 'manifest', 'openobsw', 'opensvf', 'consumer'):
        parser.add_argument('--' + arg, type=Path, required=True)
    ns = parser.parse_args()
    w = ns.workspace.resolve(strict=True)
    wheel = ns.wheel.resolve(strict=True)
    oracle = ns.oracle.resolve(strict=True)
    need(wheel.parent == w / 'candidate' and sha(wheel) == ns.wheel_sha, 'wrong wheel')
    need(oracle == w / 'R108C31B_SEMANTIC_ORACLE', 'wrong oracle')
    root = w / 'input-integrity-proof'
    root.mkdir(exist_ok=False)
    logs = root / 'logs'
    logs.mkdir()
    cases = root / 'cases'
    cases.mkdir()
    host = ns.host.absolute()
    entry = ns.entry.absolute()
    manifest = ns.manifest.resolve(strict=True)
    reference = oracle / 'reference/g1'
    core = reference / 'core/integration_input_manifest.json'
    approved_profile = reference / 'profile-v03.yaml'
    original_profile = approved_profile.read_bytes()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('GIT_') and k not in ('PYTHONPATH', 'PYTHONHOME')}
    env.update(GIT_OPTIONAL_LOCKS='0', PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1')
    cwd = ns.consumer.resolve(strict=True)

    def run(label, *cmd, expected=0, extra_env=None):
        argv = [str(x) for x in cmd]
        cp = subprocess.run(argv, cwd=cwd, env={**env, **(extra_env or {})},
                            capture_output=True, text=True, check=False)
        dump(logs / (label + '.json'), {'argv': argv, 'returncode': cp.returncode,
             'stdout': cp.stdout, 'stderr': cp.stderr, 'cwd': str(cwd),
             'native_environment': extra_env or {}})
        if cp.returncode != expected:
            print(cp.stdout, cp.stderr, flush=True)
            raise RuntimeError(f'{label}: expected {expected}, got {cp.returncode}')
        return cp.stdout

    def git(repo, *cmd):
        # Read-only inspections use optional locks off; fixture mutations are explicit.
        return subprocess.check_output(['git', '-C', str(repo), *map(str, cmd)],
                                       env=env, stderr=subprocess.STDOUT)

    def snapshot(repo):
        return {'head': git(repo, 'rev-parse', 'HEAD').decode().strip(),
                'status': git(repo, 'status', '--porcelain=v1', '--untracked-files=all',
                              '--ignored').decode(),
                'index_sha256': sha(repo / '.git/index'),
                'worktree': inventory(repo)}

    # The successful positive proof remains immutable; make independent negative copies.
    positive = {k: getattr(ns, k).resolve(strict=True) for k in PINS}
    before_positive = {k: snapshot(v) for k, v in positive.items()}
    repos = {}
    for name, commit in PINS.items():
        target = root / name
        run('clone-' + name, 'git', 'clone', '--local', '--no-hardlinks', '--no-checkout',
            positive[name], target)
        run('checkout-' + name, 'git', '-C', target, 'checkout', '--detach', commit)
        git(target, 'config', 'user.name', 'Qualification Fixture')
        git(target, 'config', 'user.email', 'qualification@invalid')
        git(target, 'config', 'core.fileMode', 'true')
        git(target, 'config', 'core.autocrlf', 'false')
        repos[name] = target
    obsw, svf = repos['openobsw'], repos['opensvf']
    params = obsw / 'srdb/data/parameters.yaml'
    params_original = params.read_bytes()
    svf_path = next(p for p in (svf / 'README.md', svf / 'pyproject.toml')
                    if p.is_file() and not p.is_symlink())
    svf_original = svf_path.read_bytes()
    reports = {}

    def modified_profile(obsw_pin=None):
        doc = yaml.safe_load(original_profile)
        if obsw_pin is not None:
            doc['compatibility']['openobsw_commit'] = obsw_pin
        return yaml.safe_dump(doc, sort_keys=False).encode('utf-8')

    def case(name, reason, *, profile=original_profile, obsw_root=obsw):
        case_root = cases / name
        case_root.mkdir(exist_ok=False)
        profile_path = case_root / 'profile.yaml'
        profile_path.write_bytes(profile)
        out = case_root / 'output'
        before = {k: snapshot(v) for k, v in repos.items()}
        dump(case_root / 'before.json', before)
        run(name, entry, 'run', '--operation', OP, '--input-set-manifest', core,
            '--profile', profile_path, '--output-dir', out, expected=1,
            extra_env={'OPENOBSW_ROOT': str(obsw_root), 'OPENSVF_ROOT': str(svf)})
        need(out.is_dir() and {p.name for p in out.iterdir()} == {'integration_result.json'},
             f'{name}: failed output not exclusive')
        result_path = out / 'integration_result.json'
        result = json.loads(result_path.read_bytes())
        need(result['result'] == 'failed' and result['operation']['id'] == OP and
             not result['artifacts'] and not result['mappings'] and not result['evidence'],
             f'{name}: invalid failed envelope')
        need(any(d['code'] == 'OFI-EXISTING-001' and reason in d['message']
                 for d in result['diagnostics']), f'{name}: wrong diagnostic: {result}')
        run(name + '-conformance', host, '-m', 'orbitfabric.conformance.integration_contracts',
            'result', manifest, result_path)
        after = {k: snapshot(v) for k, v in repos.items()}
        dump(case_root / 'after.json', after)
        need(before == after, f'{name}: native state changed during failed invocation')
        need(profile_path.read_bytes() == profile, f'{name}: profile changed')
        reports[name] = {'result_sha256': sha(result_path), 'profile_sha256': sha(profile_path),
                         'before_sha256': sha(case_root / 'before.json'),
                         'after_sha256': sha(case_root / 'after.json'),
                         'diagnostic': reason, 'native_preserved': True}
        print(f'{name}: REJECT + CONFORMANT FAILURE + CUSTODY PASS', flush=True)

    case('profile-malformed', 'Invalid YAML mapping', profile=b'bindings: [\n')
    case('profile-nonmapping', 'Expected YAML mapping', profile=b'[]\n')
    case('profile-duplicate', 'Duplicate YAML mapping key',
         profile=original_profile + b'\nkind: duplicate\n')
    nested = original_profile.replace(b'compatibility:\n',
                  b'compatibility:\n  openobsw_commit: duplicate\n', 1)
    need(nested != original_profile, 'nested profile mutation not applied')
    case('profile-nested-duplicate', 'Duplicate YAML mapping key', profile=nested)
    case('wrong-pin', 'source pin mismatch', profile=modified_profile('0' * 40))
    case('wrong-root', 'not the Git checkout root', obsw_root=obsw / 'srdb')

    params.write_bytes(params_original + b'\n# staged fixture\n')
    git(obsw, 'add', '--', params.relative_to(obsw))
    case('obsw-staged', 'diff --cached')
    params.write_bytes(params_original)
    need(not git(obsw, 'diff', '--name-only', 'HEAD').strip(), 'compensating fixture not effective')
    case('obsw-compensating', 'diff --cached')
    git(obsw, 'restore', '--source=HEAD', '--staged', '--worktree', '--', params.relative_to(obsw))
    params.write_bytes(params_original + b'\n# unstaged fixture\n')
    case('obsw-unstaged', 'Native Git check failed (diff --no-ext-diff')
    git(obsw, 'restore', '--source=HEAD', '--worktree', '--', params.relative_to(obsw))
    params.chmod(params.stat().st_mode ^ stat.S_IXUSR)
    case('obsw-mode', 'Native Git check failed')
    git(obsw, 'restore', '--source=HEAD', '--worktree', '--', params.relative_to(obsw))
    git(obsw, 'update-index', '--assume-unchanged', '--', params.relative_to(obsw))
    case('obsw-hidden-index', 'assume-unchanged or skip-worktree')
    git(obsw, 'update-index', '--no-assume-unchanged', '--', params.relative_to(obsw))

    svf_path.write_bytes(svf_original + b'\n# staged fixture\n')
    git(svf, 'add', '--', svf_path.relative_to(svf))
    case('svf-staged', 'diff --cached')
    git(svf, 'restore', '--source=HEAD', '--staged', '--worktree', '--', svf_path.relative_to(svf))
    svf_path.write_bytes(svf_original + b'\n# unstaged fixture\n')
    case('svf-unstaged', 'Native Git check failed (diff --no-ext-diff')
    git(svf, 'restore', '--source=HEAD', '--worktree', '--', svf_path.relative_to(svf))
    for name, repo in repos.items():
        need(not git(repo, 'status', '--porcelain=v1').strip(), f'{name}: restore failed')
        need(git(repo, 'rev-parse', 'HEAD').decode().strip() == PINS[name], 'original pin drift')

    # Subsequent commits deliberately change the fixture pins. They are not upstream evidence.
    def commit_fixture(label, *paths):
        git(obsw, 'add', '--', *[p.relative_to(obsw) for p in paths])
        git(obsw, 'commit', '-qm', label)
        return git(obsw, 'rev-parse', 'HEAD').decode().strip()

    attributes = obsw / '.gitattributes'
    old_attributes = attributes.read_bytes() if attributes.exists() else b''
    attributes.write_bytes(old_attributes + b'\nsrdb/data/parameters.yaml text eol=lf -filter\n')
    pin = commit_fixture('raw byte equivalence fixture', attributes)
    need(b'\r\n' not in params_original and b'\n' in params_original, 'expected LF fixture')
    params.write_bytes(params_original.replace(b'\n', b'\r\n'))
    git(obsw, 'diff', '--cached', '--exit-code', 'HEAD', '--')
    git(obsw, 'diff', '--exit-code', '--')
    case('native-git-clean-raw-drift', 'bytes differ from pinned Git blob',
         profile=modified_profile(pin))
    params.write_bytes(params_original)
    git(obsw, 'diff', '--cached', '--exit-code', 'HEAD', '--')
    git(obsw, 'diff', '--exit-code', '--')

    for name, content, reason in (
        ('native-malformed', b'parameters: [\n', 'Invalid YAML mapping'),
        ('native-duplicate', b'parameters: []\nparameters: []\n', 'Duplicate YAML mapping key'),
        ('native-nested-duplicate', b'parameters: [{id: 1, id: 2}]\n', 'Duplicate YAML mapping key'),
        ('native-nonmapping', b'[]\n', 'Expected YAML mapping'),
        ('native-invalid-shape', b'parameters: {}\n', 'native SRDB parameters invalid'),
    ):
        params.write_bytes(content)
        pin = commit_fixture(name, params)
        case(name, reason, profile=modified_profile(pin))
    outside = root / 'outside-native.yaml'
    outside.write_bytes(params_original)
    params.unlink()
    params.symlink_to(outside)
    pin = commit_fixture('native symlink fixture', params)
    case('native-pinned-symlink', 'symlink or escaped path', profile=modified_profile(pin))
    git(obsw, 'rm', '--', params.relative_to(obsw))
    git(obsw, 'commit', '-qm', 'native untracked fixture')
    pin = git(obsw, 'rev-parse', 'HEAD').decode().strip()
    params.write_bytes(params_original)
    case('native-untracked-substitution', 'not uniquely tracked', profile=modified_profile(pin))

    need(len(reports) == 21, f'incomplete negative campaign: {len(reports)}')
    need(before_positive == {k: snapshot(v) for k, v in positive.items()},
         'positive proof native roots changed')
    need(sha(wheel) == ns.wheel_sha, 'candidate wheel changed')
    dump(root / 'input-integrity-receipt.json', {
         'scope': 'direct installed adapter; negative native mutations only in disposable copies',
         'wheel_sha256': ns.wheel_sha, 'case_count': len(reports), 'cases': reports,
         'positive_native_roots_preserved': True})
    print('R108C32BC INSTALLED INPUT NEGATIVE CAMPAIGN: PASS (21/21)', flush=True)


if __name__ == '__main__':
    main()
