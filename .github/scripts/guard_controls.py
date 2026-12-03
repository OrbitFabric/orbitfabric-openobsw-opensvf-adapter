#!/usr/bin/env python3
"""Permanent port of C4.2B guard acceptance, using the current canonical wheel."""
from __future__ import annotations
import hashlib,json,os,shutil,stat,subprocess,sys,zipfile
from pathlib import Path
from orbitfabric.adapter_manager.manager import AdapterManager
ROOT=Path(__file__).resolve().parents[2]
def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def dump(path, doc):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(doc, stream, sort_keys=True, indent=2)
        stream.write('\n')


def run(*argv, **kw):
    return subprocess.run([str(x) for x in argv], check=True, **kw)


def seal(root, filename):
    run('sha256sum', '-c', filename, '--status', cwd=root)


def inventory(root):
    result = {}
    for p in sorted(root.rglob('*')):
        mode = p.lstat().st_mode
        key = p.relative_to(root).as_posix()
        if stat.S_ISLNK(mode):
            value = ['symlink', os.readlink(p)]
        elif stat.S_ISREG(mode):
            value = ['file', digest(p)]
        elif stat.S_ISDIR(mode):
            value = ['directory']
        else:
            raise RuntimeError(f'unexpected filesystem member {p}')
        result[key] = [mode, *value]
    return result


class CountingManager:
    """Instrument calls without replacing Manager's actual dispatch or verification."""
    def __init__(self, manager):
        self.manager = manager
        self.state_root = manager.state_root
        self.calls = 0
        self.last = None

    def inspect(self, instance):
        return self.manager.inspect(instance)

    def verify(self, instance):
        return self.manager.verify(instance)

    def execute(self, *args, **kwargs):
        self.calls += 1
        self.last = None
        self.last = self.manager.execute(*args, **kwargs)
        return self.last


def main():
    w=Path(os.environ['OF_CI_ROOT']); product=ROOT; tools=ROOT/'tools/guarded_execution'
    sys.path.insert(0,str(tools))
    from guarded_execution import RESULT, GuardRejected, installed_identity
    from supported_runner import execute_supported, admit_oracle
    oracle_zip=w/'R108C31B_SEMANTIC_ORACLE.zip'; oracle_root=w/'R108C31B_SEMANTIC_ORACLE'
    admit_oracle(oracle_zip,oracle_root)
    actual=AdapterManager(Path(os.environ['ORBITFABRIC_STATE_DIR']))
    record=actual.inspect(os.environ['ORBITFABRIC_ADAPTER_INSTANCE_ID'])
    wheel=Path(os.environ['OF_CANDIDATE_WHEEL']); WHEEL_SHA=os.environ['CANDIDATE_SHA256']; DESC_SHA=os.environ['OF_DESCRIPTOR_SHA256']
    native={n:Path(os.environ[n.upper()+'_ROOT']) for n in ('openobsw','opensvf')}
    before={n:inventory(p) for n,p in native.items()}
    dump(w/'native-before.json',before)
    accepted_install=installed_identity(actual,record.instance_id,wheel,WHEEL_SHA,DESC_SHA)
    manager = CountingManager(actual)
    attempts = w / 'attempts'
    attempts.mkdir()
    receipts = w / 'receipts'
    receipts.mkdir()
    def invoke(lane, name, **overrides):
        ref = oracle_root / 'reference' / lane
        arguments = dict(workspace=attempts, output=attempts / name,
                         core_manifest=ref / 'core/integration_input_manifest.json',
                         profile=ref / 'profile-v03.yaml', wheel=wheel, wheel_sha=WHEEL_SHA,
                         descriptor_sha=DESC_SHA, lane=lane, oracle_archive=oracle_zip, oracle_root=oracle_root,
                         protected_paths=(oracle_root, product))
        arguments.update(overrides)
        return execute_supported(manager, record.instance_id, **arguments)
    def accept(lane, name):
        r = invoke(lane, name)
        dump(receipts / (name + '.json'), r)
        dump(receipts / (name + '-manager.json'), manager.last.model_dump(mode='json'))
        print(name + ': GUARDED_EXECUTION_PASS', flush=True)
        return r
    def reject(name, stage='PREFLIGHT', **kw):
        old = manager.calls
        try:
            invoke('g1', name, **kw)
        except GuardRejected as exc:
            need(exc.stage == stage, f'{name}: expected {stage}; got {exc}')
            need(manager.calls == old + (0 if stage == 'PREFLIGHT' else 1), 'dispatch count mismatch')
            r = {'decision': 'GUARD_REJECTED', 'stage': exc.stage, 'reason': exc.reason,
                 'dispatch_count': manager.calls - old}
            if stage != 'PREFLIGHT' and manager.last is not None:
                r['report'] = manager.last.model_dump(mode='json')
            dump(receipts / (name + '.json'), r)
            print(name + ': ' + str(exc), flush=True)
        else:
            raise RuntimeError('unexpected acceptance: ' + name)
    g1 = accept('g1', 'g1')
    accept('power', 'power')
    ref = oracle_root / 'reference/g1'
    cli = run(sys.executable, tools / 'supported_runner.py', '--lane', 'g1',
              '--instance', record.instance_id, '--state-root', w / 'state',
              '--workspace', attempts, '--output', attempts / 'g1-cli-repeat',
              '--core-manifest', ref / 'core/integration_input_manifest.json',
              '--profile', ref / 'profile-v03.yaml', '--wheel', wheel,
              '--wheel-sha', WHEEL_SHA, '--descriptor-sha', DESC_SHA,
              '--oracle-archive', oracle_zip, '--oracle-root', oracle_root,
              capture_output=True, text=True, cwd=w)
    repeat = json.loads(cli.stdout)
    need(repeat['decision'] == 'GUARDED_EXECUTION_PASS' and repeat['instance_id'] == record.instance_id,
         'supported CLI receipt mismatch')
    dump(receipts / 'g1-cli-repeat.json', repeat)
    print('g1-cli-repeat: GUARDED_EXECUTION_PASS', flush=True)
    need(all(g1[k] == repeat[k] for k in ('binding_sha256', 'result_sha256')), 'fresh replay drift')
    occupied = attempts / 'g1'
    prior = inventory(occupied)
    reject('occupied', output=occupied)
    need(inventory(occupied) == prior, 'occupied output modified')
    sentinel = attempts / 'sentinel'
    sentinel.mkdir()
    (sentinel / 'keep').write_bytes(b'preserve\n')
    prior = inventory(sentinel)
    reject('sentinel', output=sentinel)
    need(inventory(sentinel) == prior, 'sentinel modified')
    reject('nested', workspace=occupied, output=occupied / 'new')
    need(not (occupied / 'new').exists(), 'nested output created')
    for n, root in native.items():
        reject('protected-' + n, workspace=root, output=root / 'new')
        need(not (root / 'new').exists(), 'protected directory created')
    reject('missing-parent', output=attempts / 'missing/child')
    need(not (attempts / 'missing').exists(), 'missing parent created')
    alias = attempts / 'alias'
    alias.symlink_to(native['openobsw'] / 'new')
    reject('alias', output=alias)
    need(alias.is_symlink() and not (native['openobsw'] / 'new').exists(), 'alias mutated')
    invalid = w / 'malformed-profile.yaml'
    invalid.write_text('broken: [\n')
    reject('fresh-malformed', stage='ADAPTER_FAILED', profile=invalid)
    need({p.name for p in (attempts / 'fresh-malformed').iterdir()} == {RESULT}, 'failure inventory')
    need(manager.calls == 3, 'unexpected API dispatch count')
    after = {n: inventory(p) for n, p in native.items()}
    dump(w / 'native-after.json', after)
    need(before == after, 'native repositories changed')
    dump(w / 'verify-after.json', actual.verify(record.instance_id).model_dump(mode='json'))
    need(actual.verify(record.instance_id).passed, 'final Manager verification failed')
    need(installed_identity(actual, record.instance_id, wheel, WHEEL_SHA, DESC_SHA) == accepted_install,
         'managed installation changed during campaign')
    # Reuse the exact qualified unit fixtures, but derive their baseline from the current real installation.
    fixture=w/'guard-fixture'; fixture.mkdir()
    for name in ('release-proof','bundle','oracle','migration-proof/g1-legacy-rejected','migration-proof/custody-cases/project'):
        (fixture/name).mkdir(parents=True,exist_ok=True)
    dump(fixture/'release-proof/remove.json',record.model_dump(mode='json'))
    shutil.copyfile(os.environ['OF_CANDIDATE_DESCRIPTOR'],fixture/'release-proof/adapter-release.json')
    shutil.copyfile(wheel,fixture/'bundle'/wheel.name)
    shutil.copyfile(oracle_zip,fixture/'oracle'/oracle_zip.name)
    shutil.copytree(attempts/'g1',fixture/'migration-proof/g1-installed')
    entry=Path(record.execution_argv_prefix[0]); ref=oracle_root/'reference/g1'
    legacy=fixture/'migration-proof/g1-legacy-rejected'
    legacy_out=w/'legacy-rejected'
    r=subprocess.run([str(x) for x in (entry,'run','--operation','existing_target_bindings','--input-set-manifest',ref/'core/integration_input_manifest.json','--profile',ref/'profile-v02.yaml','--output-dir',legacy_out)],check=False)
    need(r.returncode==1 and (legacy_out/RESULT).is_file(),'legacy profile was not rejected')
    shutil.copyfile(legacy_out/RESULT,legacy/RESULT)
    project=fixture/'migration-proof/custody-cases/project'
    run('orbitfabric','export','integration-input-set',ROOT/'tests/fixtures/lifecycle/mission','--output-dir',w/'guard-historical-core')
    run(entry,'run','--operation','project','--input-set-manifest',w/'guard-historical-core/integration_input_manifest.json','--profile',ROOT/'examples/profile.yaml','--output-dir',project,env={k:v for k,v in os.environ.items() if k not in ('OPENOBSW_ROOT','OPENSVF_ROOT')})
    env=dict(os.environ,R108C32D_BASELINE=str(fixture),PYTHONDONTWRITEBYTECODE='1')
    with (w/'guard-fixture-tests.log').open('x') as out:
        run(sys.executable,'-m','unittest','discover','-s',tools,'-p','test_*.py','-v',env=env,stdout=out,stderr=subprocess.STDOUT)
    with (w/'oracle-tests.log').open('x') as out:
        run(sys.executable,'-m','unittest','discover','-s',oracle_root,'-p','test_oracle.py','-v',env=env,stdout=out,stderr=subprocess.STDOUT)
    admit_oracle(oracle_zip,oracle_root)
    need(installed_identity(actual,record.instance_id,wheel,WHEEL_SHA,DESC_SHA)==accepted_install,'managed drift')
    print('Guard controls and oracle regression PASS')

if __name__=='__main__': main()
