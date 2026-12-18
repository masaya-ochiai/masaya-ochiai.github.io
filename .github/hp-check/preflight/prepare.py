"""Run the real read-only audit, then create a distinct source tree for preview."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
from audit import audit, git, packet
from render import stage
from catalog import baseline
from confirmed import protect
import weekly
from sources import REPO, Public, require, Hold, DOIS, current_site

def dump(path,obj):
    with path.open('x',encoding='utf8') as f:
        json.dump(obj,f,ensure_ascii=False,indent=2,sort_keys=True)
        f.write('\n')

def cloud_settings(env,site,out):
    require(env.get('GITHUB_ACTIONS')=='true' and env.get('GITHUB_REPOSITORY')==REPO and
            env.get('GITHUB_REF')=='refs/heads/master' and
            (env.get('GITHUB_EVENT_NAME')=='workflow_dispatch' or weekly.scheduled(env)) and
            env.get('GITHUB_SHA')==git(site,'rev-parse','HEAD') and
            site==Path(env['GITHUB_WORKSPACE']).resolve() and
            out.is_relative_to(Path(env['RUNNER_TEMP']).resolve()),'cloud')
    skips=json.loads(env.get('HP_EXCLUSIONS',''))
    require(type(skips)==list and len(skips)<=500 and all(type(x)==str and 0<len(x)<=192 for x in skips),'settings')
    return skips

def prepare(site,out,mode,env=os.environ,net=None):
    site,out=site.resolve(),out.resolve()
    require(not out.exists() and not out.is_relative_to(site) and git(site,'branch','--show-current')=='master','destination')
    root=Path(__file__).resolve().parents[1]
    cloud=mode=='cloud'
    cache=None
    if cloud:
        skipped=cloud_settings(env,site,out)
        enabled=env.get('HP_ORCID_WINDOW')=='open' and env.get('HP_ORCID_PERSONAL')=='true'
    else:
        require(site==current_site() and out.parent==root.parent/'work' and
                not env.get('GITHUB_ACTIONS'),'private')
        cache=root/'orcid-public.json' if mode=='local' else None
        skipped=json.loads((root/'exclusions.json').read_text(encoding='utf8'))
        require(type(skipped)==list and all(type(x)==str for x in skipped),'settings')
        enabled=False
    collected=[]
    r=audit(site,net or Public(),cache,skipped,cloud=enabled,collect=lambda *args:collected.append(args))
    require(not git(site,'status','--porcelain') and git(site,'rev-parse','HEAD')==r['head'],'conflict')
    if cloud:
        blocked=(not enabled or r['orcid']!='live' or r['outcome']=='blocked' or
                 any(k in ('orcid','crossref') for k,_ in r['diff']['hold']))
        if blocked:
            # The result job may report diagnostics. It cannot request a build or write.
            r['outcome']='blocked'
            trial=packet(r,env['GITHUB_RUN_ID'],env['GITHUB_RUN_ATTEMPT'])
            trial.update(added=0,changed=0,resolved=[])
            out.mkdir()
            dump(out/'trial.json',trial)
            return r
    require(r['outcome']!='blocked' and len(collected)==1,'blocked')
    out.mkdir()
    changed=stage(site,out/'source',*collected[0])
    protect(*baseline(out/'source'))
    require(changed==r['projection']['impact'] and git(site,'rev-parse','HEAD')==r['head'] and
            not git(site,'status','--porcelain'),'conflict')
    hashes={p:hashlib.sha256((out/'source'/p).read_bytes()).hexdigest() for p in changed}
    manifest=dict(head=r['head'],files=hashes)
    dump(out/'manifest.json',manifest)
    if cloud:
        trial=packet(r,env['GITHUB_RUN_ID'],env['GITHUB_RUN_ATTEMPT'])
        if env.get('HP_MODE')=='apply':
            # Resolve only the original access issue for a now fully confirmed known target.
            confirmed=set().union(*(r['diff'][k] for k in ('add','move','update','same')))
            held={name for name,_ in r['diff']['hold']}
            # A corroborated record is stable, but a blocked publisher is not a reopened page.
            held.update(x['target'] for x in trial['alternate'])
            trial['resolved']=[{'target':name,'code':'access'} for name in sorted(confirmed-held) if name in DOIS]
        dump(out/'trial.json',trial)
    else:
        dump(out/'audit.json',r)
    return r

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('out',type=Path)
    p.add_argument('--mode',choices=['local','no-orcid','cloud'],default='no-orcid')
    p.add_argument('--site',type=Path,default=current_site())
    args=p.parse_args()
    try:
        result=prepare(args.site,args.out,args.mode)
        if args.mode=='cloud':
            trial=json.loads((args.out/'trial.json').read_text(encoding='utf8'))
            summary=weekly.summarize(trial,os.environ['GITHUB_RUN_ID'])
            with open(os.environ['GITHUB_OUTPUT'],'a') as f:
                print('blocked='+str(result['outcome']=='blocked').lower(),file=f)
                print('summary='+summary,file=f)
        else:
            print(json.dumps(result['projection']))
    except Hold as e:
        raise SystemExit('Stopped: '+str(e)) from None
    except Exception:
        raise SystemExit('Stopped: incomplete audit or filesystem conflict') from None
