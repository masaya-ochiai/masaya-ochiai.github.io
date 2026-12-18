"""Scheduled entry gate and a bounded, public Actions job name. Standard library only."""
import datetime as dt
import re

CRON = '17 23 * * 0'  # Monday 08:17 Asia/Tokyo
JST = dt.timezone(dt.timedelta(hours=9))
SHA = re.compile(r'[a-f0-9]{40}')
NUMBER = re.compile(r'(?:0|[1-9][0-9]{0,2})')
ISSUES = frozenset('works reviews orcid registry doi access check site approval prepare publish'.split())
TOPICS = ('weekly', 'connect', 'confirm')
GOOD = ('unchanged', 'review', 'approval', 'published')
STOP = ('blocked', 'failed', 'restored')


def expect(valid):
    if not valid:
        raise ValueError('Invalid weekly metadata')


def scheduled(env):
    return (env.get('GITHUB_EVENT_NAME') == 'schedule' and env.get('HP_CRON') == CRON
            and env.get('HP_PURPOSE') == 'weekly' and env.get('HP_MODE') == 'apply'
            and env.get('HP_WEEKLY') == 'monday-v1'
            and env.get('GITHUB_WORKFLOW_REF') ==
            env.get('GITHUB_REPOSITORY', '') + '/.github/workflows/hp-check.yml@refs/heads/master')


def previous_result(last, get):
    # An all-skipped workflow may look successful. Demand the actual verified job.
    rid=last['id']
    expect(type(rid) is int and rid>0 and last['event']=='schedule' and
           last['display_title']==f'hp-weekly-{rid}' and last['head_branch']=='master')
    data=get(f'/actions/runs/{rid}/attempts/1/jobs?per_page=100')
    jobs=data['jobs']
    expect(data['total_count']==len(jobs)==4 and len({j['name'] for j in jobs})==4)
    expect(all(j['run_id']==rid and j['run_attempt']==1 and j['status']=='completed' and
               j['head_sha']==last['head_sha'] for j in jobs))
    labels=[j['name'] for j in jobs if j['name'].startswith('HP1 ')]
    expect(len(labels)==1)
    label=labels[0]
    report=label.rsplit(' ',2)[0]
    created=dt.datetime.fromisoformat(last['created_at']).astimezone(dt.timezone.utc)
    expect(notice(report,str(rid),created.strftime('%Y%m%dT%H%M%SZ'))==label)
    item=decode(report)
    expect(item['purpose']=='weekly' and item['state'] in GOOD)
    wrote=item['state']=='published'
    expect((item['revision']!=last['head_sha'])==wrote)
    expect({j['name']:j['conclusion'] for j in jobs}=={
        'prepare':'success', 'commit':'success' if wrote else 'skipped',
        'result':'success', label:'success'})


def history(runs, env, now, get=None):
    """Check the most recent 15 days, including dispatched and scheduled events."""
    run_id = env['GITHUB_RUN_ID']
    now = now.astimezone(JST)
    items = runs['workflow_runs']
    expect(len(items) == runs['total_count'] <= 100)
    expect(len({r['id'] for r in items}) == len(items))
    current = [r for r in items if str(r['id']) == run_id]
    expect(len(current) == 1)
    this = current[0]
    purpose = env['HP_PURPOSE']
    expect(this['event'] == env['GITHUB_EVENT_NAME'] and this['head_sha'] == env['GITHUB_SHA']
           and this['run_attempt'] == 1 and this['head_branch'] == 'master'
           and this['display_title'] == 'hp-' + purpose + '-' + run_id)
    def stamp(r):
        created = dt.datetime.fromisoformat(r['created_at'])
        expect(created.tzinfo is not None)
        return created.astimezone(JST)
    start = stamp(this)
    expect(dt.timedelta() <= now-start <= dt.timedelta(hours=2))
    started = start.astimezone(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    if purpose != 'weekly':
        expect(purpose in ('connect', 'confirm') and this['event'] == 'workflow_dispatch')
        return started
    expect(scheduled(env) and start.weekday() == 0 and start.date() == now.date())
    previous = []
    for r in items:
        if r is this:
            continue
        # Do not depend on a mutable display title to identify scheduled runs.
        weekly = r['event'] == 'schedule' or r['display_title'].startswith('hp-weekly-')
        if weekly:
            expect((start.date()-stamp(r).date()).days >= 7)
            previous.append(r)
    # A gap or stopped run needs an explicit, date-bound operator resume.
    resume = env.get('HP_START_ON') == start.date().isoformat()
    if previous:
        last = max(previous, key=stamp)
        expect(last['status'] == 'completed')
        expect(resume or (last['conclusion'] == 'success' and last['run_attempt'] == 1
                          and start-stamp(last) <= dt.timedelta(days=9)))
        if not resume:
            expect(get is not None)
            previous_result(last,get)
    else:
        expect(resume)
    for r in items:
        if r is not this and r['display_title'].startswith('hp-confirm-') and (
                not previous or stamp(r) > max(map(stamp, previous))):
            expect(r['status'] == 'completed' and (resume or r['conclusion'] == 'success'))
    return started


def category(item):
    # Never send a title, identifier, URL, error string, or free text to job metadata.
    target, code = item['target'], item['code']
    if target == 'orcid':
        return code if code in ('works', 'reviews') else 'orcid'
    if target == 'crossref' or code == 'registry':
        return 'registry'
    if target == 'site':
        return 'site'
    if code == 'doi-unregistered':
        return 'doi'
    if code == 'doi-pending' or code.startswith('http-') or code in (
            'access', 'network', 'rate-limit', 'redirect', 'unsafe-url', 'partial'):
        return 'access'
    return 'check'


def fields(added, changed, held, flags):
    expect(all(type(n) is int and 0 <= n <= 500 for n in (added, changed, held)))
    expect(set(flags) <= ISSUES and len(set(flags)) <= held and bool(flags) == bool(held))
    return f"{added} {changed} {held} {','.join(sorted(set(flags))) or '-'}"


def summarize(trial, run_id):
    expect(trial['run_id'] == run_id and trial['attempt'] == 1
           and trial['mode'] == 'dry-run' and trial['verified'] is False)
    holds = trial['holds']
    expect(isinstance(holds, list) and len(holds) <= 100)
    return fields(trial['added'], trial['changed'], len(holds), [category(h) for h in holds])


def counts(value):
    a, c, h, codes = value.split(' ')
    expect(all(NUMBER.fullmatch(x) for x in (a, c, h)))
    flags = [] if codes == '-' else codes.split(',')
    parts = (int(a), int(c), int(h), flags)
    expect(fields(*parts) == value)
    return parts


def encode(purpose, state, a, c, h, flags, revision='-'):
    expect(purpose in TOPICS and state in GOOD + STOP + ('trial',))
    expect(bool(SHA.fullmatch(revision)) if state in GOOD + ('restored',) else revision == '-')
    expect((state == 'published') == bool(a+c))
    expect((state == 'approval') == ('approval' in flags))
    expect((state == 'failed') == bool(set(flags) & {'prepare', 'publish'}))
    if state in ('blocked', 'failed', 'restored', 'approval', 'review'):
        expect(h > 0)
    if state == 'unchanged':
        expect(not h)
    if state in ('published', 'restored'):
        expect(purpose != 'connect')
    expect(not (purpose == 'weekly' and state == 'trial'))
    return f'HP1 {purpose} {state} {fields(a,c,h,flags)} {revision}'


def decode(line):
    prefix, purpose, state, a, c, h, flags, sha = line.split(' ')
    parts = counts(' '.join((a, c, h, flags)))
    expect(encode(purpose, state, *parts, sha) == line)
    return dict(purpose=purpose, state=state, added=parts[0], changed=parts[1],
                held=parts[2], flags=parts[3], revision=sha)


def notice(report, run_id, started):
    """Bind the visible label to its canonical run URL and first attempt."""
    state=decode(report)['state']
    expect(re.fullmatch('[1-9][0-9]{0,18}',run_id))
    if not started:
        expect(state=='failed')
        started='-'
    else:
        expect(re.fullmatch('[0-9]{8}T[0-9]{6}Z',started))
        dt.datetime.strptime(started,'%Y%m%dT%H%M%SZ')
    label=f'{report} {run_id}.1 {started}'
    expect(len(label)<=200 and label.isascii())
    return label


def outcome(env, head, verify_unchanged):
    """Only a successful, verified release or a rechecked existing HEAD can be green."""
    purpose = env['HP_PURPOSE']
    def failed(stage):
        return encode(purpose, 'failed', 0, 0, 1, [stage])
    if env['PREPARATION'] != 'success':
        return failed('prepare')
    if env['WRITER'] not in ('success', 'skipped'):
        return failed('publish')
    a,c,h,flags = counts(env['SUMMARY'])
    applied = env['HP_MODE'] == 'apply'
    expect(applied or env['HP_MODE'] == 'dry-run')
    sha = env['HP_RELEASE_SHA']
    restored = env['HP_RESTORED']
    wrote = env['WRITER'] == 'success'
    expect(env['BLOCKED'] in ('true','false'))
    if env['BLOCKED'] == 'true':
        expect(not (a or c or sha or restored or wrote) and h > 0)
        return encode(purpose, 'blocked', 0, 0, h, flags)
    expect(env['CHANGED'] == str(bool(a+c)).lower())
    expect(env['AUTHORIZED'] == str(wrote).lower())
    if wrote:
        expect(applied and a+c > 0 and bool(sha) != bool(restored)
               and (sha or restored) != head)
        if restored:
            return encode(purpose, 'restored', 0, 0, 1, ['site'], restored)
        return encode(purpose, 'published', a,c,h,flags,sha)
    expect(not (sha or restored))
    if not applied:
        return encode(purpose, 'trial', 0,0,h,flags)
    verify_unchanged()
    if a+c:
        return encode(purpose, 'approval', 0,0,h+1,flags+['approval'],head)
    return encode(purpose, 'review' if h else 'unchanged', 0,0,h,flags,head)
