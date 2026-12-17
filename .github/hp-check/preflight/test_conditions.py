"""Isolated checks for the publication holds. These do not supply evidence to the live audit."""
from unittest import TestCase
from catalog import baseline
from sources import DOIS
from plan import propose
from test_audit import BASE,fixtures,MAPPING

class HoldConditions(TestCase):
    def setUp(self):
        self.rows,self.pairs=baseline(BASE)
        self.samples={d:(d,article,crossref) for d,article,crossref in fixtures(self.rows)}

    def assess(self,sample,**kwargs):
        return propose(self.rows,self.pairs,[sample],set(),**kwargs)

    def test_oup_identity_and_dates(self):
        key='validation-recognition-gap'
        d,e,cr=self.samples[DOIS[key]]
        e['reviewed']=False  # already listed as accepted
        cr['published-print']={'date-parts':[[2026,1,8]]}
        cr['published-online']={'date-parts':[[2026,8,3]]}
        rows,_,diff,_=self.assess((d,e,cr))
        self.assertEqual(diff['move'],[key])
        self.assertFalse(diff['add'])
        self.assertEqual(rows[key]['date'],'2026-08-03')
        self.assertEqual(rows[key]['doi'],self.rows[key]['doi'])

    def test_nta_two_independent_requirements(self):
        key='normative-translation-audit'
        d,e,cr=self.samples[DOIS[key]]
        cr['author'][0].pop('ORCID')
        e['reviewed']=False
        self.assertIn([key,'identity'],self.assess((d,e,cr))[2]['hold'])
        self.assertIn([key,'peer-status'],self.assess((d,e,cr),works={d})[2]['hold'])
        self.assertEqual(self.assess((d,dict(e,reviewed=True),cr),works={d})[2]['add'],[key])

    def test_artology_exact_mapping_required_after_resolution(self):
        key='arbitraging-the-absolute'
        d,e,_=self.samples[DOIS[key]]
        self.assertIn([key,'accepted-map'],self.assess((d,e,None),works={d})[2]['hold'])
        rows,_,diff,_=self.assess((d,e,None),mapping=MAPPING,works={d})
        self.assertEqual(len(rows),len(self.rows))
        self.assertEqual(diff['move'],[key])
        self.assertEqual(rows[key]['doi'],d)

    def test_cern_cloud_requires_public_works_or_equivalent_identity(self):
        key='ai-convenor'
        d,e,_=self.samples[DOIS[key]]
        self.assertIn([key,'identity'],self.assess((d,e,None))[2]['hold'])
        self.assertEqual(self.assess((d,e,None),works={d})[2]['add'],[key])

    def test_synthese_unchanged_when_confirmed(self):
        key='process-essentialism'
        d,e,cr=self.samples[DOIS[key]]
        cr['issue']='5'
        rows,_,diff,_=self.assess((d,e,cr))
        self.assertEqual(diff['same'],[key])
        self.assertEqual(rows[key],self.rows[key])

    def test_jsp_advance_date_and_url_survive_issue_assignment(self):
        key='simultaneous-submission-bans'
        d,e,cr=self.samples[DOIS[key]]
        rows,_,diff,_=self.assess((d,e,cr))
        self.assertEqual(diff['update'],[key])
        self.assertEqual(rows[key]['date'],'2026-07-22')
        self.assertEqual(rows[key]['path'],self.rows[key]['path'])
        self.assertEqual(rows[key]['pages'],'922–946')
