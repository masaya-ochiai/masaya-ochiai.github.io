import unittest
from copy import deepcopy
from catalog import baseline,document,verify_page,verify_redirect
from sources import SITE,Hold
from plan import propose
from scope import inspect_changes
from test_audit import BASE,fixtures,MAPPING,EXTRA

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.before,self.old=baseline(BASE)
        self.after,self.new,self.diff,_=propose(self.before,self.old,fixtures(self.before),EXTRA,mapping=MAPPING)

    def inspect(self):
        return inspect_changes(self.before,self.old,self.after,self.new,self.diff)

    def test_full_impact(self):
        impact=self.inspect()
        self.assertEqual([impact[k] for k in ('published','accepted','individual','journals','deletions')],[7,0,7,7,0])
        self.assertEqual(len(impact['impact']),8)
        self.assertNotIn('_config.yml',impact['impact'])
        self.assertNotIn('_pages/about.md',impact['impact'])
        self.assertFalse(any(x.startswith('files/') for x in impact['impact']))

    def test_no_changes(self):
        r,p,d,_=propose(self.after,self.new,fixtures(self.before),EXTRA,mapping=MAPPING)
        self.assertEqual(inspect_changes(self.after,self.new,r,p,d)['impact'],[])

    def test_cannot_remove_or_overwrite(self):
        self.after.pop('third-option')
        self.assertRaisesRegex(Hold,'deletion',self.inspect)
        self.after['third-option']=self.before['third-option']
        self.new.remove(next(iter(self.old)))
        self.assertRaisesRegex(Hold,'deletion',self.inspect)

    def test_new_paths_and_pdf(self):
        for field,value in [('file','_config.yml'),('path','/publication/other'),('file','_publications/../../x'),
                            ('paperurl','https://example.org/x.pdf'),('am','/files/new.pdf')]:
            with self.subTest(field=field,value=value):
                saved=deepcopy(self.after)
                self.after['ai-convenor'][field]=value
                self.assertRaises(Hold,self.inspect)
                self.after=saved

    def test_prevent_hidden_edits_or_conflicts(self):
        self.after['third-option']['note']='unapproved'
        self.assertRaisesRegex(Hold,'unexpected-change',self.inspect)
        self.after['third-option']=self.before['third-option']
        self.diff['hold'].append(['ai-convenor','conflict'])
        self.assertRaisesRegex(Hold,'unresolved',self.inspect)

    def test_prevent_date_or_author_rewrite(self):
        r=self.after['simultaneous-submission-bans']
        r['date']='2026-10-01'
        self.assertRaisesRegex(Hold,'protected-field',self.inspect)
        r['date']='2026-07-22'
        r['authors'].append('Extra author')
        self.assertRaisesRegex(Hold,'protected-field',self.inspect)

    def test_preserve_identity(self):
        self.after['ai-convenor']['doi']=self.after['third-option']['doi'].upper()
        self.assertRaisesRegex(Hold,'duplicate-doi',self.inspect)

class LinkTests(unittest.TestCase):
    def check(self,href=SITE,canonical=SITE+'/',og=SITE+'/',title='Home'):
        html=f'<html><head><link rel="canonical" href="{canonical}"><meta property="og:title" content="{title}"><meta property="og:url" content="{og}"></head><body><h1 class="page__title">Home</h1><a href="{href}">Link</a></body></html>'
        verify_page(document(html),'/','Home',{'/','/media/'})

    def test_root_and_relative_links(self):
        for href in (SITE,SITE+'/','media/','/media/','#main'):
            self.check(href)

    def test_wrong_url_or_title(self):
        for kw in [{'canonical':SITE+'/wrong'},{'og':SITE+'/wrong'},{'title':'Other'}]:
            self.assertRaises(Hold,self.check,**kw)

    def test_broken_or_unsafe_links(self):
        for href in ('/removed','/publication/wrong','//evil.invalid/x','javascript:alert(1)','http://example.org'):
            self.assertRaises(Hold,self.check,href)

    def test_preserve_old_aliases(self):
        text=f'<html><head><link rel="canonical" href="{SITE}/"><meta http-equiv="refresh" content="0; url={SITE}/"></head><body><a href="/">Home</a></body></html>'
        verify_redirect(text)
        self.assertRaises(Hold,verify_redirect,text.replace('url='+SITE,'url=https://example.org'))
