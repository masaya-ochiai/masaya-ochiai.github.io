from io import BytesIO
import os
import unittest
from pathlib import Path
from copy import deepcopy
from urllib.error import HTTPError
from types import SimpleNamespace
from unittest.mock import patch
import audit
from catalog import baseline,projection,AM
from sources import DOIS,ORCID,Public,Hold,doi,safe_url
from reviews import public_reviews
from plan import propose,next_step,parse_article

if os.environ.get('HP_FIXTURE_SITE'):
    BASE=Path(os.environ['HP_FIXTURE_SITE'])
else:
    from development import FIXTURE as BASE
MAPPING={DOIS['arbitraging-the-absolute']:'arbitraging-the-absolute'}
EXTRA={('AI & Society',2026),('AI and Ethics',2026),('Discover Artificial Intelligence',2026),
       ('Philosophical Psychology',2026),('Scientific Reports',2026)}
def fixtures(rows):
    data=[]
    for k,d in DOIS.items():
        r=deepcopy(rows.get(k,{}))
        r.update(doi=d,published=True,reviewed=True,authors=['Masaya Ochiai'],stage='published')
        if k=='arbitraging-the-absolute':
            r.update(title=r['title'].replace('Infinity:','Infinity'),volume='1',issue='1',date='2026-10-14')
        if k=='ai-convenor':
            r.update(title='An AI Convenor for Multi-Domain Co-Creation',venue='CERN IdeaSquare Journal of Experimental Innovation',volume='10',issue='2',pages='144–150',date='2026-09-16')
        if k=='normative-translation-audit':
            r.update(title='Normative translation audit (NTA)',venue='AI & SOCIETY',volume='41',pages='11603–11614',date='2026-09-09')
        if k=='validation-recognition-gap':
            r.update(volume='35',article='rvag047',date='2026-08-03')
        if k=='simultaneous-submission-bans':
            r.update(volume='57',issue='4',pages='922–946',issueYear='2026')
        from sources import DOMAINS
        r['source']='https://'+sorted(DOMAINS[d.split('/')[0]])[0]+'/example'
        cr={'type':'journal-article','DOI':d,'title':[r['title']],'container-title':[r['venue']],
            'author':[{'given':'Masaya','family':'Ochiai','ORCID':'https://orcid.org/'+ORCID}]}
        data.append((d,r,cr))
    return data

class Logic(unittest.TestCase):
    def setUp(self):
        self.rows,self.pairs=baseline(BASE)
        self.data=fixtures(self.rows)

    def runplan(self,data=None,**kw):
        return propose(self.rows,self.pairs,self.data if data is None else data,EXTRA,**kw)

    def test_migration_links_and_notes(self):
        s=projection(self.rows,self.pairs)
        self.assertEqual([len(s[k]) for k in ('published','accepted','paths','service')],[3,2,3,2])
        self.assertTrue(all(r['note'] for r in self.rows.values()))
        self.assertEqual(s['am'],[AM])
        self.assertEqual(s['paths'],s['sitemap'])

    def test_full_fixture(self):
        rows,pairs,d,s=self.runplan(mapping=MAPPING)
        self.assertEqual([len(d[k]) for k in ('add','move','update','review','hold','same')],[2,2,1,5,0,2])
        self.assertEqual([len(s[k]) for k in ('published','accepted','paths','service')],[7,0,7,7])
        self.assertFalse(s['showAccepted'])
        self.assertTrue(s['keepNotice'])
        self.assertEqual(s['published'][0],'arbitraging-the-absolute')
        for name,r in self.rows.items():
            if r['path']:
                for k in ('file','path','date','note','am'):
                    self.assertEqual(rows[name][k],r[k])

    def test_repeat_is_noop(self):
        rows,pairs,_,s=self.runplan(mapping=MAPPING)
        r,p,d,view=propose(rows,pairs,self.data,EXTRA,mapping=MAPPING)
        self.assertEqual((r,p,view),(rows,pairs,s))
        self.assertEqual(len(d['same']),7)
        self.assertFalse(any(d[k] for k in ('add','move','update','hold','review')))
        self.assertEqual(next_step(prior='ready',head='A',base='A',changed=False),'no-deploy')

    def test_doi_canonicalization(self):
        self.assertEqual(doi('  DOI: 10.1629/UKSG.776  '),doi('https://doi.org/10.1629/uksg.776'))
        d,e,c=self.data[-1]
        self.assertEqual(len(self.runplan([(d.upper(),e,c),(d,e,c)])[2]['add']),1)
        self.assertTrue(self.runplan([(d,e,c),(d,dict(e,date='2026-07-01'),c)])[2]['hold'])

    def test_accepted_needs_mapping(self):
        r,_,d,_=self.runplan()
        self.assertEqual(r['arbitraging-the-absolute']['status'],'accepted')
        self.assertIn(['arbitraging-the-absolute','accepted-map'],d['hold'])

    def test_same_name_and_wrong_author(self):
        k,e,c=self.data[-1]
        c['author'][0].pop('ORCID')
        self.assertFalse(self.runplan([(k,e,c)])[2]['add'])
        self.assertTrue(self.runplan([(k,e,c)],works={k})[2]['add'])
        c['author'].append({'given':'Other','family':'Person','ORCID':ORCID})
        e['authors'].append('Other Person')
        self.assertFalse(self.runplan([(k,e,c)],works={k})[2]['add'])

    def test_coauthor_order(self):
        k,e,c=self.data[-1]
        c['author'].insert(0,{'given':'Other','family':'Person'})
        e['authors'].insert(0,'Other Person')
        r,_,_,_=self.runplan([(k,e,c)])
        self.assertEqual(r['ai-convenor']['authors'],['Other Person','Masaya Ochiai'])

    def test_cern_needs_article_issue_and_policy(self):
        d=DOIS['ai-convenor']
        url='https://e-publishing.cern.ch/index.php/CIJ/article/view/1824'
        attrs=dict(doi=d,title='Article',journal_title='Journal',author='Masaya Ochiai',
                   date='2026/09/16',volume='10',issue='2',firstpage='144',lastpage='150')
        article=('<html><head>'+''.join(f'<meta name="citation_{k}" content="{v}">' for k,v in attrs.items())
                 +'</head><body>Article Masaya Ochiai Published 2026-09-16 Categories Original articles</body></html>')
        toc=f'<p>2026-09-16 <a href="{url}">Article</a></p>'
        policy='<p>Peer Review Process a minimum of 2 reviewers double-blind review process</p>'
        net=SimpleNamespace(get=lambda u: (policy if u.endswith('about') else toc,u))
        e=parse_article(article,url,d,net)
        self.assertTrue(self.runplan([(d,e,None)],works={d})[2]['add'])
        policy='<p>unverified</p>'
        self.assertFalse(parse_article(article,url,d,net)['reviewed'])
        toc='<p>different</p>'
        self.assertRaises(Hold,parse_article,article,url,d,net)

    def test_unsafe_and_unpublished(self):
        k,e,c=self.data[-1]
        for bad in [dict(title=x) for x in ('<script>','{{x}}','{% include %}','- bad','=X()','$(command)','[link](a)')]+[
                dict(authors=[]),dict(published=False),dict(correction=True),dict(withdrawn=True),
                dict(date='2031-02-01'),dict(date='2026'),dict(reviewed=False),dict(type='preprint')]:
            self.assertFalse(self.runplan([(k,dict(e,**bad),c)])[2]['add'])
        for bad in [{'type':'pending-publication'},{'update-to':[1]},{'updated-by':[1]}]:
            self.assertFalse(self.runplan([(k,e,dict(c,**bad))])[2]['add'])

    def test_no_blanking_and_exclusions(self):
        k,e,c=self.data[1]
        self.assertEqual(self.runplan([(k,dict(e,pages=''),c)])[0],self.rows)
        self.assertFalse(self.runplan(excluded=set(DOIS.values()))[2]['add'])
        self.assertEqual(self.runplan([])[0],self.rows)

    def test_review_dedup_and_years(self):
        _,_,d,s=propose(self.rows,self.pairs,[],[('Big Data & Society',2026),('Big Data & Society',2025)]*2)
        self.assertEqual(s['service']['Big Data & Society'],[2025,2026])
        self.assertEqual(len(d['review']),1)

    def test_private_reviews_filtered(self):
        s={'visibility':'public','reviewer-role':'reviewer','review-type':'review','review-group-id':'issn:1234-5678','completion-date':{'year':{'value':'2026'}}}
        def get(url):
            if '/journals/' in url:
                return {'message':{'ISSN':['1234-5678'],'title':'Test Journal'}}
            return {'path':'/'+ORCID+'/peer-reviews','group':[{'peer-review-group':[{'peer-review-summary':[
                dict(s,visibility='private'),dict(s,**{'reviewer-role':'editor'}),dict(s,**{'completion-date':None})]}]}]}
        self.assertEqual(public_reviews(SimpleNamespace(json=get))[0],set())

    def test_foreign_and_ambiguous_links(self):
        for url in ['http://doi.org/x','https://doi.org.evil/x','https://doi.org@evil.com/x','https://127.0.0.1/','file:///x']:
            self.assertRaises(Hold,safe_url,url)
        self.assertRaises(Hold,doi,'10.1212/../x')
        self.assertRaises(Hold,parse_article,b'<html>coming soon</html>','https://link.springer.com/article/',DOIS['process-essentialism'],None)

    def test_recovery(self):
        for prior,head,broken,verified,action in [
            ('committed','A',False,False,'deploy-pending'),('deployed','A',False,False,'verify-pending'),
            ('deployed','A',True,False,'pause-revert'),('deployed','B',True,False,'stop-conflict'),
            ('deployed','A',False,True,'record-only'),('failed','A',False,False,'pause')]:
            self.assertEqual(next_step(prior=prior,head=head,base='A',changed=False,own_breakage=broken,verified=verified),action)

class Transport(unittest.TestCase):
    def test_http_retry_bound(self):
        for status,expected in [(403,1),(429,3),(503,3),(0,3)]:
            calls=[]
            waits=[]
            def fetch(*a,**kw):
                calls.append(1)
                if not status:
                    raise TimeoutError()
                raise HTTPError('https://doi.org/x',status,'',{'Retry-After':'5'},None)
            self.assertRaises(Hold,Public(fetch,waits.append).get,'https://doi.org/x')
            self.assertEqual(len(calls),expected)
            if status==429:
                self.assertEqual(waits,[5,5])

    def test_empty_response_and_redirect(self):
        empty=BytesIO(b'')
        empty.status=200
        self.assertRaises(Hold,Public(lambda *a,**kw:empty).get,'https://doi.org/')
        def redirect(*a,**kw):
            raise HTTPError('https://doi.org/x',302,'',{'Location':'https://example.org/'},None)
        self.assertRaises(Hold,Public(redirect).get,'https://doi.org/x')

    def test_empty_success_vs_partial(self):
        net=Public()
        net.json=lambda url:{'message':{'total-results':0,'items':[]}}
        self.assertEqual(net.discover(),set())
        def page(url):
            if 'cursor=next' in url:
                raise Hold('partial')
            return {'message':{'total-results':102,'items':[{'DOI':'10.1234/'+str(i)} for i in range(100)],'next-cursor':'next'}}
        net.json=page
        self.assertRaises(Hold,net.discover)
        net.json=lambda url:page(url) if 'cursor=next' not in url else {'message':{'total-results':102,'items':[{'DOI':'10.1234/100'},{'DOI':'10.1234/101'}]}}
        self.assertEqual(len(net.discover()),102)

    def test_outages_never_unchanged(self):
        def fail(*a,**kw):
            raise Hold('network')
        net=SimpleNamespace(discover=fail,crossref=fail,resolve=fail)
        with patch('audit.site_checks',return_value={'site':'ok'}):
            r=audit.audit(BASE,net)
            self.assertEqual(r['outcome'],'review')
            self.assertIsNone(r['crossrefDiscovery'])
            self.assertFalse(audit.packet(r,'123','1')['verified'])
        with patch('audit.site_checks',return_value={'site':'body'}):
            self.assertEqual(audit.audit(BASE,net)['outcome'],'blocked')

if __name__=='__main__':
    unittest.main()
