#!/usr/bin/env python3
"""Join actual Actions attempt/job results to the existing qualification artifacts.

This is an acceptance gate, not a second test runner or an adversarial CI sandbox.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / '.github/dependencies'
GRAPH = json.loads((POLICY / 'gate-map.json').read_text())
JOBS = GRAPH['job_to_gate']
SOURCE_ONLY = {'source-311', 'source-312', 'canonical-build'}
VERIFY = ('release_descriptor_integrity', 'manifest_integrity', 'manifest_conformance',
          'execution_binding', 'backend_materialization')
ADAPTER = 'orbitfabric-openobsw-opensvf-adapter'
PROVENANCE = json.loads((POLICY / 'provenance.json').read_text())
HIST = {'openobsw': '44ceb71a016f0541ff7a0aa74191e13bafdb59c1',
        'opensvf': '667d3eadcb0bbd7814ac324b99946c4ed2f11f23'}
NEW = {'openobsw': 'a4c56715cbf57e34d7812b71a4d5f32cf9285b18',
       'opensvf': '9bf3f3a29696f695a6406080ad4436cb4a5154fc'}
STEPS = {
    'source-311': 'Source checks and documentation', 'source-312': 'Source checks and documentation',
    'canonical-build': 'Retain producer evidence',
    'installed-id-311': 'Real Manager installed identity and cleanup',
    'installed-id-312': 'Real Manager installed identity and cleanup',
    'historical-native-and-examples': 'Historical native controls and all product examples',
    'installed-lifecycle': 'Run original source-removal lifecycle',
    'release-proof': 'Run original Project Lock and release proof',
    'bindings-and-negatives': 'Reviewed guard and installed negative regression',
    'reproducibility': 'Independent rebuild, comparison only',
}
MANAGED = ['install.json', 'installed.json', 'installed.pip-report.json', 'verify.json',
           'verify-final.json', 'remove.json', 'final-inventory.json']
REQUIRED = {
    'source-311': ['0/ruff.log','1/consistency.log','2/editable.log','3/pytest.xml','4/pytest.log','5/mkdocs.log','6/source-pip-check.log','7/environment.json'],
    'source-312': ['0/ruff.log','1/consistency.log','2/editable.log','3/pytest.xml','4/pytest.log','5/mkdocs.log','6/source-pip-check.log','7/environment.json'],
    'canonical-build': ['0/producer.json','1/environment.json'],
    'historical-obsw': ['0/historical-obsw.log','1/target-acceptance.json','1/integration-result.json','1/contribution-manifest.json','1/mission-contract.h','1/srdb_generated.h','1/mission.xtce'],
    'historical-svf': ['0/historical-svf.log','1/target-acceptance.json','1/integration-result.json','1/verification-projection-plan.json','1/materialization-manifest.json','1/spacecraft-validation.txt'],
    'examples-01': ['0/examples-01.log','1/project-output/integration_result.json','1/project-output/obsw_srdb_contribution/contribution_manifest.json','1/core-input/integration_input_manifest.json'],
    'examples-02': ['0/examples-02.log','1/verification-output/integration_result.json','1/verification-output/verification_projection/verification_projection_plan.json','1/core-input/integration_input_manifest.json'],
    'examples-03': ['0/examples-03.log','1/campaign-report.json','2/integration_result.json','3/integration_result.json'],
    'bindings-n1': ['0/g1.json','1/existing_target_bindings.json','1/integration_result.json','2/existing_target_bindings.json','2/integration_result.json','3/integration_result.json','4/g1-cli-repeat.json','5/guard-fixture-tests.log','6/oracle-tests.log','7/native-before.json','8/native-after.json'],
    'bindings-n2': ['0/power.json','1/existing_target_bindings.json','1/integration_result.json'],
    'installed-negative': ['0/receipt.json','1/input-integrity-receipt.json'],
    'installed-lifecycle': ['0/lifecycle.log']+['1/'+p for p in ['install.json','verify.json','remove.json','final-inventory.json','identity-before.json','identity-after.json','identity-final.json','removed-acquisition-paths.txt','managed-before.json','managed-before.pip-report.json','release-descriptor.json','project-execution.json','verification-execution.json','project-integration-result.json','verification-integration-result.json','obsw-srdb-contribution-manifest.json','verification-projection-plan.json']],
    'release-proof': ['0/release-proof.log']+['1/'+p for p in ['adapter-release.json','adapter-project-lock.json','before-check.json','install-from-lock.json','managed-install.json','managed-install.pip-report.json','after-check.json','second-install-from-lock.json','verify.json','remove.json','final-inventory.json']],
    'reproducibility': ['0/reproducibility.json'],
}
MANAGED_GROUP = {'installed-id-311':0,'installed-id-312':0,'historical-obsw':2,'historical-svf':2,
                 'examples-01':2,'examples-02':2,'examples-03':4,'bindings-n1':9,'bindings-n2':2,
                 'installed-negative':4}
for gate, group in MANAGED_GROUP.items():
    REQUIRED.setdefault(gate, []).extend(f'{group}/{p}' for p in MANAGED)
REJECTIONS = ('occupied','sentinel','nested','protected-openobsw','protected-opensvf','missing-parent','alias')
REQUIRED['bindings-n1'] += [f'4/{n}.json' for n in (*REJECTIONS,'fresh-malformed')]


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def unique(pairs):
    d = {}
    for key, value in pairs:
        need(key not in d, 'duplicate JSON key: '+key)
        d[key] = value
    return d


def load(p):
    return json.loads(Path(p).read_text(), object_pairs_hook=unique)


def sha(p):
    with Path(p).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def safe(s):
    p = PurePosixPath(s)
    return bool(s and '\\' not in s and not p.is_absolute() and '..' not in p.parts and p.as_posix() == s and s != '.')


def files(root):
    need(root.is_dir() and not root.is_symlink(), 'missing evidence directory')
    result = set()
    for p in root.rglob('*'):
        need(not p.is_symlink() and (p.is_dir() or p.is_file()), 'unsafe evidence entry')
        if p.is_file():
            result.add(p.relative_to(root).as_posix())
    return result


def source(r, expected):
    need(all(r.get(k) == v for k,v in expected.items()), 'wrong repository/workflow/run/attempt/source')


def scheduler(rows, needs, run, expected):
    need(set(needs) == set(JOBS) and all(v['result']=='success' for v in needs.values()), 'required needs failed/missing')
    need(str(run['id']) == expected['run_id'] and str(run['run_attempt']) == expected['run_attempt']
         and run['name'] == expected['workflow'] and run['path'].split('@')[0] == '.github/workflows/ci.yml', 'wrong workflow run')
    need(run['repository']['full_name'] == expected['repository'], 'wrong scheduler repository')
    matched = {}
    ids = set()
    for row in rows:
        name = row['name']
        if name == 'qualification-summary':
            continue
        need(name in JOBS and name not in matched and row['id'] not in ids, 'unknown/duplicate scheduler job')
        need(str(row['run_id'])==expected['run_id'] and row['run_attempt']==int(expected['run_attempt'])
             and row['head_sha']==run['head_sha'], 'wrong scheduler attempt/source')
        need(row['status']=='completed' and row['conclusion']=='success', 'scheduler did not succeed: '+name)
        matches = [s for s in row['steps'] if s['name']==STEPS[name]]
        need(len(matches)==1 and matches[0]['status']=='completed' and matches[0]['conclusion']=='success', 'required step did not execute: '+name)
        matched[name]=row['id']; ids.add(row['id'])
    need(set(matched)==set(JOBS), 'missing scheduler jobs')
    return matched


def producer(root, expected):
    r=load(root/'producer.json'); source(r,expected)
    need(r['producer_job']=='canonical-build' and r['artifact']==f"of-candidate-{expected['run_id']}-{expected['run_attempt']}", 'wrong producer')
    name=r['filename']; need(safe(name) and '/' not in name and name.endswith('.whl'), 'unsafe candidate filename')
    need(files(root)=={name,'producer.json','adapter-release.json','SHA256SUMS'}, 'producer inventory')
    need(sha(root/name)==r['sha256'] and (root/name).stat().st_size==r['size'] and r['size']>0, 'producer wheel mismatch')
    d=load(root/'adapter-release.json')
    need(sha(root/'adapter-release.json')==r['descriptor_sha256'] and len(d['artifacts'])==1 and d['artifacts'][0]['filename']==name and d['artifacts'][0]['sha256']==r['sha256'] and d['artifacts'][0]['size']==r['size'] and d['integration_package']['sha256']==r['manifest_sha256'], 'producer descriptor mismatch')
    need((root/'SHA256SUMS').read_text().splitlines()==[f"{r['sha256']}  {name}",f"{r['descriptor_sha256']}  adapter-release.json"], 'producer seal mismatch')
    return r


def verified(report, instance):
    need(report['instance_id']==instance and all(report[k]['status']=='PASS' for k in VERIFY), 'Manager verification mismatch')


def managed(g, group, p):
    d=g/str(group); install=load(d/'install.json'); instance=install['instance_id']
    need(bool(instance) and install['artifact_sha256']==p['sha256'] and install['manifest_sha256']==p['manifest_sha256'] and install['release_descriptor_sha256']==p['descriptor_sha256'], 'installed candidate mismatch')
    for name in ('verify.json','verify-final.json'):
        verified(load(d/name),instance)
    removed=load(d/'remove.json')
    need(all(removed[k]==install[k] for k in ('instance_id','artifact_sha256','manifest_sha256','release_descriptor_sha256')) and load(d/'final-inventory.json')==[], 'wrong removal/inventory')
    installed=load(d/'installed.json')['distributions']
    need(installed[ADAPTER]['wheel_sha256']==p['sha256'] and installed['orbitfabric']['wheel_sha256']==PROVENANCE['core_wheel_sha256'], 'installed wheel/Core mismatch')
    return instance


def succeeded(g, path, operation):
    r=load(g/path)
    need(r['result']=='succeeded' and r['operation']['id']==operation, 'unexpected historical result')


def semantic(g, gate, p, instance, receipt, group, lane):
    r=load(g/receipt); d=g/str(group); o=r['semantic_oracle']
    need(r['decision']=='GUARDED_EXECUTION_PASS' and r['returncode']==0 and r['instance_id']==instance and r['wheel_sha256']==p['sha256'] and r['descriptor_sha256']==p['descriptor_sha256'] and r['manifest_sha256']==p['manifest_sha256'], 'guard receipt mismatch')
    need(r['oracle_archive_sha256']==PROVENANCE['oracle_sha256'] and r['guard_sha256']==sha(ROOT/'tools/guarded_execution/guarded_execution.py') and r['runner_sha256']==sha(ROOT/'tools/guarded_execution/supported_runner.py'), 'guard/oracle identity mismatch')
    need(o['decision']=='SEMANTIC_ORACLE_PASS' and o['lane']==lane and o['wheel_sha256']==p['sha256'], 'oracle mismatch')
    for key,name in [('binding_sha256','existing_target_bindings.json'),('result_sha256','integration_result.json')]:
        need(r[key]==o[key]==sha(d/name), 'guard artifact mismatch')
    succeeded(g, f'{group}/integration_result.json','existing_target_bindings')
    return r


def gate_check(g, gate, job, expected, p):
    r=load(g/'gate.json'); source(r,expected)
    need(r['gate']==gate and r['job_key']==job and r['status']=='PASS', 'wrong gate receipt')
    need(('candidate' not in r if gate in SOURCE_ONLY else r['candidate']==p), 'wrong gate candidate association')
    need(r['assertion_ids']==GRAPH['assertion_ids'][gate], 'missing/duplicate assertion IDs')
    sealed=r['evidence']; need(isinstance(sealed,dict) and set(sealed)==files(g)-{'gate.json'}, 'evidence inventory mismatch')
    need(set(REQUIRED[gate])|{'environment.json','host-pip-report.json','host-freeze.txt'} <= set(sealed), 'missing required evidence')
    for name, row in sealed.items():
        need(safe(name) and row['size']==(g/name).stat().st_size and row['sha256']==sha(g/name), 'evidence hash/size mismatch: '+name)
    env=load(g/'environment.json'); source(env,expected)
    py='312' if gate.endswith('-312') else '311'
    role='source' if gate.startswith('source-') else 'native' if job=='historical-native-and-examples' else 'host'
    need(env['role']==role and env['python'].startswith('3.'+py[1:]+'.') and env['core_source_sha256']==PROVENANCE['core_source_sha256'] and env['core_wheel_sha256']==PROVENANCE['core_wheel_sha256'], 'wrong dependency environment')
    for key,role_name in [('role_inventory',role),('build_inventory','build'),('managed_inventory','managed')]:
        need(env[key]==load(POLICY/f'{role_name}-{py}.json'), 'dependency inventory drift')
    if job=='historical-native-and-examples':
        need({'native-freeze.txt','native-toolchain.txt'} <= set(sealed), 'missing native environment evidence')
    if job in ('historical-native-and-examples','bindings-and-negatives'):
        need(load(g/'native-pins.json')==(HIST if job=='historical-native-and-examples' else NEW), 'native pin mismatch')
    instance=managed(g,MANAGED_GROUP[gate],p) if gate in MANAGED_GROUP else None
    if gate=='canonical-build':
        need(load(g/'0/producer.json')==p,'producer receipt mismatch')
    elif gate.startswith('source-'):
        import xml.etree.ElementTree as ET
        suites=list(ET.parse(g/'3/pytest.xml').getroot().iter('testsuite'))
        need(suites and sum(int(s.get('tests','0')) for s in suites)>0 and all(int(s.get(k,'0'))==0 for s in suites for k in ('failures','errors')), 'pytest evidence failed/empty')
    elif gate in ('historical-obsw','historical-svf'):
        n='openobsw' if gate.endswith('obsw') else 'opensvf'; v=load(g/'1/target-acceptance.json')
        need(v['status']=='PASS' and v[n+'_commit']==HIST[n], 'historical acceptance mismatch')
        succeeded(g,'1/integration-result.json','project' if n=='openobsw' else 'verification_projection')
    elif gate=='examples-01':
        succeeded(g,'1/project-output/integration_result.json','project')
    elif gate=='examples-02':
        succeeded(g,'1/verification-output/integration_result.json','verification_projection')
    elif gate=='examples-03':
        succeeded(g,'2/integration_result.json','project'); succeeded(g,'3/integration_result.json','verification_projection')
        c=load(g/'1/campaign-report.json'); steps=c['results'][0]['steps']
        need(c['n_procedures']==1 and c['n_inconclusive']==0 and c['pass_rate']==1.0 and c['results'][0]['verdict']=='PASS' and len(steps)==4 and all(s['verdict']=='PASS' for s in steps),'closed-loop verdict mismatch')
    elif gate=='bindings-n1':
        a=semantic(g,gate,p,instance,'0/g1.json',1,'g1'); b=semantic(g,gate,p,instance,'4/g1-cli-repeat.json',2,'g1')
        need(a['binding_sha256']==b['binding_sha256'] and a['result_sha256']==b['result_sha256'] and load(g/'7/native-before.json')==load(g/'8/native-after.json'), 'repeat/native preservation mismatch')
        for n in REJECTIONS:
            q=load(g/f'4/{n}.json'); need(q['decision']=='GUARD_REJECTED' and q['stage']=='PREFLIGHT' and q['dispatch_count']==0, 'guard preflight mismatch')
        q=load(g/'4/fresh-malformed.json'); need(q['decision']=='GUARD_REJECTED' and q['stage']=='ADAPTER_FAILED' and q['dispatch_count']==1 and load(g/'3/integration_result.json')['result']=='failed','guard failure mismatch')
    elif gate=='bindings-n2':
        semantic(g,gate,p,instance,'0/power.json',1,'power')
    elif gate=='installed-negative':
        y=load(g/'0/receipt.json'); n=load(g/'1/input-integrity-receipt.json')
        yaml_cases={(op,c,t) for op in ('project','verification_projection') for c in
                    ('complex-sequence','complex-mapping','nested-complex','duplicate','nested-duplicate','nonmapping','malformed') for t in ('fresh','rerun')}
        native_cases=set('profile-malformed profile-nonmapping profile-duplicate profile-nested-duplicate wrong-pin wrong-root obsw-staged obsw-compensating obsw-unstaged obsw-mode obsw-hidden-index svf-staged svf-unstaged native-git-clean-raw-drift native-malformed native-duplicate native-nested-duplicate native-nonmapping native-invalid-shape native-pinned-symlink native-untracked-substitution'.split())
        need(y['wheel_sha256']==n['wheel_sha256']==p['sha256'] and {(c['operation'],c['case'],c['attempt']) for c in y['cases']}==yaml_cases and len(y['cases'])==28 and n['case_count']==21 and set(n['cases'])==native_cases and n['positive_native_roots_preserved'] is True,'negative case inventory mismatch')
        for c in y['cases']:
            label=f"{c['operation']}-{c['case']}-{c['attempt']}"
            need(c['result_sha256']==sha(g/f'0/attempts/{label}/integration_result.json'), 'YAML negative result mismatch')
        for label,c in n['cases'].items():
            need(c['result_sha256']==sha(g/f'3/{label}/output/integration_result.json'), 'native negative result mismatch')
    elif gate=='installed-lifecycle':
        i=load(g/'1/install.json'); instance=i['instance_id']; q=load(g/'1/identity-before.json')
        need(sha(g/'1/release-descriptor.json')==i['release_descriptor_sha256']==p['descriptor_sha256'] and i['artifact_sha256']==q['wheel_sha256']==p['sha256'] and i['manifest_sha256']==p['manifest_sha256'] and q['instance_id']==instance and q==load(g/'1/identity-after.json')==load(g/'1/identity-final.json'), 'source-independent identity mismatch')
        verified(load(g/'1/verify.json'),instance)
        need(load(g/'1/remove.json')['instance_id']==instance and load(g/'1/final-inventory.json')==[],'lifecycle removal mismatch')
        for op,name in [('project','project'),('verification_projection','verification')]:
            succeeded(g,f'1/{name}-integration-result.json',op)
            report=load(g/f'1/{name}-execution.json'); need(report['instance_id']==instance and report['returncode']==0 and report['operation']==op and report['result']==load(g/f'1/{name}-integration-result.json'),'historical dispatch mismatch')
        c=load(g/'1/obsw-srdb-contribution-manifest.json'); v=load(g/'1/verification-projection-plan.json')
        need(c['mode']=='additive' and c['complete_srdb'] is False and any(x['binding']=='cmd.ping' and x['id']=='are_you_alive' for x in c['reused_targets']) and v['status']=='executable_subset' and v['accounting']['projected_source_actions']==1,'historical semantic regression')
    elif gate=='release-proof':
        need(sha(g/'1/adapter-release.json')==p['descriptor_sha256'],'release proof descriptor mismatch')
        q=load(g/'1/install-from-lock.json'); instance=q['installed_instance_id']; again=load(g/'1/second-install-from-lock.json')
        need(q['before_status']=='MISSING' and q['action']=='INSTALLED' and q['after_status']=='MATCH' and again['action']=='NOOP' and again['after_status']=='MATCH' and again['installed_instance_id'] is None,'release lifecycle mismatch')
        verified(load(g/'1/verify.json'),instance)
        need(load(g/'1/remove.json')['instance_id']==instance and load(g/'1/final-inventory.json')==[],'release removal mismatch')
    elif gate=='reproducibility':
        q=load(g/'0/reproducibility.json'); need(q['candidate']==p and q['rebuilt_sha256']==p['sha256'] and q['rebuilt_size']==p['size'],'rebuild mismatch')
    return {'gate':gate,'instance_id':instance,'receipt_sha256':sha(g/'gate.json'),'assertion_ids':r['assertion_ids']}


def aggregate(directory, expected, needs, run, jobs, artifacts):
    matched=scheduler(jobs,needs,run,expected)
    prefix=f"of-evidence-{expected['run_id']}-{expected['run_attempt']}-"
    candidate=f"of-candidate-{expected['run_id']}-{expected['run_attempt']}"
    names={candidate}|{prefix+j for j in JOBS}
    need({p.name for p in directory.iterdir()}==names,'wrong downloaded artifact inventory')
    current={}
    for a in artifacts:
        if a['name'] not in names: continue
        need(a['name'] not in current and not a['expired'] and a['size_in_bytes']>0 and a['workflow_run']['id']==int(expected['run_id']), 'invalid/duplicate Actions artifact')
        current[a['name']]=a['id']
    need(set(current)==names and len(set(current.values()))==len(names),'missing/duplicate artifact ID')
    p=producer(directory/candidate,expected); result=[]
    outputs=needs['canonical-build']['outputs']
    need(all(outputs.get(k)==p[k] for k in ('artifact','sha256','source_commit','source_tree','descriptor_sha256')), 'scheduler producer output mismatch')
    for job,gates in JOBS.items():
        d=directory/(prefix+job); g=d/'gates'
        need(g.is_dir() and {x.name for x in g.iterdir()}==set(gates),'missing/duplicate/unexpected gates: '+job)
        instances=set()
        for gate in gates:
            row=gate_check(g/gate,gate,job,expected,p)
            if row['instance_id']: instances.add(row['instance_id'])
            row.update(job_id=matched[job],artifact_id=current[prefix+job]); result.append(row)
        need(len(instances)<=1,'mixed instance within job')
    need(len(result)==len({r['gate'] for r in result})==16,'incomplete logical gates')
    return {'status':'PASS','scope':'adapter CI qualification only; not publication or PoC acceptance','source':expected,'producer':p,'producer_artifact_id':current[candidate],'scheduler_head_sha':run['head_sha'],'gates':result}


def api(path, key=None):
    args=['gh','api',path]
    if key: args+=['--paginate','--slurp']
    data=json.loads(subprocess.check_output(args,text=True),object_pairs_hook=unique)
    return [row for page in data for row in page[key]] if key else data


def main():
    expected={k:os.environ[v] for k,v in [('repository','GITHUB_REPOSITORY'),('workflow','GITHUB_WORKFLOW'),('run_id','GITHUB_RUN_ID'),('run_attempt','GITHUB_RUN_ATTEMPT')]}
    expected['source_commit']=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    expected['source_tree']=subprocess.check_output(['git','rev-parse','HEAD^{tree}'],text=True).strip()
    need(expected['source_commit']==os.environ['GITHUB_SHA'],'acceptance checkout mismatch')
    base=f"repos/{expected['repository']}/actions/runs/{expected['run_id']}"
    run=api(f"{base}/attempts/{expected['run_attempt']}")
    jobs=api(f"{base}/attempts/{expected['run_attempt']}/jobs?per_page=100",'jobs')
    artifacts=api(f'{base}/artifacts?per_page=100','artifacts')
    result=aggregate(Path(sys.argv[1]),expected,json.loads(os.environ['NEEDS_JSON']),run,jobs,artifacts)
    Path(sys.argv[2]).write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print('ADAPTER CI ACCEPTANCE: PASS (16/16 logical gates)')


if __name__=='__main__':
    main()
