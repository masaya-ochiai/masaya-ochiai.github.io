"""Exercise the scheduled path without contacting GitHub, ORCID or a live repository."""
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import weekly as w
from audit import git
from prepare import prepare
from release import trusted, can_publish, bundle, MESSAGE
from sources import REPO, Hold
from test_pipeline import Remote, SITE

HEAD = 'a'*40
NEXT = 'b'*40
TODAY = dt.datetime(2026,12,21,8,17,tzinfo=w.JST)


def settings(**overrides):
    env = dict(GITHUB_ACTIONS='true', GITHUB_REPOSITORY=REPO, GITHUB_REF='refs/heads/master',
               GITHUB_WORKFLOW_REF=REPO+'/.github/workflows/hp-check.yml@refs/heads/master',
               GITHUB_EVENT_NAME='schedule', GITHUB_SHA=HEAD, GITHUB_RUN_ID='42', GITHUB_RUN_ATTEMPT='1',
               HP_MODE='apply', HP_PURPOSE='weekly', HP_CRON=w.CRON, HP_WEEKLY='monday-v1',
               HP_ENABLED='true', HP_PAUSED='false', HP_APPROVAL='', HP_START_ON='2026-12-21',
               HP_ORCID_WINDOW='open', HP_ORCID_PERSONAL='true', HP_EXCLUSIONS='[]')
    return {**env, **overrides}


def event(number=42, at=TODAY, **overrides):
    return dict(id=number, event='schedule', run_attempt=1, status='completed',
                created_at=at.astimezone(dt.timezone.utc).isoformat(), head_branch='master',
                display_title=f'hp-weekly-{number}', head_sha=HEAD, conclusion='success') | overrides


def outcome(**changes):
    return settings(PREPARATION='success', WRITER='skipped', SUMMARY='0 0 0 -', BLOCKED='false',
                    AUTHORIZED='false', CHANGED='false', HP_RELEASE_SHA='', HP_RESTORED='') | changes


class CalendarTests(TestCase):
    def test_event_is_narrower_than_dispatch(self):
        self.assertEqual(TODAY.astimezone(dt.timezone.utc).strftime('%w %H %M'), '0 23 17')
        for step in ('window','bundle','commit','result'):
            trusted(settings(), HEAD, step)
        for step in ('verify','publishable','rollback',None):
            self.assertRaises(Hold, trusted, settings(), HEAD, step)
        for change in (dict(HP_PAUSED='true'),dict(GITHUB_EVENT_NAME='push'),dict(HP_CRON='* * * * *'),
                       dict(GITHUB_REF='refs/heads/topic'),dict(GITHUB_RUN_ATTEMPT='2'),
                       dict(HP_WEEKLY=''),dict(HP_MODE='dry-run'),dict(HP_PURPOSE='confirm'),
                       dict(GITHUB_WORKFLOW_REF='wrong'),dict(GITHUB_EVENT_NAME='workflow_dispatch')):
            self.assertRaises(Hold,trusted,settings(**change),HEAD,'commit')
        manual=settings(GITHUB_EVENT_NAME='workflow_dispatch',HP_PURPOSE='confirm',GITHUB_ACTOR='someone-else')
        self.assertRaises(Hold,trusted,manual,HEAD,'commit')
        trusted(dict(manual,GITHUB_ACTOR=REPO.split('/')[0]),HEAD,'commit')

    def test_first_week_history_latch_and_manual_confirmation(self):
        self.assertEqual(w.history(dict(total_count=1,workflow_runs=[event()]),settings(),TODAY),
                         '20261220T231700Z')
        label=w.notice(w.encode('weekly','unchanged',0,0,0,[],HEAD),'41','20261213T231700Z')
        def jobs(path):
            self.assertEqual(path,'/actions/runs/41/attempts/1/jobs?per_page=100')
            return dict(total_count=4,jobs=[dict(name=n,head_sha=HEAD,run_id=41,run_attempt=1,
                        status='completed',conclusion='skipped' if n=='commit' else 'success')
                        for n in ('prepare','commit','result',label)])
        def check(*prior, env=None):
            w.history(dict(total_count=1+len(prior),workflow_runs=[event(),*prior]),
                      env or settings(HP_START_ON=''),TODAY,jobs)
        check(env=settings())
        self.assertRaises(ValueError,check)
        last=event(41,TODAY-dt.timedelta(days=7))
        check(last)
        self.assertRaises(ValueError,w.previous_result,last,lambda path:dict(total_count=0,jobs=[]))
        self.assertRaises(ValueError,w.previous_result,dict(last,head_sha=NEXT),jobs)
        for bad in (dict(last, conclusion='failure'),dict(last,run_attempt=2),
                    event(41,TODAY-dt.timedelta(days=14)),dict(last,status='in_progress')):
            self.assertRaises(ValueError,check,bad)
        check(dict(last,conclusion='failure'),env=settings())
        # Even a date-bound resume cannot authorize duplicate polling.
        for prior in (event(41),event(41,TODAY-dt.timedelta(days=6,hours=1)),
                      event(41,event='workflow_dispatch',display_title='hp-weekly-manual')):
            self.assertRaises(ValueError,check,prior,env=settings())
        confirm=event(40,TODAY-dt.timedelta(days=2),event='workflow_dispatch',display_title='hp-confirm-40')
        check(last,confirm)
        self.assertRaises(ValueError,check,last,dict(confirm,conclusion='failure'))
        self.assertRaises(ValueError,w.history,dict(total_count=2,workflow_runs=[event()]),settings(),TODAY)
        self.assertRaises(ValueError,w.history,dict(total_count=1,workflow_runs=[event()]),settings(),TODAY+dt.timedelta(days=1))

    def test_approval_only_for_owner_confirm_and_sealed_first_release(self):
        code='e'*64
        self.assertFalse(can_publish(SITE,HEAD,code,settings(HP_APPROVAL=code)))
        env=settings(HP_PURPOSE='confirm',HP_APPROVAL=code,GITHUB_EVENT_NAME='workflow_dispatch',
                     GITHUB_ACTOR=REPO.split('/')[0])
        trusted(env,HEAD,'commit')
        self.assertTrue(can_publish(SITE,HEAD,code,env))
        self.assertFalse(can_publish(SITE,HEAD,'c'*64,env))
        env=settings(HP_APPROVAL='continuous-v1')
        self.assertRaises(Hold,can_publish,SITE,HEAD,code,env)
        env['HP_FIRST_RECORDED_SHA']=NEXT
        with patch('release.git',side_effect=[NEXT,MESSAGE,'github-actions[bot]']):
            self.assertTrue(can_publish(SITE,HEAD,code,env))
        with patch('release.git',return_value=HEAD):
            self.assertRaises(Hold,can_publish,SITE,HEAD,code,env)


class ResultTests(TestCase):
    def test_end_to_end_scheduled_source_approval_and_incomplete_reviews(self):
        for partial in (False,True):
            with self.subTest(partial=partial), TemporaryDirectory() as directory:
                net=Remote()
                with self.subTest():
                    net.mocked(self,partial)
                    root=Path(directory).resolve()/'hp'
                    head=git(SITE,'rev-parse','HEAD')
                    env=settings(GITHUB_SHA=head,GITHUB_WORKSPACE=str(SITE),RUNNER_TEMP=str(root.parent))
                    trusted(env,head,'window')
                    audit=prepare(SITE,root,'cloud',env,net)
                    trial=json.loads((root/'trial.json').read_text())
                    summary=w.summarize(trial,'42')
                    if partial:
                        self.assertFalse((root/'manifest.json').exists())
                        state=outcome(SUMMARY=summary,BLOCKED='true')
                    else:
                        code=bundle(SITE,root,head)
                        self.assertFalse(can_publish(SITE,head,code,env))
                        self.assertEqual(len(audit['diff']['review']),1)
                        state=outcome(SUMMARY=summary,CHANGED='true')
                    calls=[]
                    report=w.outcome(state,head,lambda:calls.append('verified'))
                    self.assertNotIn('Example',report)
                    parsed=w.decode(report)
                    self.assertEqual(parsed['added'],0)
                    self.assertEqual(parsed['state'],'blocked' if partial else 'approval')
                    self.assertIn('reviews' if partial else 'approval',parsed['flags'])
                    self.assertEqual(len(calls),0 if partial else 1)
            self.doCleanups()

    def test_no_change_always_requires_verification(self):
        result=w.outcome(outcome(),HEAD,lambda:None)
        self.assertEqual(w.decode(result)['state'],'unchanged')
        with self.assertRaises(Hold):
            w.outcome(outcome(),HEAD,lambda:(_ for _ in ()).throw(Hold('verification')))
        self.assertEqual(w.decode(w.outcome(outcome(SUMMARY='0 0 1 doi'),HEAD,lambda:None))['state'],'review')
        for change in [dict(BLOCKED='true'),dict(SUMMARY='1 0 0 -'),dict(WRITER='success'),
                       dict(HP_RELEASE_SHA=NEXT),dict(AUTHORIZED='true'),dict(SUMMARY='0 0 0 works')]:
            self.assertRaises(ValueError,w.outcome,outcome(**change),HEAD,lambda:None)

    def test_stop_and_deployment_are_unambiguous(self):
        writer=outcome(WRITER='success',AUTHORIZED='true',CHANGED='true',SUMMARY='1 1 1 doi')
        for env,status in [(dict(writer,HP_RELEASE_SHA=NEXT),'published'),
                (dict(writer,HP_RESTORED=NEXT),'restored'),
                (outcome(PREPARATION='failure'),'failed'),(outcome(WRITER='failure'),'failed'),
                (outcome(SUMMARY='0 0 2 reviews,works',BLOCKED='true'),'blocked'),
                (outcome(HP_PURPOSE='connect',HP_MODE='dry-run'),'trial')]:
            record=w.decode(w.outcome(env,HEAD,self.fail))
            self.assertEqual(record['state'],status)
            self.assertEqual(record['revision'],NEXT if status in ('published','restored') else '-')
        for bad in [dict(writer,HP_RELEASE_SHA=HEAD),dict(writer,HP_PURPOSE='connect',HP_RELEASE_SHA=NEXT),
                    dict(writer,HP_RESTORED=HEAD,HP_RELEASE_SHA=NEXT)]:
            self.assertRaises(ValueError,w.outcome,bad,HEAD,self.fail)

    def test_only_fixed_codes_can_leave_the_runner(self):
        hidden='private-fixture@example.invalid'
        trial=dict(run_id='42',attempt=1,mode='dry-run',verified=False,added=0,changed=0,
                   holds=[dict(target=hidden,code=hidden)],other=hidden)
        self.assertEqual(w.summarize(trial,'42'),'0 0 1 check')
        for value in ['0 0 1 '+hidden,'0 0 1 check\nx=1','00 1 1 site','0 0 0 site','0 0 501 site']:
            self.assertRaises(ValueError,w.counts,value)
        for bad in ['HP1 weekly unchanged 0 0 0 - -','HP1 weekly approval 0 0 1 doi '+HEAD,
                    'HP1 weekly failed 0 0 1 publish '+HEAD,'HP1 weekly trial 0 0 0 - -']:
            self.assertRaises(ValueError,w.decode,bad)
        self.assertRaises(ValueError,w.summarize,trial,'41')
        self.assertRaises(ValueError,w.summarize,dict(trial,added=True),'42')
