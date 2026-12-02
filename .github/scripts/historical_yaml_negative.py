#!/usr/bin/env python3
"""Permanent installed R3-03 test: same 28 cases and 14 positive rerun seeds."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
W = Path(os.environ['OF_CI_ROOT']) / 'historical-yaml-negative'
MANAGED = Path(os.environ['OF_MANAGED_ROOT'])
ENTRY = MANAGED / 'venv/bin/orbitfabric-openobsw-opensvf'
PY = MANAGED / 'venv/bin/python'
MANIFEST = Path(json.loads((W.parent / 'evidence/managed/install.json').read_text())['manifest_path'])
CASES = {
    'complex-sequence': ('bindings:\n  ? [a, b]\n  : value\n', 'not hashable'),
    'complex-mapping': ('bindings:\n  ? {a: b}\n  : value\n', 'not hashable'),
    'nested-complex': ('bindings:\n  - source:\n      ? [a, b]\n      : value\n', 'not hashable'),
    'duplicate': ('kind: a\nkind: b\n', 'Duplicate YAML mapping key'),
    'nested-duplicate': ('bindings:\n  source: a\n  source: b\n', 'Duplicate YAML mapping key'),
    'nonmapping': ('[a, b]\n', 'Expected YAML mapping document'),
    'malformed': ('bindings: [\n', 'Cannot parse Projection Profile'),
}


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def inv(p):
    result = {}
    for f in sorted(p.rglob('*')):
        need(not f.is_symlink(), 'unexpected output alias')
        result[f.relative_to(p).as_posix()] = {'kind': 'directory'} if f.is_dir() else {
            'kind': 'file', 'sha256': sha(f), 'size': f.stat().st_size}
    return result


def run(label, *cmd, expected=0):
    env = {k: v for k, v in os.environ.items() if k not in (
        'OPENOBSW_ROOT', 'OPENSVF_ROOT', 'PYTHONPATH', 'PYTHONHOME', 'PYTHONOPTIMIZE')}
    r = subprocess.run([str(x) for x in cmd], cwd=W, env=env, capture_output=True)
    (W / 'logs' / (label + '.stdout')).write_bytes(r.stdout)
    (W / 'logs' / (label + '.stderr')).write_bytes(r.stderr)
    need(r.returncode == expected and b'Traceback' not in r.stderr, label + ': unexpected exit')


def main():
    W.mkdir(exist_ok=False)
    (W / 'logs').mkdir()
    fixture = ROOT / 'tests/fixtures/lifecycle'
    profile = ROOT / 'examples/profile.yaml'
    scenario = fixture / 'scenarios/ping_verification.yaml'
    # Use the portable historical input; live Core export is covered by the native job.
    shutil.copytree(fixture / 'core-input', W / 'core')
    core = W / 'core/integration_input_manifest.json'
    before = inv(W / 'core')
    admitted = json.loads((ROOT / '.github/dependencies/historical-positive-inventory.json').read_text())
    rows = []
    for op in ('project', 'verification_projection'):
        for case, (data, diagnostic) in CASES.items():
            bad = W / (case + '.yaml')
            bad.write_text(data)
            for attempt in ('fresh', 'rerun'):
                label = f'{op}-{case}-{attempt}'
                out = W / 'attempts' / label
                extra = ['--operation-input', 'scenario', scenario] if op != 'project' else []
                def execute(p, suffix, expected=0):
                    run(label + suffix, ENTRY, 'run', '--operation', op, '--input-set-manifest', core,
                        '--profile', p, '--output-dir', out, *extra, expected=expected)
                result = out / 'integration_result.json'
                if attempt == 'rerun':
                    execute(profile, '-positive')
                    r = json.loads(result.read_text())
                    need(r['result']=='succeeded' and r['operation']=={'id':op}, 'positive failed')
                    run(label+'-positive-conformance', PY, '-m', 'orbitfabric.conformance.integration_contracts', 'result', MANIFEST, result)
                    need(inv(out)==admitted[op], 'historical positive inventory drift')
                out.mkdir(parents=True, exist_ok=True)
                sentinel = out/'sentinel.txt'
                sentinel.write_text('R3-03 unrelated content; preserve\n')
                before_sentinel = sha(sentinel)
                execute(bad, '', expected=1)
                r = json.loads(result.read_text())
                need(r['result']=='failed' and r['operation']=={'id':op}, 'wrong failed operation')
                d=r['diagnostics']
                need(len(d)==1 and d[0]['code']=='OFI-PROFILE-DOCUMENT-001' and
                     d[0]['phase']=='profile_schema' and d[0]['severity']=='ERROR' and
                     diagnostic in d[0]['message'], 'wrong failure diagnostic')
                need(all(r[k]==[] for k in ('artifacts','mappings','resolutions','evidence')), 'partial success')
                need(sorted(k for k,v in inv(out).items() if v['kind']=='file')==['integration_result.json','sentinel.txt'] and sha(sentinel)==before_sentinel, 'custody failure')
                run(label+'-conformance', PY, '-m', 'orbitfabric.conformance.integration_contracts', 'result', MANIFEST, result)
                rows.append({'operation':op,'case':case,'attempt':attempt,'result_sha256':sha(result),'diagnostic':d[0]})
    need(len(rows)==28 and inv(W/'core')==before, 'incomplete campaign or input drift')
    (W/'receipt.json').write_text(json.dumps({'wheel_sha256':os.environ['CANDIDATE_SHA256'],'cases':rows},indent=2)+'\n')
    print('Historical YAML: 28/28 negative and 14 positive rerun seeds PASS')


if __name__ == '__main__':
    main()
