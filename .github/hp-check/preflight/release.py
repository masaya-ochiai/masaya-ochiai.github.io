"""Trusted Actions entry points. Local callers can only validate or simulate."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from audit import git
from catalog import baseline, site_checks, norm
from plan import parse_article, FIELDS
from prepare import dump
from confirmed import protect
import weekly
from render import inventory, LIST, SERVICE, MAP
from sources import REPO, Public, require, Hold

SHA=re.compile('[0-9a-f]{40}')
PAGE=re.compile(r'_publications/\d{4}-\d\d-\d\d-[a-z0-9]+(?:-[a-z0-9]+)*\.md')
MESSAGE='Update verified publications and peer review'
OWNER=REPO.split('/')[0]

def digest(manifest):
    return hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def check_manifest(m,head,files):
    require(SHA.fullmatch(head) and set(m)=={'head','files'} and m['head']==head,'conflict')
    require(m['files']==files and len(files)<=100,'manifest')
    for path,value in files.items():
        require((path in (LIST,MAP,SERVICE) or PAGE.fullmatch(path)) and
                re.fullmatch('[0-9a-f]{64}',value),'path')
    require((LIST in files)==any(PAGE.fullmatch(x) for x in files) and
            (MAP not in files or LIST in files),'scope')

def approve(m,head,files,approval):
    check_manifest(m,head,files)
    require(files and approval in (digest(m),'continuous-v1'),'unapproved')

def trusted(env,head,step=None):
    manual=env.get('GITHUB_EVENT_NAME')=='workflow_dispatch'
    scheduled=step in ('window','bundle','commit','result') and weekly.scheduled(env)
    require(env.get('GITHUB_ACTIONS')=='true' and env.get('GITHUB_REPOSITORY')==REPO and
            env.get('GITHUB_REF')=='refs/heads/master' and (manual or scheduled)
            and env.get('GITHUB_SHA')==head and SHA.fullmatch(head) and env.get('HP_ENABLED')=='true' and
            env.get('HP_PAUSED')=='false' and env.get('GITHUB_RUN_ATTEMPT')=='1','inactive')
    if step in ('window','bundle','commit','result'):
        require(scheduled or (manual and env.get('HP_PURPOSE') in ('connect','confirm') and
                env.get('GITHUB_ACTOR')==OWNER and env.get('HP_MODE') in ('apply','dry-run')),'trigger')

def gh(path,body=None):
    require(path.startswith('/actions/'),'api')
    command=['gh','api','repos/'+REPO+path,'-H','X-GitHub-Api-Version: 2026-03-10']
    if body is not None:
        command+=['--method','POST','--input','-']
    response=subprocess.run(command,input=json.dumps(body) if body is not None else None,
                            capture_output=True,text=True,timeout=30,check=True)
    return json.loads(response.stdout)

def window(runs,run_id,now,purpose='weekly',request=None):
    # Weekly cadence is local policy. Connection and confirmation have distinct keys.
    require(purpose in ('weekly','connect','confirm'),'purpose')
    require(len(runs['workflow_runs'])==runs['total_count']<=100,'history')
    seen=False
    for r in runs['workflow_runs']:
        if str(r['id'])==run_id:
            seen=True
            continue
        if request is not None:
            title=r['display_title']
            require(request=='manual' or not title.endswith('-'+request),'duplicate')
            if purpose!='weekly' or not title.startswith('hp-weekly-'):
                continue
        previous=dt.datetime.fromisoformat(r['created_at']).astimezone(now.tzinfo)
        require((now.date()-previous.date()).days>=7,'frequency')
    require(seen,'history')

def can_publish(site,head,code,env):
    purpose=env.get('HP_PURPOSE')
    approval=env.get('HP_APPROVAL','')
    if purpose=='confirm':
        return bool(re.fullmatch('[0-9a-f]{64}',code) and approval==code)
    if purpose!='weekly' or approval!='continuous-v1':
        return False
    first=env.get('HP_FIRST_RECORDED_SHA','')
    require(SHA.fullmatch(first) and git(site,'merge-base',first,head)==first and
            git(site,'log','-1','--format=%s',first)==MESSAGE and
            git(site,'log','-1','--format=%an',first)=='github-actions[bot]','first-release')
    return True

def awaiting_confirmation(trial,head):
    require(trial['added']+trial['changed']>0 and not trial['verified'] and trial['outcome']!='blocked','counts')
    return dict(trial,mode='apply',deployed_sha=head,verified=True,outcome='review',added=0,changed=0,
                resolved=[],holds=trial['holds']+[dict(target='site',code='approval')])

def confirm_articles(rows,paths,net):
    # Recheck just the changed articles after delivery. Do not retry denied requests
    # as if they were Pages propagation delays or silently accept changed metadata.
    by_file={r['file']:r for r in rows.values() if r['status']=='published'}
    for path in sorted(set(paths)):
        require(PAGE.fullmatch(path) and path in by_file,'article')
        row=by_file[path]
        data,url=net.resolve(row['doi'])
        article=parse_article(data,url,row['doi'],net)
        require(article['published'] is True and article['doi']==row['doi'] and
                article['stage']==row['stage'] and article['date']==row['date'] and
                article['authors']==row['authors'] and norm(article['title'])==norm(row['title']) and
                norm(article['venue'])==norm(row['venue']) and
                all(not article.get(k) or article[k]==row.get(k) for k in FIELDS) and
                all(not row.get(k) or row[k]==article.get(k) for k in ('volume','issue','pages','article')),
                'publisher')

def live(site,sha,net=None,wait=time.sleep,paths=()):
    net=net or Public()
    rows,_=baseline(site)
    for delay in (0,30,90):
        if delay:
            wait(delay)
        if all(v=='ok' for v in site_checks(site,rows,net,sha).values()):
            confirm_articles(rows,paths,net)
            return True
    raise Hold('verification')

def finish(trial,sha,mode,verified):
    require(mode in ('published','unchanged') and verified is True and SHA.fullmatch(sha)
            and trial['mode']=='dry-run' and not trial['verified'] and trial['outcome']!='blocked','unverified')
    changed=trial['added']+trial['changed']>0
    require((mode=='published')==changed,'counts')
    return dict(trial,mode='apply',verified=True,deployed_sha=sha,
                outcome='review' if trial['holds'] else ('changes' if changed else 'unchanged'))

def changes(site,source):
    a,b=inventory(site),inventory(source)
    require(a.keys()<=b.keys(),'deletion')
    return {k:v for k,v in b.items() if a.get(k)!=v}

def bundle(site,root,head):
    m=json.loads((root/'manifest.json').read_text())
    delta=changes(site,root/'source')
    check_manifest(m,head,delta)
    dst=root/'handoff'
    dst.mkdir()
    dump(dst/'manifest.json',m)
    for path in delta:
        (dst/path).parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(root/'source'/path,dst/path)
    return digest(m)

def current(site,expected):
    require(git(site,'remote','get-url','origin').removesuffix('.git')=='https://github.com/'+REPO
            and git(site,'branch','--show-current')=='master' and git(site,'rev-parse','HEAD')==expected and
            not git(site,'status','--porcelain'),'conflict')
    remote=git(site,'ls-remote','--exit-code','origin','refs/heads/master')
    require(remote.split()==[expected,'refs/heads/master'],'remote')

def parent_change(site,head,approved):
    require(git(site,'log','-1','--format=%s',head)==MESSAGE,'ownership')
    parents=git(site,'rev-list','--parents','-n','1',head).split()
    require(len(parents)==2,'parent')
    diff=git(site,'diff','--name-status','--no-renames',parents[1],head).splitlines()
    require(diff and all(l.startswith(('M\t','A\t')) for l in diff),'scope')
    files={l[2:]:hashlib.sha256((site/l[2:]).read_bytes()).hexdigest() for l in diff}
    approve(dict(head=parents[1],files=files),parents[1],files,approved)
    return parents[1]

def restore_allowed(sha,tip,approved,broken):
    require(SHA.fullmatch(sha) and sha==tip==approved and broken=='confirmed','recovery')

def publish_request(sha):
    # A fresh dispatch is essential. Pages must see the actual pushed commit as github.sha.
    response=gh('/actions/workflows/hp-publish.yml/dispatches',
                {'ref':'master','inputs':{'expected':sha}})
    run=response.get('workflow_run_id')
    require(type(run)==int and run>0,'dispatch')
    for _ in range(100):
        time.sleep(15)
        state=gh('/actions/runs/'+str(run))
        require(state['head_sha']==sha and state['head_branch']=='master' and
                state['path']=='.github/workflows/hp-publish.yml' and
                state['event']=='workflow_dispatch','dispatch')
        if state['status']=='completed':
            require(state['conclusion']=='success','deployment')
            return
    raise Hold('timeout')

def proven_breakage(site,sha,net=None,wait=time.sleep):
    """Only a reproducible defect confined to a newly created article is attributable.
    No rollback for DNS, failed build, pending delivery, third-party DOI or old pages.
    """
    rows,pairs=baseline(site)
    protect(rows,pairs)
    added=set(git(site,'diff','--name-only','--diff-filter=A','--no-renames',sha+'^',sha).splitlines())
    affected={r['path'] for r in rows.values() if r['file'] in added and PAGE.fullmatch(r['file'])}
    require(affected,'unconfirmed')
    net=net or Public()
    previous=None
    for delay in (0,30,90):
        if delay:
            wait(delay)
        current(site,sha)
        checks=site_checks(site,rows,net,sha)
        bad={k:v for k,v in checks.items() if v!='ok'}
        require(checks.get('github')=='ok' and checks.get('/publications/')=='ok' and
                bad and bad.keys()<=affected and set(bad.values())<={'citation','links'} and
                (previous is None or previous==bad),'unconfirmed')
        previous=bad
    current(site,sha)

def restore_tree(site,head,parent,change):
    current(site,head)
    change('revert','--no-commit',head)
    require(git(site,'write-tree')==git(site,'rev-parse',parent+'^{tree}'),'recovery')
    return 'Restore last verified site after '+head

def send(site,head,change,message,approval=None):
    change('-c','user.name=github-actions[bot]','-c','user.email=github-actions[bot]@users.noreply.github.com','commit','-m',message)
    sha=git(site,'rev-parse','HEAD')
    require(git(site,'rev-parse','HEAD^')==head and not git(site,'status','--porcelain'),'conflict')
    if approval:
        parent_change(site,sha,approval)
    require(git(site,'ls-remote','origin','refs/heads/master').split()==[head,'refs/heads/master'],'conflict')
    change('push','origin','HEAD:refs/heads/master')
    current(site,sha)
    return sha

def commit(site,root,head,env,rollback=False):
    trusted(env,head,'rollback' if rollback else 'commit')
    if not rollback:
        require(env.get('HP_MODE')=='apply' and can_publish(site,head,env['HP_DIGEST'],env),'first-release')
    current(site,head)
    def change(*args):
        subprocess.run(['git','-C',str(site),*args],capture_output=True,check=True,timeout=90)
    approval=env['HP_APPROVAL']
    if rollback:
        restore_allowed(head,git(site,'rev-parse','HEAD'),env['HP_REVERT_SHA'],env['HP_BREAKAGE'])
        parent=parent_change(site,head,approval)
        message=restore_tree(site,head,parent,change)
    else:
        handoff=root/'handoff'
        m=json.loads((handoff/'manifest.json').read_text())
        files=inventory(handoff)
        files.pop('manifest.json')
        approve(m,head,files,approval)
        require(env['HP_DIGEST']==digest(m),'artifact')
        for filename in files:
            target=site/filename
            require(target.resolve().is_relative_to(site) and not target.is_symlink(),'path')
            shutil.copyfile(handoff/filename,target)
        protect(*baseline(site))
        change('add','--',*sorted(files))
        diff=git(site,'diff','--cached','--no-renames','--name-status').splitlines()
        require(all(l.startswith(('M\t','A\t')) for l in diff) and
                {l[2:] for l in diff}==set(files),'scope')
        message=MESSAGE
    sha=send(site,head,change,message,None if rollback else approval)
    try:
        publish_request(sha)
    except Hold as exc:
        if rollback or str(exc)!='deployment' or env.get('HP_AUTO_RESTORE')!='new-article-v1':
            raise
        require(parent_change(site,sha,approval)==head,'ownership')
        proven_breakage(site,sha)
        msg=restore_tree(site,sha,head,change)
        restored=send(site,sha,change,msg)
        publish_request(restored)
        current(site,restored)
        raise Restored(restored) from None
    current(site,sha)
    return sha

class Restored(Hold):
    def __init__(self,revision):
        super().__init__('restored-stop')
        self.revision=revision

def publishable(site,head,env):
    trusted(env,head)
    protect(*baseline(site))
    require(head==env.get('HP_EXPECTED'),'conflict')
    current(site,head)
    if env.get('HP_RECOVERY_AUTH')==head:
        # Individually approved retry of a verified recovery or manually reviewed structural commit.
        return
    parent=git(site,'rev-parse','HEAD^')
    if git(site,'log','-1','--format=%s')=='Restore last verified site after '+parent:
        require((parent==env.get('HP_REVERT_SHA') or
                (env.get('HP_AUTO_RESTORE')=='new-article-v1' and git(site,'log','-1','--format=%s',parent)==MESSAGE
                 and git(site,'log','-1','--format=%an')=='github-actions[bot]')) and
                git(site,'rev-parse','HEAD^{tree}')==git(site,'rev-parse','HEAD^^{tree}'),'recovery')
        return
    parent_change(site,head,env['HP_APPROVAL'])

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('step',choices=['window','bundle','commit','rollback','publishable','verify','result'])
    args=parser.parse_args()
    env=os.environ
    site=Path.cwd()
    head=git(site,'rev-parse','HEAD')
    trusted(env,head,args.step)
    root=Path(env['RUNNER_TEMP'])/'hp'
    require(site.resolve()==Path(env['GITHUB_WORKSPACE']).resolve() and not root.resolve().is_relative_to(site),'workspace')
    if args.step=='window':
        now=dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
        day=(now.date()-dt.timedelta(days=15)).isoformat()
        runs=gh('/actions/workflows/hp-check.yml/runs?branch=master&per_page=100&created=%3E%3D'+day)
        started=weekly.history(runs,env,now,gh)
        with open(env['GITHUB_OUTPUT'],'a') as f:
            print('started='+started,file=f)
    elif args.step=='bundle':
        current(site,head)
        code=bundle(site,root,head)
        changed=bool(json.loads((root/'manifest.json').read_text())['files'])
        authorized=changed and env.get('HP_MODE')=='apply' and can_publish(site,head,code,env)
        print('Candidate SHA-256',code)
        with open(env['GITHUB_OUTPUT'],'a') as f:
            print('digest='+code,'changed='+str(changed).lower(),sep='\n',file=f)
            print('authorized='+str(authorized).lower(),file=f)
    elif args.step in ('commit','rollback'):
        try:
            sha=commit(site,root,head,env,args.step=='rollback')
        except Restored as restored:
            with open(env['GITHUB_OUTPUT'],'a') as f:
                print('restored='+restored.revision,file=f)
            return
        with open(env['GITHUB_OUTPUT'],'a') as f:
            print('sha='+sha,file=f)
    elif args.step=='publishable':
        publishable(site,head,env)
    elif args.step=='verify':
        publishable(site,head,env)
        paths=[]
        if git(site,'log','-1','--format=%s',head)==MESSAGE:
            paths=git(site,'diff','--name-only','--no-renames',head+'^',head,'--','_publications/').splitlines()
        live(site,head,paths=paths)
        current(site,head)
    else:
        def recheck():
            current(site,head)
            live(site,head)
            current(site,head)
        report=weekly.outcome(env,head,recheck)
        stopped=weekly.decode(report)['state'] in weekly.STOP
        label=weekly.notice(report,env['GITHUB_RUN_ID'],env['HP_STARTED'])
        with open(env['GITHUB_OUTPUT'],'a') as f:
            print('report='+label,'stopped='+str(stopped).lower(),sep='\n',file=f)

if __name__=='__main__':
    try:
        main()
    except Hold as exc:
        raise SystemExit('HP stopped: '+str(exc)) from None
    except Exception:
        raise SystemExit('HP stopped: job failed. Check HEAD and Pages before retrying.') from None
