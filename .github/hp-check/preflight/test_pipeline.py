"""Exercise the production path, with synthetic network responses and a file-only Git remote."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from audit import audit, git
from catalog import ART_ID, ART_URL, baseline
from confirmed import protect, crosscheck, registration
from plan import propose
from prepare import prepare
from release import bundle, commit, finish, proven_breakage
from render import render, stage
from sources import DOIS, REPO, Hold, current_site

SITE=Path(os.environ.get('HP_RELEASE_FIXTURE',current_site()))
NEW='10.1007/s00146-example-123'

def registry(row,key,target):
    return {'DOI':key,'type':'journal-article','author':[dict(given='Masaya',family='Ochiai')],
            'title':[row['title']],'container-title':[row['venue']],'volume':row['volume'],
            'issue':row['issue'],'article-number':row['article'],'page':row['pages'].replace('–','-'),
            'published-online':{'date-parts':[list(map(int,row['date'].split('-')))]},
            'resource':{'primary':{'URL':target}}}

class Remote:
    def __init__(self,art=False):
        self.rows,self.pairs=baseline(SITE)
        self.bykey={DOIS[name]:r for name,r in self.rows.items() if name in DOIS}
        self.bykey[NEW]=dict(self.rows['normative-translation-audit'],doi=NEW,
                            title='Synthetic workflow test',date='2026-10-15')
        self.art=art
    def json(self,url):
        key=DOIS[ART_ID]
        if url=='https://doi.org/ra/'+key:
            return [dict(DOI=key,RA='Crossref') if self.art else {'DOI':key,'status':'DOI does not exist'}]
        if url=='https://doi.org/api/handles/'+key:
            return dict(handle=key,responseCode=1,values=[dict(type='URL',data=dict(value=ART_URL))])
        raise Hold('network')
    def discover(self):
        return set(self.bykey)-{DOIS[ART_ID]}
    def crossref(self,key):
        return registry(self.bykey[key],key,self.resolve(key)[1])
    def resolve(self,key):
        from sources import DOMAINS
        return b'',(ART_URL if key==DOIS[ART_ID] else 'https://'+sorted(DOMAINS[key.split('/')[0]])[0]+'/article/'+key)
    def article(self,data,url,key,net):
        return dict(self.bykey[key],doi=key,published=True,reviewed=True,source=url)
    def mocked(self,case,partial=False):
        for name,kwargs in [('audit.site_checks',dict(return_value={'github':'ok'})),
                            ('audit.datacite',dict(return_value=None)),
                            ('audit.parse_article',dict(side_effect=self.article)),
                            ('audit.public_works',dict(return_value=set(self.bykey))),
                            ('audit.public_reviews',dict(return_value=(self.pairs|{('Example Journal',2026)},partial)))]:
            p=patch(name,**kwargs)
            p.start()
            case.addCleanup(p.stop)

class Pipeline(TestCase):
    def setUp(self):
        self.net=Remote()
        self.rows,self.pairs=self.net.rows,self.net.pairs

    def test_floor_is_a_subset_but_rejects_removals_and_demotion(self):
        protect(self.rows,self.pairs|{('Additional journal',2026)})
        self.assertRaises(Hold,protect,self.rows,self.pairs-{('Scientific Reports',2026)})
        for name in DOIS:
            broken=deepcopy(self.rows)
            broken[name]['status']='accepted'
            self.assertRaises(Hold,protect,broken,self.pairs)
            del broken[name]
            self.assertRaises(Hold,protect,broken,self.pairs)

    def test_sealed_fallback_requires_identity_dates_target_and_complete_metadata(self):
        row=self.rows['process-essentialism']
        d=row['doi']
        target=self.net.resolve(d)[1]
        cr=self.net.crossref(d)
        crosscheck(row,cr,{d},target)
        for bad in [{'volume':'1'},{'issue':'4'},{'author':[]},{'title':['other']},
                    {'updated-by':[1]},{'published-online':{}},{'article-number':''}]:
            self.assertRaises(Hold,crosscheck,row,{**cr,**bad},{d},target)
        self.assertRaises(Hold,crosscheck,row,cr,set(),target)
        self.assertRaises(Hold,crosscheck,row,cr,{d},target+'/other')

    def test_future_accepted_doi_moves_once_and_conflicting_metadata_is_held(self):
        with TemporaryDirectory() as folder:
            src=Path(folder)/'base'
            for d in ('_pages','_publications','files'):
                shutil.copytree(SITE/d,src/d)
            page=src/'_pages/publications.html'
            section=f"""<h2>Accepted for publication</h2>
<p>The following sole-authored peer-reviewed articles have been accepted but are not yet listed here as published:</p>
<ul>
  <li>
    Masaya Ochiai, “Synthetic workflow test,” <em>AI &amp; SOCIETY</em>. Forthcoming.<br>
    DOI: <a href="https://doi.org/{NEW}">{NEW}</a>
    <p><strong>Plain-language note:</strong> A test note.</p>
  </li>
</ul>
"""
            page.write_text(page.read_text(encoding='utf8').replace('<p><small>',section+'<p><small>'),encoding='utf8')
            rows,pairs=baseline(src)
            article=dict(self.net.article(None,self.net.resolve(NEW)[1],NEW,self.net),reviewed=False)
            cr=self.net.crossref(NEW)
            proposal=lambda record:propose(rows,pairs,[(NEW,article,record)],pairs,works={NEW})
            for bad in [dict(issue='99'),dict(page='x'),{'published-online':{'date-parts':[[2025,1,1]]}}]:
                self.assertEqual(proposal(dict(cr,**bad))[2]['hold'][0][1],'conflict')
            after,merged,diff,_=proposal(cr)
            self.assertEqual(len(diff['move']),1)
            self.assertFalse(diff['add'])
            dest=src.parent/'after'
            stage(src,dest,rows,pairs,after,merged,diff)
            actual,found=baseline(dest)
            self.assertEqual(actual[diff['move'][0]]['note'],'A test note.')
            self.assertEqual(propose(actual,found,[(NEW,article,cr)],found,works={NEW})[2]['same'],diff['move'])

    def test_unregistered_is_distinct_from_a_transport_error(self):
        d=DOIS[ART_ID]
        self.assertEqual(registration(self.net,d),'unregistered')
        with patch.object(self.net,'json',side_effect=Hold('network')):
            self.assertRaises(Hold,registration,self.net,d)
        self.net.mocked(self)
        result=audit(SITE,self.net,cloud=True)
        self.assertIn([ART_ID,'doi-unregistered'],result['diff']['hold'])
        self.assertNotIn(ART_ID,result['diff']['update'])

    def test_artology_only_after_resolution_then_no_second_edit(self):
        net=Remote(True)
        net.mocked(self)
        capture=[]
        r=audit(SITE,net,cloud=True,collect=lambda *args:capture.append(args))
        self.assertEqual(r['diff']['update'],[ART_ID])
        self.assertEqual(r['diff']['hold'],[])
        with TemporaryDirectory() as folder:
            dest=Path(folder)/'site'
            stage(SITE,dest,*capture[0])
            rows,pairs=baseline(dest)
            protect(rows,pairs)
            self.assertEqual(rows[ART_ID]['doi'],DOIS[ART_ID])
            self.assertEqual(rows[ART_ID]['path'],self.rows[ART_ID]['path'])
            self.assertEqual(len(rows),8)
            self.assertEqual(len(pairs),8)
            data=[(d,net.article(None,net.resolve(d)[1],d,net),net.crossref(d)) for d in net.bykey]
            a,p,diff,_=propose(rows,pairs,data,pairs,works=set(net.bykey))
            self.assertFalse(diff['hold'])
            self.assertFalse(render(dest,rows,pairs,a,p,diff))
        with patch('audit.handle',return_value=ART_URL+'0'):
            r=audit(SITE,net,cloud=True)
            self.assertIn([ART_ID,'doi-pending'],r['diff']['hold'])
            self.assertNotIn(ART_ID,r['diff']['update'])

    def test_blocked_cloud_writes_diagnostics_without_candidate(self):
        self.net.mocked(self,True)
        with TemporaryDirectory() as folder:
            root=Path(folder)/'hp'
            prepare(SITE,root,'cloud',self.env(SITE,root),self.net)
            trial=json.loads((root/'trial.json').read_text())
            self.assertEqual(trial['outcome'],'blocked')
            self.assertIn({'target':'orcid','code':'reviews'},trial['holds'])
            self.assertEqual(trial['added']+trial['changed'],0)
            self.assertFalse((root/'source').exists())
            self.assertRaises(Hold,finish,trial,'a'*40,'unchanged',True)

    def env(self,site,root):
        return dict(GITHUB_ACTIONS='true',GITHUB_REPOSITORY=REPO,GITHUB_REF='refs/heads/master',
            GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_SHA=git(site,'rev-parse','HEAD'),
            GITHUB_WORKSPACE=str(site),RUNNER_TEMP=str(root.parent),HP_EXCLUSIONS='[]',HP_MODE='apply',
            HP_ORCID_WINDOW='open',HP_ORCID_PERSONAL='true',GITHUB_RUN_ID='1001',GITHUB_RUN_ATTEMPT='1',
            HP_ENABLED='true',HP_PAUSED='false',HP_AUTO_RESTORE='new-article-v1',
            GITHUB_ACTOR=REPO.split('/')[0],HP_PURPOSE='confirm')

    def test_no_rollback_for_network_ambiguous_publisher_or_drift(self):
        rows=deepcopy(self.rows)
        rows['new']=dict(file='_publications/2026-10-15-new.md',path='/publication/new')
        ok={'github':'ok','/publications/':'ok'}
        with patch('release.baseline',return_value=(rows,self.pairs)),patch('release.current') as current, \
             patch('release.git',return_value=rows['new']['file']),patch('release.site_checks') as check:
            for fault in [{'github':'deployment'},{'/publication/new':'network'},{'/media/':'body'},{}]:
                check.return_value={**ok,**fault}
                self.assertRaises(Hold,proven_breakage,SITE,'a'*40,object(),lambda _:None)
            check.return_value={**ok,'/publication/new':'citation'}
            current.side_effect=Hold('remote')
            self.assertRaises(Hold,proven_breakage,SITE,'a'*40,object(),lambda _:None)

    def test_new_article_and_review_file_only_git_publish_failure_then_recovery(self):
        self.exercise_git(True)

    def test_confirmed_first_release_seals_next_week_and_cannot_replay(self):
        self.exercise_git(False)

    def exercise_git(self, broken):
        from release import can_publish
        import weekly
        self.net.mocked(self)
        previous=os.environ.get('GIT_ALLOW_PROTOCOL')
        if previous is None:
            self.addCleanup(os.environ.pop,'GIT_ALLOW_PROTOCOL')
        else:
            self.addCleanup(os.environ.__setitem__,'GIT_ALLOW_PROTOCOL',previous)
        os.environ['GIT_ALLOW_PROTOCOL']='file'
        with TemporaryDirectory(dir=SITE.parent) as tmp:
            tmp=Path(tmp).resolve()
            local=tmp/'local'
            remote=tmp/'mirror'
            root=tmp/'hp'
            local.mkdir()
            for d in ('_pages','_publications','files'):
                shutil.copytree(SITE/d,local/d)
            def run(*args):
                subprocess.run(['git','-C',str(local),*args],stdout=subprocess.PIPE,check=True,timeout=30)
            run('init','-b','master')
            run('config','core.autocrlf','false')
            run('add','.')
            run('-c','user.name=Example','-c','user.email=test@example.test','commit','-m','Fixture')
            run('clone','--quiet','--bare','--no-hardlinks','.',str(remote))
            run('remote','add','origin',str(remote))
            env=self.env(local,root)
            head=env['GITHUB_SHA']
            def isolated(site,*args):
                if args==('remote','get-url','origin'):
                    self.assertEqual(Path(git(local,*args)),remote)
                    return 'https://github.com/'+REPO
                return git(site,*args)
            def checks(site,rows,net,sha):
                new=next(r for r in rows.values() if r['doi']==NEW)
                return {'github':'ok','/publications/':'ok',new['path']:'citation'}
            with patch('audit.git',isolated),patch('release.git',isolated), \
                 patch('release.publish_request',side_effect=[Hold('deployment'),None] if broken else [None]) as publish, \
                 patch('release.site_checks',side_effect=checks),patch('release.proven_breakage',
                    side_effect=lambda site,sha:proven_breakage(site,sha,object(),lambda _:None)):
                r=prepare(local,root,'cloud',env,self.net)
                self.assertEqual(len(r['diff']['add']),1)
                self.assertEqual(r['diff']['review'],[['Example Journal',2026]])
                env['HP_APPROVAL']=env['HP_DIGEST']=bundle(local,root,head)
                weekly_env=dict(env,GITHUB_EVENT_NAME='schedule',HP_PURPOSE='weekly',
                    HP_WEEKLY='monday-v1',HP_CRON=weekly.CRON,
                    GITHUB_WORKFLOW_REF=REPO+'/.github/workflows/hp-check.yml@refs/heads/master')
                self.assertRaises(Hold,commit,local,root,head,weekly_env)
                self.assertRaises(Hold,commit,local,root,head,dict(env,HP_APPROVAL=''))
                self.assertEqual(git(remote,'rev-parse','master'),head)
                publish.assert_not_called()
                if not broken:
                    revision=commit(local,root,head,env)
                    self.assertEqual(git(remote,'rev-parse','master'),revision)
                    publish.assert_called_once_with(revision)
                    self.assertRaises(Hold,commit,local,root,head,env)
                    weekly_env.update(HP_APPROVAL='continuous-v1')
                    self.assertRaises(Hold,can_publish,local,revision,'f'*64,weekly_env)
                    weekly_env.update(HP_FIRST_RECORDED_SHA=revision)
                    self.assertTrue(can_publish(local,revision,'f'*64,weekly_env))
                    trial=json.loads((root/'trial.json').read_text())
                    report=weekly.outcome(dict(env,PREPARATION='success',WRITER='success',
                        SUMMARY=weekly.summarize(trial,env['GITHUB_RUN_ID']),HP_RELEASE_SHA=revision,
                        HP_RESTORED='',BLOCKED='false',AUTHORIZED='true',CHANGED='true'),head,self.fail)
                    published=weekly.decode(report)
                    self.assertEqual((published['revision'],published['added']),(revision,2))
                    self.assertNotIn('Example',report)
                    return
                with self.assertRaisesRegex(Hold,'restored-stop') as error:
                    commit(local,root,head,env)
                self.assertEqual(error.exception.revision,git(remote,'rev-parse','master'))
                self.assertEqual(publish.call_count,2)
                self.assertEqual(git(local,'rev-parse','HEAD^{tree}'),git(local,'rev-parse',head+'^{tree}'))
                self.assertEqual(git(local,'rev-parse','HEAD^^'),head)
                self.assertEqual(git(remote,'rev-parse','master'),git(local,'rev-parse','HEAD'))
                self.assertRaises(Hold,commit,local,root,head,env)
                self.assertEqual(publish.call_count,2)
