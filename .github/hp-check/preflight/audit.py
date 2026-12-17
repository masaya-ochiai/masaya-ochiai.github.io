"""Anonymous dry-run only. The site checkout is opened read-only."""
import argparse
import datetime as dt
import json
from pathlib import Path
import subprocess
import re
from lxml import etree
from sources import Public, REPO, DOIS, Hold, require, doi
from reviews import public_reviews, public_works
from catalog import site_checks, baseline
from plan import parse_article, propose, NAMES, AI_POLICY, open_forum, authors, PERSON, verify
from catalog import norm, ART_ID, ART_URL
from confirmed import protect, registration, handle, datacite, crosscheck
from sources import ORCID, current_site
from scope import inspect_changes

FAULTS=(Hold,KeyError,ValueError,IndexError,AttributeError,TypeError,etree.LxmlError)
def git(site,*args):
    return subprocess.check_output(['git','--no-optional-locks','-C',str(site),*args],text=True,stderr=subprocess.DEVNULL).strip()

def load_orcid(net,cache,issues=None):
    # Only explicit private local cache. Never store identifiers for individual reviews.
    if cache is not None and cache.is_file():
        data=json.loads(cache.read_text(encoding='utf8'))
        if 0<=(dt.date.today()-dt.date.fromisoformat(data['checked'])).days<7:
            return {doi(d) for d in data['works']},{(j,y) for j,y in data['journals']},data['incomplete'],'cache'
    works=set()
    pairs=set()
    incomplete=False
    try:
        works=public_works(net)
    except FAULTS:
        incomplete=True
        if issues is not None:
            issues.add('works')
    try:
        totals={}
        pairs,partial=public_reviews(net,totals=totals)
        partial|=bool(totals and totals['completed']<10)
        incomplete|=partial
        if partial and issues is not None:
            issues.add('reviews')
    except FAULTS:
        incomplete=True
        if issues is not None:
            issues.add('reviews')
    if cache is not None and works and pairs and not incomplete:
        cache.write_text(json.dumps(dict(checked=dt.date.today().isoformat(),works=sorted(works),
                  journals=sorted(pairs),incomplete=False),ensure_ascii=False,indent=2),encoding='utf8')
    return works,pairs,incomplete,'live'

def supplement(net,name,key):
    """Separate public evidence. Never replace a failed DOI resolution or bypass a denial."""
    targets={
        'normative-translation-audit':AI_POLICY,
        'arbitraging-the-absolute':'https://doi.org/ra/'+key,
        'process-essentialism':'https://link.springer.com/journal/11229/volumes-and-issues/207-5',
        'simultaneous-submission-bans':'https://utppublishing.com/toc/jsp/57/4',
    }
    if name not in targets:
        return 'registry-only'
    try:
        url=targets[name]
        if name=='arbitraging-the-absolute':
            ra=net.json(url)
            return 'registered' if len(ra)==1 and doi(ra[0]['DOI'])==key and ra[0].get('RA') else 'unregistered'
        data,final=net.get(url)
        require(final==url,'redirect')
        if url==AI_POLICY:
            return 'policy' if open_forum(data) else 'policy-incomplete'
        from catalog import document
        links=document(data).xpath('//a/@href')
        return 'toc-match' if any(x.lower().split('?')[0].endswith('/'+key) for x in links) else 'toc-incomplete'
    except FAULTS as e:
        return str(e) if isinstance(e,Hold) else 'incomplete'

def indexed_article(row,cr,works):
    # Crossref does not index this reviewed author's ORCID on this article.
    # Only its already-published exact record can be independently accounted for.
    key=DOIS['normative-translation-audit']
    return (row['doi']==key and row['status']=='published' and key in works and
            doi(cr['DOI'])==key and cr['type']=='journal-article' and not cr.get('update-to') and
            not cr.get('updated-by') and authors(cr) in ([(PERSON,'')],[(PERSON,ORCID)]) and
            row['authors']==[PERSON] and norm(row['title'])==norm(cr['title'][0]) and
            norm(row['venue'])==norm(cr['container-title'][0])==norm('AI & SOCIETY') and
            cr['volume']==row['volume'] and cr['issue']==row['issue'] and
            cr['page'].replace('-','–')==row['pages'] and
            cr['published-online']['date-parts']==[list(map(int,row['date'].split('-')))])

def audit(site,net,cache=None,exclusions=(),*,cloud=False,collect=None):
    require(not (cloud and cache is not None),'private')
    head=git(site,'rev-parse','HEAD')
    require(re.fullmatch('[0-9a-f]{40}',head) and not git(site,'status','--porcelain'),'dirty')
    require(git(site,'remote','get-url','origin').removesuffix('.git')=='https://github.com/'+REPO,'repository')
    rows,pairs=baseline(site)
    # Only the pinned historical regression checkout predates the new floor.
    current=head!='129a63fe29c2bc0bd6c0b782c55cd4f928c0cf1f'
    if current:
        protect(rows,pairs)
    checks=site_checks(site,rows,net,head)
    known={r['doi'] for r in rows.values() if r['doi']}
    failures=[]
    missing=set()
    source='disabled'
    works,reviews=set(),set()
    if cache or cloud:
        issues=set()
        try:
            works,reviews,incomplete,source=load_orcid(net,cache,issues)
            normalized={('AI & SOCIETY' if j=='AI & Society' else j,y) for j,y in reviews}
            if not works or not known<=works or (current and not set(DOIS.values())<=works):
                issues.add('works')
            if not reviews or not pairs<=normalized:
                issues.add('reviews')
            if incomplete or issues:
                failures.append(['orcid','partial'])
                works,reviews=set(),set()
        except FAULTS:
            works,reviews=set(),set()
            failures.append(['orcid','partial'])
            issues.update(('works','reviews'))
        failures.extend(['orcid',x] for x in sorted(issues))
    else:
        failures.append(['orcid','disabled'])
    interrupted=current and any(k=='orcid' and code=='partial' for k,code in failures)
    if interrupted:
        found=set()
    else:
        try:
            found=net.discover()
            missing=known-found
        except FAULTS:
            found=set()
            failures.append(['crossref','partial'])
    evidence=[]
    matched=[]
    art_ready=False
    info={}
    for key in sorted(found | known | works | set(DOIS.values())):
        name=NAMES.get(key,'other')
        facts={'crossref':'ok','article':'ok'}
        info[key]=facts
        if interrupted:
            facts.update(crossref='not-checked',article='not-checked')
            continue
        if current and name==ART_ID:
            try:
                agency=registration(net,key)
                facts['agency']=agency
                if agency=='unregistered':
                    facts.update(crossref='not-registered',article='not-linked')
                    failures.append([name,'doi-unregistered'])
                    continue
                require(agency=='Crossref','agency')
            except FAULTS:
                facts.update(agency='unconfirmed',article='not-checked',crossref='not-checked')
                failures.append([name,'doi-pending'])
                continue
        try:
            if current and name=='ai-convenor':
                facts['crossref']='not-applicable'
                datacite(net,rows[name],works)
                facts['registry']='DataCite'
                missing.discard(key)
                cr=None
            else:
                cr=net.crossref(key)
            if key in missing and name=='normative-translation-audit' and indexed_article(rows[name],cr,works):
                missing.remove(key)
                facts['discovery']='exact-doi-and-public-works'
            if cr:
                facts['registry']={k:cr[k] for k in ('volume','issue','page','article-number') if k in cr and re.fullmatch('[A-Za-z0-9–-]{1,32}',str(cr[k]))}
        except FAULTS as e:
            cr=None
            facts['registryError']=str(e) if isinstance(e,Hold) else 'incomplete'
            if current:
                failures.append([name,'registry'])
                facts['article']='not-checked'
                continue
        received=False
        try:
            body,url=net.resolve(key)
            received=True
            pub=parse_article(body,url,key,net)
            if current and name==ART_ID:
                crosscheck(rows[name],cr,works,handle(net,key))
                require(url==ART_URL==cr['resource']['primary']['URL'],'handle')
                row=dict(rows[name],doi=key)
                verify(pub,cr,works,row,False)
                require(all(row[k]==pub[k] for k in ('volume','issue','pages','article','issueYear','stage')),'conflict')
                missing.discard(key)
                if not rows[name]['doi'] and name not in exclusions and key not in exclusions:
                    art_ready=True
                    continue
            evidence.append((key,pub,cr))
        except FAULTS as e:
            code=str(e) if isinstance(e,Hold) else 'incomplete'
            facts['article']=code
            if current and name==ART_ID:
                failures.append([name,'doi-pending'])
                continue
            if current and not received and name in ('process-essentialism','normative-translation-audit',
                    'simultaneous-submission-bans','validation-recognition-gap','ai-convenor') and code in (
                    'http-403','unsafe-url','http-429','network','rate-limit','http-503'):
                try:
                    if name!='ai-convenor':
                        crosscheck(rows[name],cr,works,handle(net,key))
                    facts['support']='confirmed-registry-handle'
                    if key not in exclusions and name not in exclusions:
                        matched.append(name)
                    continue
                except FAULTS as err:
                    facts['support']=str(err) if isinstance(err,Hold) else 'incomplete'
                    failures.append([name,'registry'])
                    continue
            facts['support']=supplement(net,name,key)
            failures.append([name,code])
    if not interrupted and (not found or missing) and not any(x[0]=='crossref' for x in failures):
        failures.append(['crossref','missing'])
    proposed,new_reviews,diff,_=propose(rows,pairs,evidence,reviews,works=works,excluded=exclusions)
    diff['same']+=matched
    if art_ready:
        proposed[ART_ID]['doi']=DOIS[ART_ID]
        proposed[ART_ID].pop('citation')
        diff['update'].append(ART_ID)
    diff['hold']+=failures
    try:
        projection=inspect_changes(rows,pairs,proposed,new_reviews,diff)
        checks['scope']='ok'
    except FAULTS:
        projection=None
        checks['scope']='unsafe-change'
    if git(site,'rev-parse','HEAD')!=head or git(site,'status','--porcelain'):
        checks['source']='conflict'
    status='blocked' if any(x!='ok' for x in checks.values()) else 'review' if diff['hold'] else 'changes' if any(diff[k] for k in ('add','move','update','review')) else 'unchanged'
    if collect is not None and status!='blocked':
        collect(rows,pairs,proposed,new_reviews,diff)
    return dict(mode='dry-run',outcome=status,head=head,checks=checks,orcid=source,
                crossrefDiscovery=len(found) if not interrupted and not any(x[0]=='crossref' for x in failures) else None,
                sources=info,diff=diff,projection=projection if status!='blocked' else None)

def packet(r,run,attempt):
    require(re.fullmatch('[1-9][0-9]{0,18}',run) and re.fullmatch('[1-9][0-9]{0,4}',attempt),'run')
    d=r['diff']
    holds=[{'target':name if name in DOIS or name in ('crossref','orcid') else 'other','code':code}
        for name,code in d['hold']]
    if r['outcome']=='blocked' and any(x!='ok' for x in r.get('checks',{}).values()):
        holds.append({'target':'site','code':'mismatch'})
    if any(h['target']=='orcid' and h['code'] in ('works','reviews') for h in holds):
        holds=[h for h in holds if h!={'target':'orcid','code':'partial'}]
    if r['outcome']=='blocked' and not holds:
        holds.append({'target':'site','code':'job'})
    alternate=[{'target':NAMES[key],'code':v['article']} for key,v in r.get('sources',{}).items()
               if v.get('support')=='confirmed-registry-handle' and key in NAMES]
    return dict(run_id=run,attempt=int(attempt),mode='dry-run',outcome=r['outcome'],verified=False,
        deployed_sha='',added=len(d['add'])+len(d['review']),changed=len(d['move'])+len(d['update']),
        holds=holds,resolved=[],alternate=alternate)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--site',type=Path,default=current_site())
    parser.add_argument('--orcid',action='store_true',help='personal, non-commercial check only')
    parser.add_argument('--run-id')
    parser.add_argument('--attempt')
    args=parser.parse_args()
    root=Path(__file__).resolve().parent
    cache=root.parent/'orcid-public.json' if args.orcid else None
    require(not args.orcid or (not args.run_id and not cache.resolve().is_relative_to(args.site.resolve())),'private')
    prefs=root.parent/'exclusions.json'
    skipped=json.loads(prefs.read_text(encoding='utf8')) if not args.run_id and prefs.exists() else []
    require(isinstance(skipped,list) and all(isinstance(x,str) for x in skipped),'settings')
    r=audit(args.site.resolve(),Public(),cache,skipped)
    print(json.dumps(packet(r,args.run_id,args.attempt) if args.run_id else r,ensure_ascii=False,indent=2))
    return 2 if r['outcome']=='blocked' else 0

if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception:
        raise SystemExit('Audit stopped: invalid baseline, settings or source. No changes made.') from None
