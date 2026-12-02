"""Check real installed distribution inventory and wheel-owned bytes, no external dependencies."""
import base64
import hashlib
import importlib.metadata as m
import json
import re
import sys
import sysconfig
import zipfile
from email.parser import BytesParser
from pathlib import Path


def canon(n): return re.sub(r'[-_.]+','-',n).lower()


def need(ok,msg):
    if not ok: raise RuntimeError(msg)


def main():
    expected=json.loads(Path(sys.argv[1]).read_text())
    prefix=Path(sys.prefix).resolve()
    found={}
    for d in m.distributions():
        n=canon(d.metadata['Name'])
        need(n not in found,'duplicate distribution: '+n)
        found[n]=d
    bootstrap=json.loads(Path(sys.argv[3]).read_text())
    need(set(found)==set(expected)|set(bootstrap), 'unexpected installed closure')
    for name,version in bootstrap.items():
        if name not in expected: need(found[name].version==version,'venv bootstrap mismatch: '+name)
    rows={}
    for n,w in sorted(expected.items()):
        d=found[n]; p=Path(w)
        with zipfile.ZipFile(p) as z:
            mn,=[x for x in z.namelist() if x.count('/')==1 and x.endswith('.dist-info/METADATA')]
            md=BytesParser().parsebytes(z.read(mn))
            need(d.version==md['Version'] and canon(md['Name'])==n,'installed metadata identity: '+n)
            count=0
            for name in z.namelist():
                if name.endswith('/') or name.endswith('.dist-info/RECORD'): continue
                if '.data/' in name:
                    # Wheels used here normally store package files at top level. Do not silently skip relocated members.
                    rel=name.split('.data/',1)[1]; role,sub=rel.split('/',1)
                    need(role in ('purelib','platlib','data','scripts'),'unsupported wheel data role: '+name)
                    dest=Path(sysconfig.get_path(role))/sub
                    data=z.read(name)
                    if role=='scripts' and data.startswith(b'#!python'):
                        # pip rewrites the interpreter shebang. RECORD validation below covers the installed bytes.
                        need(dest.resolve().is_relative_to(prefix) and dest.is_file() and dest.read_bytes().split(b'\n',1)[1]==data.split(b'\n',1)[1], 'installed script body drift: '+name)
                        count+=1; continue
                else:
                    dest=Path(d.locate_file(name))
                need(dest.resolve().is_relative_to(prefix) and dest.is_file() and dest.read_bytes()==z.read(name),'installed wheel member mismatch: '+n+': '+name)
                count+=1
            # RECORD hashes are checked for installed files (including generated launchers).
            for f in d.files or ():
                if f.hash is None: continue
                dest=Path(d.locate_file(f))
                need(dest.resolve().is_relative_to(prefix) and dest.is_file(),'installed RECORD path outside/missing: '+str(dest))
                actual=base64.urlsafe_b64encode(hashlib.new(f.hash.mode,dest.read_bytes()).digest()).decode().rstrip('=')
                need(actual==f.hash.value and (f.size is None or f.size==dest.stat().st_size),'installed RECORD mismatch: '+str(dest))
        rows[n]={'version':d.version,'wheel_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'wheel_members_verified':count,'direct_url':json.loads(d.read_text('direct_url.json') or 'null')}
    core=rows.get('orbitfabric',{}).get('direct_url')
    if 'orbitfabric-openobsw-opensvf-adapter' in rows:
        need(core and core['url'].split('#')[0]=='https://github.com/OrbitFabric/orbitfabric/archive/4377d6656c62aa1dc19a7ed81d2de872b6b22ccd.zip' and core['archive_info']['hashes']['sha256']=='c4b83a8383fe295bf9b208879eb7ec81d1716be753a2b2dbc4152e25773db721','managed Core provenance mismatch')
        a=rows['orbitfabric-openobsw-opensvf-adapter']; need(a['direct_url']['archive_info']['hashes']['sha256']==a['wheel_sha256'],'adapter direct origin mismatch')
    if 'orbitfabric' in rows:
        import orbitfabric
        need(Path(orbitfabric.__file__).resolve().is_relative_to(prefix),'Core import shadow')
    Path(sys.argv[2]).write_text(json.dumps({'python':sys.version,'prefix':str(prefix),'pip':found['pip'].version,'distributions':rows},sort_keys=True,indent=2)+'\n')
    print('Exact installed wheel members and RECORD checks: PASS')

if __name__=='__main__': main()
