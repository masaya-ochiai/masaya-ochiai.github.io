"""Isolated regression tests for site generation, online evidence and release guards."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from copy import deepcopy
import shutil

from test_audit import BASE, fixtures, EXTRA, MAPPING
from audit import audit, load_orcid, supplement
from catalog import baseline
from plan import open_forum, parse_article, propose
from prepare import cloud_settings
from render import stage,render,LIST,MAP,SERVICE
from release import approve,check_manifest,digest,live,restore_allowed,finish,trusted,window,changes,publish_request
from reviews import public_works
from sources import DOIS,Hold,ORCID,REPO

class RenderTests(TestCase):
    def test_publisher_only_stays_bound_to_once_reviewed_article(self):
        from catalog import ART_ID,ART_TITLE,ART_URL,record_url
        r=self.after[ART_ID]
        r.update(doi='',title=ART_TITLE,issueYear='2026')
        self.assertEqual(record_url(r),ART_URL)
        for key,value in [('id','other'),('title','Another'),('date','2026-10-15'),('volume','2'),('authors',[])]:
            self.assertRaises(Hold,record_url,dict(r,**{key:value}))
        self.write()
        loaded,pairs=baseline(self.target)
        data=(self.target/LIST).read_text(encoding='utf8')
        self.assertNotIn(DOIS[ART_ID],data)
        self.assertIn(ART_URL,data)
        self.assertIn('<em>Infinite Cube</em>',data)
        self.assertNotIn('forthcoming articles',data)
        self.assertEqual(loaded[ART_ID]['note'],self.before[ART_ID]['note'])
        self.assertEqual(loaded[ART_ID]['doi'],'')
        a,p,d,_=propose(loaded,pairs,self.evidence,EXTRA)
        self.assertIn([ART_ID,'accepted-map'],d['hold'])
        self.assertEqual(render(self.target,loaded,pairs,a,p,d),{})

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target=Path(tmp.name)/'candidate'
        self.base=Path(tmp.name)/'baseline'
        for d in ('_pages','_publications','files'):
            shutil.copytree(BASE/d,self.base/d)
        self.before,self.old=baseline(self.base)
        self.evidence=fixtures(self.before)
        self.after,self.pairs,self.diff,_=propose(self.before,self.old,self.evidence,EXTRA,mapping=MAPPING)

    def write(self):
        return stage(self.base,self.target,self.before,self.old,self.after,self.pairs,self.diff)

    def test_full_roundtrip_and_repeat(self):
        self.assertEqual(len(self.write()),8)
        self.assertEqual(set(changes(self.base,self.target)),set(render(self.base,self.before,self.old,self.after,self.pairs,self.diff)))
        rows,pairs=baseline(self.target)
        self.assertEqual(len(rows),7)
        self.assertFalse(any(r['status']=='accepted' for r in rows.values()))
        a,p,d,_=propose(rows,pairs,self.evidence,EXTRA,mapping=MAPPING)
        self.assertEqual(d['hold'],[])
        self.assertEqual(render(self.target,rows,pairs,a,p,d),{})
        self.assertRaises(Hold,self.write)

    def test_partial_move_preserves_unconfirmed_accepted(self):
        sample=[x for x in self.evidence if x[0]==DOIS['validation-recognition-gap']]
        self.after,self.pairs,self.diff,_=propose(self.before,self.old,sample,set())
        self.assertEqual(len(self.write()),3)
        content=(self.target/LIST).read_text(encoding='utf8')
        self.assertEqual(content.count('Arbitraging the Absolute'),1)
        self.assertIn('Accepted manuscript files',content)
        self.assertIn('<em>Infinite Cube</em>',content)

    def test_multi_author_no_note_and_journal_only(self):
        sample=deepcopy(self.evidence[-1])
        sample[1]['authors'].insert(0,'Another Researcher')
        sample[2]['author'].insert(0,dict(given='Another',family='Researcher'))
        self.after,self.pairs,self.diff,_=propose(self.before,self.old,[sample],EXTRA)
        self.assertEqual(len(self.write()),4)
        item=baseline(self.target)[0]['ai-convenor']
        self.assertEqual(item['authors'],sample[1]['authors'])
        self.assertEqual(item['note'],'')
        a,p,d,_=propose(self.before,self.old,[],EXTRA)
        self.assertEqual(list(render(self.base,self.before,self.old,a,p,d)),[SERVICE])

    def test_reject_dangerous_and_foreign_targets(self):
        for value in ['{{danger}}','evil\n---','"quote"','<script>','[link](test)']:
            self.after['ai-convenor']['title']=value
            self.assertRaises(Hold,self.write)
            self.assertFalse(self.target.exists())
        self.target=self.base/'unapproved'
        self.assertRaises(Hold,self.write)

    def test_same_input_identity(self):
        a,p,d,_=propose(self.before,self.old,[],set())
        self.assertEqual(stage(self.base,self.target,self.before,self.old,a,p,d),[])
        self.assertEqual(changes(self.base,self.target),{})

class SourceTests(TestCase):
    def test_confirm_nonindexed_existing_article_only(self):
        from audit import indexed_article
        key=DOIS['normative-translation-audit']
        row=dict(doi=key,status='published',authors=['Masaya Ochiai'],title='Sample',venue='AI & SOCIETY',
                 volume='41',issue='12',pages='11603–11614',date='2026-09-09')
        cr={'DOI':key,'type':'journal-article','title':['Sample'],'container-title':['AI &amp; SOCIETY'],
            'volume':'41','issue':'12','page':'11603-11614','published-online':{'date-parts':[[2026,9,9]]},
            'author':[dict(given='Masaya',family='Ochiai')]}
        self.assertTrue(indexed_article(row,cr,{key}))
        self.assertFalse(indexed_article(row,cr,set()))
        for kw in [dict(issue='4'),dict(author=[]),dict(title=['Different']),{'updated-by':[1]}]:
            self.assertFalse(indexed_article(row,dict(cr,**kw),{key}))

    def test_review_count_stays_private_and_distinct(self):
        from reviews import public_reviews
        sample={'visibility':'public','reviewer-role':'reviewer','review-type':'review',
                'review-group-id':'issn:1234-5678','completion-date':{'year':{'value':'2026'}}}
        items=[dict(sample,**{'put-code':x}) for x in (1,2,2)]
        def get(url):
            if '/journals/' in url:
                return {'message':{'ISSN':['1234-5678'],'title':'Test Journal'}}
            return {'path':'/'+ORCID+'/peer-reviews','group':[{'peer-review-group':[{'peer-review-summary':items}]}]}
        totals={}
        self.assertEqual(public_reviews(SimpleNamespace(json=get),totals=totals),({('Test Journal',2026)},False))
        self.assertEqual(totals,dict(completed=2,journals=1))
        items.append(sample)
        bad={}
        self.assertTrue(public_reviews(SimpleNamespace(json=get),totals=bad)[1])
        self.assertFalse(bad)

    def test_cloud_trial_uses_live_public_profile_without_private_file(self):
        rows,pairs=baseline(BASE)
        keys=set(DOIS.values())
        def fail(*args):
            raise Hold('http-403')
        def resolve(key):
            if key!=DOIS['ai-convenor']:
                raise Hold('http-403')
            return b'', 'https://e-publishing.cern.ch/example'
        remote=SimpleNamespace(discover=lambda:keys,crossref=fail,resolve=resolve,get=fail,json=fail)
        with patch('audit.site_checks',return_value={'site':'ok'}),patch('audit.parse_article',return_value=fixtures(rows)[-1][1]), \
             patch('audit.public_works',return_value=keys),patch('audit.public_reviews',return_value=(pairs|EXTRA,False)), \
             patch.object(Path,'write_text',side_effect=AssertionError):
            out=audit(BASE,remote,cloud=True)
            self.assertEqual(out['orcid'],'live')
            self.assertEqual(out['diff']['add'],['ai-convenor'])
            self.assertEqual(len(out['diff']['review']),5)
            self.assertEqual(out['checks']['scope'],'ok')

    def test_private_and_cloud_are_exclusive(self):
        self.assertRaises(Hold,audit,BASE,None,Path('cache'),cloud=True)
        self.assertRaises(Hold,cloud_settings,{},BASE,BASE)
        with patch('prepare.git',return_value='a'*40):
            env=dict(GITHUB_ACTIONS='true',GITHUB_REPOSITORY=REPO,GITHUB_REF='refs/heads/master',
                     GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_SHA='a'*40,GITHUB_WORKSPACE=str(BASE),
                     RUNNER_TEMP=str(BASE.parent),HP_EXCLUSIONS='["journal"]')
            self.assertEqual(cloud_settings(env,BASE,BASE.parent/'hp'),['journal'])
            self.assertRaises(Hold,cloud_settings,dict(env,GITHUB_REF='refs/heads/pr'),BASE,BASE)
            self.assertRaises(Hold,cloud_settings,dict(env,HP_EXCLUSIONS='{}'),BASE,BASE)

    def test_cloud_no_local_cache_and_owner_binding(self):
        item={'external-id-type':'doi','external-id-relationship':'self','external-id-value':'DOI:10.1234/ABC'}
        works={'path':'/'+ORCID+'/works','group':[{'external-ids':{'external-id':[item]}}]}
        net=SimpleNamespace(json=lambda url:works)
        with patch('audit.public_reviews',return_value=(set(EXTRA),False)),patch.object(Path,'write_text',side_effect=AssertionError):
            self.assertEqual(load_orcid(net,None),({'10.1234/abc'},EXTRA,False,'live'))
        works['path']='/someone-else/works'
        self.assertRaises(Hold,public_works,net)

    def test_identification_and_peer_policy(self):
        pol='<h4>Open Forum</h4><p>No article is accepted without two complete and final reviews.</p>'
        self.assertTrue(open_forum(pol))
        self.assertFalse(open_forum(pol.replace('Open Forum','News')))
        key='normative-translation-audit'
        d=DOIS[key]
        attrs=dict(title='Example',doi=d,author='Masaya Ochiai',journal_title='AI & SOCIETY',
                   online_date='2026-09-09',volume='41',article_type='Open Forum',author_orcid=ORCID,
                   firstpage='11603',lastpage='11614')
        data='<html><head>'+''.join(f'<meta name="citation_{k}" content="{v}">' for k,v in attrs.items())+'</head><body>Masaya Ochiai Example Open Forum Published: 9 September 2026</body></html>'
        net=SimpleNamespace(get=lambda url:(pol,url))
        def parse(body):
            return parse_article(body,'https://link.springer.com/article/'+d,d,net)
        self.assertTrue(parse(data)['publisher_identity'] and parse(data)['reviewed'])
        self.assertRaises(Hold,parse,data.replace(ORCID,'foreign'))
        self.assertFalse(parse(data.replace('citation_author_orcid','wrong'))['publisher_identity'])
        self.assertFalse(parse(data.replace('Open Forum','Letter'))['reviewed'])

    def test_failed_doi_cannot_be_overridden_by_supplement(self):
        net=SimpleNamespace(json=lambda url:[{'DOI':DOIS['arbitraging-the-absolute'],'status':'not found'}])
        self.assertEqual(supplement(net,'arbitraging-the-absolute',DOIS['arbitraging-the-absolute']),'unregistered')
        with patch('audit.site_checks',return_value={'page':'ok'}),patch('audit.load_orcid',return_value=(set(DOIS.values()),EXTRA,True,'live')):
            def fail(*args):
                raise Hold('http-403')
            failed=SimpleNamespace(discover=lambda:set(DOIS.values()),crossref=fail,resolve=fail,get=fail,json=fail)
            out=audit(BASE,failed,cloud=True)
            self.assertIn(['orcid','partial'],out['diff']['hold'])
            self.assertFalse(out['diff']['review'] or out['diff']['add'] or out['diff']['move'])

class ReleaseTests(TestCase):
    def test_connect_weekly_and_first_real_change_are_separate(self):
        from release import can_publish,awaiting_confirmation,MESSAGE
        now=datetime(2026,12,17,tzinfo=timezone.utc)
        earlier=dict(id=1,display_title='hp-connect-test-a',created_at=now.isoformat())
        runs=dict(total_count=2,workflow_runs=[earlier,dict(id=2)])
        window(runs,'2',now,'weekly','test-b')
        self.assertRaises(Hold,window,runs,'2',now,'connect','test-a')
        earlier['display_title']='hp-weekly-test-a'
        self.assertRaises(Hold,window,runs,'2',now,'weekly','test-b')
        window(runs,'2',now,'confirm','test-b')
        head='a'*40
        env=dict(HP_APPROVAL='b'*64,HP_PURPOSE='connect')
        self.assertFalse(can_publish(BASE,head,'b'*64,env))
        env['HP_PURPOSE']='confirm'
        self.assertTrue(can_publish(BASE,head,'b'*64,env))
        self.assertFalse(can_publish(BASE,head,'c'*64,env))
        env.update(HP_PURPOSE='weekly',HP_APPROVAL='continuous-v1')
        self.assertRaises(Hold,can_publish,BASE,head,'c'*64,env)
        env['HP_FIRST_RECORDED_SHA']='d'*40
        with patch('release.git',side_effect=['d'*40,MESSAGE,'github-actions[bot]']):
            self.assertTrue(can_publish(BASE,head,'c'*64,env))
        trial=dict(added=1,changed=1,holds=[],resolved=[{}],verified=False,outcome='changes')
        report=awaiting_confirmation(trial,head)
        self.assertEqual((report['added'],report['changed'],report['resolved']),(0,0,[]))
        self.assertEqual(report['holds'],[dict(target='site',code='approval')])

    def test_recheck_changed_doi_after_pages_only(self):
        head='b'*40
        row=baseline(BASE)[0]['third-option']
        def resolve(key):
            self.assertEqual(key,row['doi'])
            return b'body','https://insights.uksg.org/article'
        net=SimpleNamespace(resolve=resolve)
        with patch('release.site_checks',return_value={'page':'ok'}),patch('release.parse_article') as parse:
            parse.return_value=dict(row,published=True)
            self.assertTrue(live(BASE,head,net,paths=[row['file']]))
            for bad in [dict(doi='10.1234/foreign'),dict(title='different'),dict(authors=[]),
                        dict(date='2000-01-01'),dict(volume='999'),dict(published=False)]:
                parse.return_value=dict(row,published=True)
                parse.return_value.update(bad)
                self.assertRaises(Hold,live,BASE,head,net,paths=[row['file']])
            self.assertRaises(Hold,live,BASE,head,net,paths=['_pages/publications.html'])
            with patch.object(net,'resolve',side_effect=Hold('http-403')) as denied:
                self.assertRaises(Hold,live,BASE,head,net,paths=[row['file']])
                denied.assert_called_once_with(row['doi'])

    def test_pages_dispatch_requires_matching_run_without_resend(self):
        head='d'*40
        run=dict(head_sha=head,head_branch='master',path='.github/workflows/hp-publish.yml',
                 event='workflow_dispatch',status='completed',conclusion='success')
        with patch('release.time.sleep'),patch('release.gh',side_effect=[{'workflow_run_id':1},run]) as api:
            publish_request(head)
            self.assertEqual(api.call_count,2)
            self.assertEqual(api.call_args_list[0].args[1]['inputs']['expected'],head)
        for bad in [dict(run,head_sha='a'*40),dict(run,path='other'),dict(run,conclusion='failure')]:
            with patch('release.time.sleep'),patch('release.gh',side_effect=[{'workflow_run_id':1},bad]) as api:
                self.assertRaises(Hold,publish_request,head)
                self.assertEqual(api.call_count,2)

    def test_approval_drift_and_paths(self):
        head='a'*40
        m=dict(head=head,files={SERVICE:'b'*64})
        approve(m,head,m['files'],digest(m))
        for sha,files,auth in [('b'*40,m['files'],digest(m)),(head,{},digest(m)),(head,m['files'],'')]:
            self.assertRaises(Hold,approve,m,sha,files,auth)
        for p in ('_config.yml','_pages/../_config.yml','files/x.pdf','.github/workflows/hp-check.yml',MAP,LIST):
            files={p:'d'*64}
            self.assertRaises(Hold,check_manifest,dict(head=head,files=files),head,files)
        self.assertRaises(Hold,trusted,{},head)

    def test_frequency(self):
        now=datetime(2026,12,17,tzinfo=timezone.utc)
        current={'id':2,'created_at':now.isoformat()}
        runs={'total_count':2,'workflow_runs':[current,dict(id=1,created_at='2026-12-10T00:00:00Z')]}
        window(runs,'2',now)
        runs['workflow_runs'][1]['created_at']='2026-12-11T00:00:00Z'
        self.assertRaises(Hold,window,runs,'2',now)
        self.assertRaises(Hold,window,dict(runs,total_count=3),'2',now)

    def test_live_retry_bounded_and_restore_interlock(self):
        head='a'*40
        with patch('release.site_checks',side_effect=[{'x':'body'},{'x':'ok'}]):
            waits=[]
            self.assertTrue(live(BASE,head,net=object(),wait=waits.append))
            self.assertEqual(waits,[30])
        with patch('release.site_checks',return_value={'x':'body'}):
            self.assertRaises(Hold,live,BASE,head,object(),lambda x:None)
        restore_allowed(head,head,head,'confirmed')
        for args in [(head,'c'*40,head,'confirmed'),(head,head,'','confirmed'),(head,head,head,'timeout')]:
            self.assertRaises(Hold,restore_allowed,*args)

    def test_record_requires_confirmed_delivery(self):
        trial=dict(added=1,changed=0,holds=[],outcome='changes',verified=False,mode='dry-run')
        self.assertRaises(Hold,finish,trial,'a'*40,'published',False)
        self.assertRaises(Hold,finish,trial,'a'*40,'unchanged',True)
        self.assertTrue(finish(trial,'a'*40,'published',True)['verified'])
