#!/usr/bin/env python3
"""Small CI adapter around pip and existing OrbitFabric product tools.

The GitHub workflow remains the scheduler. No change to Core or the wheel runtime.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCKS = ROOT / '.github/dependencies'
PROVENANCE = json.loads((LOCKS / 'provenance.json').read_text())
CORE_URL = PROVENANCE['core_source_url']
CORE_SHA = PROVENANCE['core_source_sha256']
CORE_WHEEL_SHA = PROVENANCE['core_wheel_sha256']
CORE_WHEEL = 'orbitfabric-1.2.0-py3-none-any.whl'
ADAPTER = 'orbitfabric-openobsw-opensvf-adapter'
PY = f'{sys.version_info.major}{sys.version_info.minor}'
VERIFY = ('release_descriptor_integrity', 'manifest_integrity', 'manifest_conformance',
          'execution_binding', 'backend_materialization')


def need(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load(p):
    return json.loads(Path(p).read_text())


def save(p, doc):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('x') as out:
        json.dump(doc, out, sort_keys=True, indent=2)
        out.write('\n')


def run(*args, **kw):
    return subprocess.run([str(x) for x in args], check=True, **kw)


def output(*args):
    return run(*args, capture_output=True, text=True).stdout.strip()


def canon(n):
    return re.sub(r'[-_.]+', '-', n).lower()


def role(name):
    return load(LOCKS / f'{name}-{PY}.json')


def locked(p, rows):
    p.write_text(''.join(f'{k}=={v["version"]} --hash=sha256:{v["sha256"]}\n'
                         for k, v in sorted(rows.items())))


def clean_env():
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(('PIP_', 'PYTHON')) and k != 'SOURCE_DATE_EPOCH'}
    env.update(PIP_CONFIG_FILE=os.devnull, PIP_DISABLE_PIP_VERSION_CHECK='1',
               PIP_NO_CACHE_DIR='1', PIP_RETRIES='0', PYTHONNOUSERSITE='1',
               PYTHONDONTWRITEBYTECODE='1')
    return env


def venv(path, env):
    run(sys.executable, '-m', 'venv', path, env=env)
    return path / 'bin/python'


def inspect_bootstrap(python):
    return json.loads(output(python, '-I', '-c',
        'import importlib.metadata as m,json;print(json.dumps({d.metadata["Name"].lower():d.version for d in m.distributions()}))'))


def receipt_source():
    return {'repository': os.environ['GITHUB_REPOSITORY'], 'workflow': os.environ['GITHUB_WORKFLOW'],
            'run_id': os.environ['GITHUB_RUN_ID'], 'run_attempt': os.environ['GITHUB_RUN_ATTEMPT'],
            'source_commit': output('git', '-C', ROOT, 'rev-parse', 'HEAD'),
            'source_tree': output('git', '-C', ROOT, 'rev-parse', 'HEAD^{tree}')}


def verify_source():
    r = receipt_source()
    need(r['source_commit'] == os.environ['GITHUB_SHA'], 'checkout does not match scheduler SHA')
    run('git', '-C', ROOT, 'diff', '--exit-code', 'HEAD', '--')
    return r


def ci_root():
    return Path(os.environ['OF_CI_ROOT'])


def setup(name):
    """Use pip hash mode for external wheels; build the admitted Core snapshot in a clean venv."""
    need(PY in ('311', '312') and sys.platform == 'linux', 'unsupported CI interpreter')
    verify_source()
    root = Path(os.environ['RUNNER_TEMP']).resolve() / 'of-ci'
    root.mkdir(exist_ok=False)
    links = root / 'links'
    links.mkdir()
    selected, builds, runtime = role(name), role('build'), role('managed')
    all_rows = {}
    for group in (selected, builds, runtime):
        for k, row in group.items():
            need(k not in all_rows or all_rows[k] == row, 'role conflict: ' + k)
            all_rows[k] = row
    third = {k: v for k, v in all_rows.items() if k != 'orbitfabric'}
    locked(root / 'third-party.lock', third)
    env = clean_env()
    run(sys.executable, '-m', 'pip', 'download', '--index-url', 'https://pypi.org/simple',
        '--only-binary=:all:', '--no-deps', '--require-hashes', '--dest', links,
        '-r', root / 'third-party.lock', env=env)
    need({p.name for p in links.iterdir()} == {r['filename'] for r in third.values()},
         'acquired wheel inventory differs')
    for row in third.values():
        need(sha(links / row['filename']) == row['sha256'], 'wheel digest differs')
    local = dict(env, PIP_NO_INDEX='1', PIP_FIND_LINKS=str(links))
    bp = venv(root / 'build-venv', local)
    bootstrap = inspect_bootstrap(bp)
    need(set(bootstrap) <= {'pip', 'setuptools'} and 'pip' in bootstrap,
         'unexpected venv bootstrap distributions')
    save(root / 'bootstrap.json', bootstrap)
    run(bp, '-m', 'pip', 'install', '--require-hashes', '-r', LOCKS / f'build-{PY}.lock',
        env=local)
    run(bp, '-m', 'pip', 'check', env=local)
    core_zip = root / 'core.zip'
    run('curl', '--fail', '--location', '--proto', '=https', '--proto-redir', '=https',
        '--silent', '--show-error', '--output', core_zip, CORE_URL)
    need(sha(core_zip) == CORE_SHA, 'Core source snapshot digest mismatch')
    run(bp, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--wheel-dir', links,
        core_zip, env=local)
    need(sha(links / CORE_WHEEL) == CORE_WHEEL_SHA, 'Core wheel differs from admitted build')
    all_rows['orbitfabric'] = runtime['orbitfabric']
    need({p.name for p in links.iterdir()} == {r['filename'] for r in all_rows.values()},
         'unexpected local dependency artifact')
    hp = venv(root / 'host-venv', local)
    need(inspect_bootstrap(hp) == bootstrap, 'bootstrap differs between roles')
    run(hp, '-m', 'pip', 'install', '--require-hashes', '--report', root / 'host-pip-report.json',
        '-r', LOCKS / f'{name}-{PY}.lock', env=local)
    run(hp, '-m', 'pip', 'check', env=local)
    # Restrict the ordinary Manager pip install and isolated build to the runtime/build closure.
    managed_links = root / 'managed-links'
    managed_links.mkdir()
    allowed = {**builds, **runtime}
    for k, row in allowed.items():
        if k != 'orbitfabric':
            shutil.copyfile(links / row['filename'], managed_links / row['filename'])
    constraints = root / 'constraints.txt'
    constraints.write_text(''.join(f'{k}=={r["version"]}\n' for k, r in sorted(allowed.items())))
    evidence = root / 'evidence'
    evidence.mkdir()
    save(evidence / 'environment.json', {**receipt_source(), 'role': name, 'python': sys.version,
        'bootstrap': bootstrap, 'core_source_sha256': CORE_SHA, 'core_wheel_sha256': CORE_WHEEL_SHA,
        'role_inventory': selected, 'build_inventory': builds, 'managed_inventory': runtime,
        'toolchain': output('uname', '-a')})
    shutil.copyfile(root / 'host-pip-report.json', evidence / 'host-pip-report.json')
    with (evidence / 'host-freeze.txt').open('x') as f:
        run(hp, '-m', 'pip', 'freeze', '--all', env=local, stdout=f)
    with Path(os.environ['GITHUB_PATH']).open('a') as f:
        f.write(str(hp.parent) + '\n')
    with Path(os.environ['GITHUB_ENV']).open('a') as f:
        for k, v in {'OF_CI_ROOT': root, 'OF_CI_MANAGED_LINKS': managed_links,
                     'PIP_CONFIG_FILE': os.devnull, 'PIP_NO_INDEX': 1,
                     'PIP_FIND_LINKS': managed_links, 'PIP_CONSTRAINT': constraints,
                     'PIP_NO_CACHE_DIR': 1, 'PIP_DISABLE_PIP_VERSION_CHECK': 1,
                     'PIP_RETRIES': 0, 'PYTHONNOUSERSITE': 1, 'PYTHONDONTWRITEBYTECODE': 1,
                     'PIP_REPORT': root / 'managed-pip-report.json'}.items():
            f.write(f'{k}={v}\n')
    print(f'Locked {name}-{PY} acquisition and installation: PASS')


def build_wheel(dest):
    verify_source()
    root = ci_root()
    dest.mkdir(exist_ok=False)
    env = dict(os.environ, SOURCE_DATE_EPOCH=output('git', '-C', ROOT, 'show', '-s', '--format=%ct', 'HEAD'))
    env.pop('PIP_REPORT', None)
    run(root / 'build-venv/bin/python', '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation',
        '--wheel-dir', dest, ROOT, cwd=ROOT, env=env)
    path = Path(output(sys.executable, ROOT / 'tools/candidate_artifact.py', '--dist', dest))
    need(path.parent == dest, 'candidate escapes producer directory')
    return path


def producer():
    root = ci_root()
    candidate = root / 'candidate'
    wheel = build_wheel(candidate)
    descriptor = root / 'publisher-release'
    run(sys.executable, ROOT / 'tools/build_release_bundle.py', '--wheel', wheel,
        '--expected-wheel-sha256', sha(wheel), '--authority', 'github.com/OrbitFabric',
        '--publisher', 'orbitfabric', '--name', 'openobsw-opensvf', '--release-only', '--output-dir', descriptor,
        cwd=ROOT)
    for name in ('adapter-release.json', 'SHA256SUMS'):
        shutil.copyfile(descriptor / name, candidate / name)
    desc = candidate / 'adapter-release.json'
    artifact = f"of-candidate-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    r = {**receipt_source(), 'producer_job': os.environ['GITHUB_JOB'], 'artifact': artifact,
         'filename': wheel.name, 'size': wheel.stat().st_size, 'sha256': sha(wheel),
         'descriptor_sha256': sha(desc), 'manifest_sha256': load(desc)['integration_package']['sha256']}
    save(candidate / 'producer.json', r)
    save(root / 'evidence/producer.json', r)
    with Path(os.environ['GITHUB_OUTPUT']).open('a') as f:
        for k in ('artifact', 'sha256', 'source_commit', 'source_tree', 'descriptor_sha256'):
            f.write(f'{k}={r[k]}\n')
    print('Canonical candidate:', r)


def handoff():
    root = ci_root()
    candidate = root / 'candidate'
    r = load(candidate / 'producer.json')
    current = verify_source()
    need(all(r[k] == v for k, v in current.items()), 'wrong source/run/attempt')
    need(r['producer_job'] == 'canonical-build', 'wrong producer job')
    expected = f"of-candidate-{current['run_id']}-{current['run_attempt']}"
    need(r['artifact'] == expected == os.environ['EXPECTED_ARTIFACT'], 'wrong artifact name')
    for k in ('sha256', 'source_commit', 'source_tree', 'descriptor_sha256'):
        need(r[k] == os.environ['EXPECTED_' + k.upper()], 'producer output mismatch: ' + k)
    need(set(p.name for p in candidate.iterdir()) == {r['filename'], 'producer.json',
         'adapter-release.json', 'SHA256SUMS'}, 'candidate handoff inventory mismatch')
    wheel = Path(output(sys.executable, ROOT / 'tools/candidate_artifact.py', '--dist', candidate,
                        '--sha256', r['sha256']))
    need(wheel.name == r['filename'] and wheel.stat().st_size == r['size'], 'wheel identity mismatch')
    desc = candidate / 'adapter-release.json'
    need(sha(desc) == r['descriptor_sha256'], 'descriptor identity mismatch')
    d = load(desc)
    need(d['artifacts'][0]['sha256'] == r['sha256'] and d['artifacts'][0]['size'] == r['size'] and
         d['integration_package']['sha256'] == r['manifest_sha256'], 'descriptor association')
    need((candidate / 'SHA256SUMS').read_text().splitlines() == [
        f"{r['sha256']}  {r['filename']}", f"{r['descriptor_sha256']}  adapter-release.json"],
         'candidate seal mismatch')
    save(root / 'handoff.json', r)
    save(root / 'evidence/handoff.json', r)
    with Path(os.environ['GITHUB_ENV']).open('a') as f:
        for k, v in {'CANDIDATE_DIR': candidate, 'CANDIDATE_SHA256': r['sha256'],
                     'OF_CANDIDATE_WHEEL': wheel, 'OF_CANDIDATE_DESCRIPTOR': desc,
                     'OF_DESCRIPTOR_SHA256': r['descriptor_sha256']}.items():
            f.write(f'{k}={v}\n')
    print('Canonical handoff: PASS')


def record(instance):
    from orbitfabric.adapter_manager.manager import AdapterManager
    manager = AdapterManager(Path(os.environ['ORBITFABRIC_STATE_DIR']))
    r = manager.inspect(instance)
    need(r.instance_id == instance and r.artifact_sha256 == os.environ['CANDIDATE_SHA256'],
         'wrong Manager instance/wheel')
    need(manager.verify(instance).passed, 'Manager verification failed')
    return r


def verify_managed(instance, wheel, result):
    root = ci_root()
    r = record(instance)
    wheel = Path(wheel)
    need(sha(wheel) == r.artifact_sha256, 'wrong wheel bytes')
    expected = role('managed')
    report = load(root / 'managed-pip-report.json')
    expected_paths = {k: str(root / 'links' / row['filename']) for k, row in expected.items()}
    expected_paths[ADAPTER] = str(wheel)
    seen = set()
    for item in report['install']:
        name = canon(item['metadata']['name'])
        need(name in expected_paths and name not in seen, 'unexpected resolution: ' + name)
        seen.add(name)
        info = item['download_info']
        url = urllib.parse.urldefrag(info['url'])[0]
        got = info.get('archive_info', {}).get('hashes', {}).get('sha256')
        if name == 'orbitfabric':
            need(url == CORE_URL and got == CORE_SHA, 'Core snapshot resolution mismatch')
        else:
            parsed = urllib.parse.urlparse(url)
            need(parsed.scheme == 'file' and not parsed.netloc, 'unapproved acquisition URL')
            path = Path(urllib.parse.unquote(parsed.path))
            ref = Path(expected_paths[name])
            need(path.name == ref.name and got == sha(ref) and sha(path) == got,
                 'unapproved acquired bytes: ' + name)
        if name != ADAPTER:
            need(item['metadata']['version'] == expected[name]['version'], 'dependency version drift')
    need(seen == set(expected_paths), 'incomplete managed resolution')
    py = Path(r.install_root) / 'venv/bin/python'
    expected_file = Path(result).with_suffix('.expected.json')
    save(expected_file, expected_paths)
    run(py, ROOT / '.github/scripts/verify_managed_files.py', expected_file, result,
        root / 'bootstrap.json')
    run(py, '-m', 'pip', 'check')
    run(py, ROOT / 'tools/check_product_identity.py', '--root', ROOT, '--wheel', wheel, '--installed')
    shutil.copyfile(root / 'managed-pip-report.json', Path(result).with_suffix('.pip-report.json'))
    print('Managed installed closure and identity: PASS')


def snapshot(instance, dest):
    r = record(instance)
    py = Path(r.install_root) / 'venv/bin/python'
    code = '''import hashlib, importlib.metadata as m, json, pathlib, sysconfig
import orbitfabric_openobsw_opensvf_adapter as a
p=pathlib.Path(a.__file__).resolve().parent
assert p==pathlib.Path(sysconfig.get_path('purelib'))/'orbitfabric_openobsw_opensvf_adapter'
d=m.distribution('orbitfabric-openobsw-opensvf-adapter')
assert d.version==a.__version__
print(json.dumps({'origin':str(p),'version':d.version,'direct':json.loads(d.read_text('direct_url.json')),'files':{str(x.relative_to(p)):hashlib.sha256(x.read_bytes()).hexdigest() for x in p.rglob('*') if x.is_file() and '__pycache__' not in x.parts}}))'''
    data = json.loads(output(py, '-I', '-c', code))
    need(data['direct']['archive_info']['hashes']['sha256'] == r.artifact_sha256, 'wrong installed receipt')
    data.update(instance_id=instance, wheel_sha256=r.artifact_sha256,
                launcher_sha256=sha(r.execution_argv_prefix[0]), manifest_sha256=sha(r.manifest_path),
                freeze=output(py, '-m', 'pip', 'freeze', '--all'), pip_check=output(py, '-m', 'pip', 'check'))
    need(data['manifest_sha256'] == r.manifest_sha256, 'manifest drift')
    save(dest, data)


def gate(name, *paths):
    root = ci_root()
    out = root / 'evidence' / 'gates' / name
    out.mkdir(parents=True, exist_ok=False)
    # Preserve the actual evidence supplied by the preceding successful command.
    files = {}
    for i, raw in enumerate(paths):
        src = Path(raw)
        need(src.exists() and not src.is_symlink(), 'missing evidence: ' + raw)
        entries = [src] if src.is_file() else sorted(src.rglob('*'))
        for f in entries:
            need(not f.is_symlink(), 'symlink in evidence')
            if f.is_dir():
                continue
            need(f.is_file(), 'nonregular evidence')
            rel = f'{i}/{f.name if src.is_file() else f.relative_to(src).as_posix()}'
            target = out / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target)
            files[rel] = {'sha256': sha(target), 'size': target.stat().st_size}
    need(files, 'empty gate evidence')
    need(not sys.flags.optimize, 'Python assertions disabled')
    policy = load(LOCKS / 'gate-map.json')
    job = os.environ['GITHUB_JOB']
    need(name in policy['job_to_gate'][job], 'gate not assigned to job')
    for filename in ('environment.json', 'host-pip-report.json', 'host-freeze.txt'):
        shutil.copyfile(root / 'evidence' / filename, out / filename)
    if job == 'historical-native-and-examples':
        for filename in ('native-freeze.txt', 'native-toolchain.txt'):
            shutil.copyfile(root / 'evidence' / filename, out / filename)
    if job in ('historical-native-and-examples', 'bindings-and-negatives'):
        save(out / 'native-pins.json', {n: output('git', '-C', ROOT / ('_' + n), 'rev-parse', 'HEAD')
                                        for n in ('openobsw', 'opensvf')})
    for f in out.iterdir():
        if f.is_file():
            files[f.name] = {'sha256': sha(f), 'size': f.stat().st_size}
    r = {**receipt_source(), 'gate': name, 'job_key': job,
         'status': 'PASS', 'evidence': files, 'assertion_ids': policy['assertion_ids'][name]}
    if name not in ('source-311', 'source-312', 'canonical-build'):
        r['candidate'] = load(root / 'handoff.json')
    save(out / 'gate.json', r)


def reproduce():
    root = ci_root()
    rebuilt = build_wheel(root / 'independent-rebuild')
    r = load(root / 'handoff.json')
    need(rebuilt.name == r['filename'] and sha(rebuilt) == r['sha256'], 'independent rebuild differs')
    save(root / 'evidence/reproducibility.json', {'candidate': r, 'rebuilt_sha256': sha(rebuilt),
                                                'rebuilt_size': rebuilt.stat().st_size})


if __name__ == '__main__':
    commands = {'setup': setup, 'producer': producer, 'handoff': handoff,
                'verify-managed': verify_managed, 'snapshot': snapshot, 'gate': gate,
                'reproduce': reproduce}
    commands[sys.argv[1]](*sys.argv[2:])
