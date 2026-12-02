"""Synthetic scheduler/evidence mutations. Never treated as a product qualification."""
import json
import tempfile
import unittest
from pathlib import Path

import acceptance as a


def put(p, value):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(value if isinstance(value,str) else json.dumps(value))


def seal(g, receipt):
    receipt['evidence']={n:{'size':(g/n).stat().st_size,'sha256':a.sha(g/n)} for n in a.files(g)-{'gate.json'}}
    put(g/'gate.json',receipt)


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.d=Path(self.tmp.name)
        self.e={'repository':'OrbitFabric/test','workflow':'Adapter qualification','run_id':'123','run_attempt':'2','source_commit':'c'*40,'source_tree':'d'*40}
        self.run={'id':123,'run_attempt':2,'name':self.e['workflow'],'path':'.github/workflows/ci.yml','repository':{'full_name':self.e['repository']},'head_sha':'a'*40}
        self.jobs=[{'id':i,'name':j,'run_id':123,'run_attempt':2,'head_sha':self.run['head_sha'],'status':'completed','conclusion':'success','steps':[{'name':a.STEPS[j],'status':'completed','conclusion':'success'}]} for i,j in enumerate(a.JOBS,1)]
        self.needs={j:{'result':'success'} for j in a.JOBS}
        self.prefix='of-evidence-123-2-'; self.candidate='of-candidate-123-2'; c=self.d/self.candidate
        w=c/'candidate.whl'; put(w,'synthetic wheel (not executable)')
        self.p={**self.e,'producer_job':'canonical-build','artifact':self.candidate,'filename':w.name,'size':w.stat().st_size,'sha256':a.sha(w),'manifest_sha256':'m'*64}
        put(c/'adapter-release.json',{'artifacts':[{'filename':w.name,'size':self.p['size'],'sha256':self.p['sha256']}],'integration_package':{'sha256':self.p['manifest_sha256']}})
        self.p['descriptor_sha256']=a.sha(c/'adapter-release.json')
        put(c/'producer.json',self.p)
        self.needs['canonical-build']['outputs']={k:self.p[k] for k in ('artifact','sha256','source_commit','source_tree','descriptor_sha256')}
        put(c/'SHA256SUMS',f"{self.p['sha256']}  {w.name}\n{self.p['descriptor_sha256']}  adapter-release.json\n")
        self.artifacts=[{'id':i,'name':n,'expired':False,'size_in_bytes':1,'workflow_run':{'id':123}} for i,n in enumerate([self.candidate]+[self.prefix+j for j in a.JOBS],100)]
        for job,gates in a.JOBS.items():
            for gate in gates: self.make_gate(job,gate)

    def g(self,gate):
        j=next(j for j,gs in a.JOBS.items() if gate in gs)
        return self.d/(self.prefix+j)/'gates'/gate

    def make_gate(self,job,gate):
        g=self.g(gate); p=self.p; i='instance-'+job
        for f in a.REQUIRED[gate]: put(g/f,'fixture')
        py='312' if gate.endswith('-312') else '311'
        role='source' if gate.startswith('source-') else 'native' if job=='historical-native-and-examples' else 'host'
        env={**self.e,'python':'3.'+py[1:]+'.0 fixture','role':role,'core_source_sha256':a.PROVENANCE['core_source_sha256'],'core_wheel_sha256':a.PROVENANCE['core_wheel_sha256']}
        for key,rr in [('role_inventory',role),('build_inventory','build'),('managed_inventory','managed')]: env[key]=a.load(a.POLICY/f'{rr}-{py}.json')
        put(g/'environment.json',env); put(g/'host-pip-report.json',{}); put(g/'host-freeze.txt','fixture')
        if job=='historical-native-and-examples':
            put(g/'native-freeze.txt','fixture'); put(g/'native-toolchain.txt','fixture')
        if job in ('historical-native-and-examples','bindings-and-negatives'): put(g/'native-pins.json',a.HIST if job=='historical-native-and-examples' else a.NEW)
        verify={'instance_id':i,**{k:{'status':'PASS'} for k in a.VERIFY}}
        install={'instance_id':i,'artifact_sha256':p['sha256'],'manifest_sha256':p['manifest_sha256'],'release_descriptor_sha256':p['descriptor_sha256']}
        if gate in a.MANAGED_GROUP:
            h=g/str(a.MANAGED_GROUP[gate]); put(h/'install.json',install); put(h/'verify.json',verify); put(h/'verify-final.json',verify)
            put(h/'remove.json',install); put(h/'final-inventory.json',[])
            put(h/'installed.json',{'distributions':{a.ADAPTER:{'wheel_sha256':p['sha256']},'orbitfabric':{'wheel_sha256':a.PROVENANCE['core_wheel_sha256']}}})
        def success(path,op): put(g/path,{'result':'succeeded','operation':{'id':op}})
        def guard(path,group,lane):
            success(f'{group}/integration_result.json','existing_target_bindings'); put(g/f'{group}/existing_target_bindings.json',{'synthetic':lane})
            q={'decision':'GUARDED_EXECUTION_PASS','returncode':0,'instance_id':i,'wheel_sha256':p['sha256'],'descriptor_sha256':p['descriptor_sha256'],'manifest_sha256':p['manifest_sha256'],'oracle_archive_sha256':a.PROVENANCE['oracle_sha256'],'guard_sha256':a.sha(a.ROOT/'tools/guarded_execution/guarded_execution.py'),'runner_sha256':a.sha(a.ROOT/'tools/guarded_execution/supported_runner.py'),'binding_sha256':a.sha(g/f'{group}/existing_target_bindings.json'),'result_sha256':a.sha(g/f'{group}/integration_result.json')}
            q['semantic_oracle']={'decision':'SEMANTIC_ORACLE_PASS','lane':lane,**{k:q[k] for k in ('wheel_sha256','binding_sha256','result_sha256')}}; put(g/path,q)
        if gate=='canonical-build': put(g/'0/producer.json',p)
        elif gate.startswith('source-'): put(g/'3/pytest.xml','<testsuites><testsuite tests="1" failures="0" errors="0"/></testsuites>')
        elif gate in ('historical-obsw','historical-svf'):
            n='openobsw' if gate.endswith('obsw') else 'opensvf'; put(g/'1/target-acceptance.json',{'status':'PASS',n+'_commit':a.HIST[n]}); success('1/integration-result.json','project' if n=='openobsw' else 'verification_projection')
        elif gate=='examples-01': success('1/project-output/integration_result.json','project')
        elif gate=='examples-02': success('1/verification-output/integration_result.json','verification_projection')
        elif gate=='examples-03':
            success('2/integration_result.json','project'); success('3/integration_result.json','verification_projection'); put(g/'1/campaign-report.json',{'n_procedures':1,'n_inconclusive':0,'pass_rate':1.0,'results':[{'verdict':'PASS','steps':[{'verdict':'PASS'}]*4}]})
        elif gate=='bindings-n1':
            guard('0/g1.json',1,'g1'); guard('4/g1-cli-repeat.json',2,'g1'); put(g/'7/native-before.json',{}); put(g/'8/native-after.json',{})
            for n in a.REJECTIONS: put(g/f'4/{n}.json',{'decision':'GUARD_REJECTED','stage':'PREFLIGHT','dispatch_count':0})
            put(g/'4/fresh-malformed.json',{'decision':'GUARD_REJECTED','stage':'ADAPTER_FAILED','dispatch_count':1}); put(g/'3/integration_result.json',{'result':'failed'})
        elif gate=='bindings-n2': guard('0/power.json',1,'power')
        elif gate=='installed-negative':
            rows=[]; native={}
            for op in ('project','verification_projection'):
                for c in ('complex-sequence','complex-mapping','nested-complex','duplicate','nested-duplicate','nonmapping','malformed'):
                    for t in ('fresh','rerun'):
                        f=g/f'0/attempts/{op}-{c}-{t}/integration_result.json'; put(f,{'result':'failed'}); rows.append({'operation':op,'case':c,'attempt':t,'result_sha256':a.sha(f)})
            for c in 'profile-malformed profile-nonmapping profile-duplicate profile-nested-duplicate wrong-pin wrong-root obsw-staged obsw-compensating obsw-unstaged obsw-mode obsw-hidden-index svf-staged svf-unstaged native-git-clean-raw-drift native-malformed native-duplicate native-nested-duplicate native-nonmapping native-invalid-shape native-pinned-symlink native-untracked-substitution'.split():
                f=g/f'3/{c}/output/integration_result.json'; put(f,{'result':'failed'}); native[c]={'result_sha256':a.sha(f)}
            put(g/'0/receipt.json',{'wheel_sha256':p['sha256'],'cases':rows}); put(g/'1/input-integrity-receipt.json',{'wheel_sha256':p['sha256'],'case_count':21,'cases':native,'positive_native_roots_preserved':True})
        elif gate=='installed-lifecycle':
            put(g/'1/release-descriptor.json',(self.d/self.candidate/'adapter-release.json').read_text())
            put(g/'1/install.json',install); q={'wheel_sha256':p['sha256'],'instance_id':i}
            for n in ('before','after','final'): put(g/f'1/identity-{n}.json',q)
            put(g/'1/verify.json',verify); put(g/'1/remove.json',{'instance_id':i}); put(g/'1/final-inventory.json',[])
            for op,n in [('project','project'),('verification_projection','verification')]: success(f'1/{n}-integration-result.json',op); put(g/f'1/{n}-execution.json',{'instance_id':i,'returncode':0,'operation':op,'result':a.load(g/f'1/{n}-integration-result.json')})
            put(g/'1/obsw-srdb-contribution-manifest.json',{'mode':'additive','complete_srdb':False,'reused_targets':[{'binding':'cmd.ping','id':'are_you_alive'}]}); put(g/'1/verification-projection-plan.json',{'status':'executable_subset','accounting':{'projected_source_actions':1}})
        elif gate=='release-proof':
            put(g/'1/adapter-release.json',(self.d/self.candidate/'adapter-release.json').read_text()); put(g/'1/install-from-lock.json',{'installed_instance_id':i,'before_status':'MISSING','action':'INSTALLED','after_status':'MATCH'}); put(g/'1/second-install-from-lock.json',{'installed_instance_id':None,'action':'NOOP','after_status':'MATCH'}); put(g/'1/verify.json',verify); put(g/'1/remove.json',{'instance_id':i}); put(g/'1/final-inventory.json',[])
        elif gate=='reproducibility': put(g/'0/reproducibility.json',{'candidate':p,'rebuilt_sha256':p['sha256'],'rebuilt_size':p['size']})
        r={**self.e,'job_key':job,'gate':gate,'status':'PASS','assertion_ids':a.GRAPH['assertion_ids'][gate]}
        if gate not in a.SOURCE_ONLY: r['candidate']=p
        seal(g,r)

    def check(self): return a.aggregate(self.d,self.e,self.needs,self.run,self.jobs,self.artifacts)
    def edit(self,gate,file,mutate,reseal=True):
        g=self.g(gate); f=g/file; r=a.load(f); mutate(r); put(f,r)
        if reseal and file!='gate.json': seal(g,a.load(g/'gate.json'))
    def reject(self):
        with self.assertRaises((ValueError,KeyError,FileNotFoundError)): self.check()
    def test_success_fixture(self): self.assertEqual(len(self.check()['gates']),16)
    def test_missing_gate(self): (self.g('source-311')/'gate.json').unlink(); self.reject()
    def test_duplicate_gate(self): (self.g('source-311').parent/'extra').mkdir(); self.reject()
    def test_assertions(self): self.edit('source-311','gate.json',lambda r:r['assertion_ids'].append(r['assertion_ids'][0])); self.reject()
    def test_failed_scheduler(self): self.jobs[0]['conclusion']='failure'; self.reject()
    def test_cancelled_scheduler(self): self.jobs[0]['conclusion']='cancelled'; self.reject()
    def test_skipped_step(self): self.jobs[0]['steps'][0]['conclusion']='skipped'; self.reject()
    def test_missing_job(self): self.jobs.pop(); self.reject()
    def test_duplicate_job(self): self.jobs.append(self.jobs[0]); self.reject()
    def test_attempt(self): self.edit('bindings-n1','gate.json',lambda r:r.update(run_attempt='1')); self.reject()
    def test_source(self): self.edit('source-311','gate.json',lambda r:r.update(source_tree='bad')); self.reject()
    def test_wheel(self): self.edit('bindings-n1','gate.json',lambda r:r['candidate'].update(sha256='bad')); self.reject()
    def test_pin(self): self.edit('bindings-n1','native-pins.json',lambda r:r.update(openobsw='bad')); self.reject()
    def test_instance(self): self.edit('bindings-n1','0/g1.json',lambda r:r.update(instance_id='bad')); self.reject()
    def test_missing_producer(self): (self.d/self.candidate/'candidate.whl').unlink(); self.reject()
    def test_corrupt_producer(self): put(self.d/self.candidate/'candidate.whl','corrupt'); self.reject()
    def test_missing_evidence(self): (self.g('source-311')/'0/ruff.log').unlink(); self.reject()
    def test_rehashed_missing_evidence(self): g=self.g('source-311'); (g/'0/ruff.log').unlink(); seal(g,a.load(g/'gate.json')); self.reject()
    def test_corrupt_evidence(self): put(self.g('source-311')/'0/ruff.log','corrupt'); self.reject()
    def test_escape(self): self.edit('source-311','gate.json',lambda r:r['evidence'].update({'../escape':{'size':0,'sha256':'bad'}})); self.reject()
    def test_truncated_receipt(self): put(self.g('source-311')/'gate.json','{'); self.reject()
    def test_repaired_historical_contribution(self): self.edit('installed-lifecycle','1/obsw-srdb-contribution-manifest.json',lambda r:r.update(mode='replacement',complete_srdb=True,reused_targets=[])); self.reject()
    def test_repaired_historical_plan(self): self.edit('installed-lifecycle','1/verification-projection-plan.json',lambda r:r.update(status='invalid_subset',accounting={'projected_source_actions':0})); self.reject()
    def test_producer_output(self): self.needs['canonical-build']['outputs']['sha256']='bad'; self.reject()
    def test_wrong_artifact_run(self): self.artifacts[0]['workflow_run']['id']=122; self.reject()
    def test_forged_pass(self): self.needs['source-311']['result']='skipped'; self.reject()


if __name__=='__main__': unittest.main()
