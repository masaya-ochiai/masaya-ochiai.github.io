"""ORCID opt-in, on-demand. Keep only public Works DOI keys and journal/year pairs."""
from sources import ORC, ORCID, Hold, require, doi
import re
import html
import datetime

def public_works(net):
    record=net.json(ORC+'/works')
    require(record.get('path')=='/'+ORCID+'/works','owner')
    groups=record['group']
    require(isinstance(groups,list),'works')
    result=set()
    for group in groups:
        ids=set()
        for e in group['external-ids']['external-id']:
            if e.get('external-id-type')=='doi' and e.get('external-id-relationship')=='self':
                ids.add(doi(e.get('external-id-value')))
        require(len(ids)==1 and not ids.intersection(result),'works')
        result.update(ids)
    return result

def journal(net,issn):
    require(re.fullmatch('[0-9]{4}-[0-9]{3}[0-9X]',issn),'issn')
    record=net.json('https://api.crossref.org/journals/'+issn)['message']
    require(issn in record.get('ISSN',[]),'issn')
    title=html.unescape(record['title']).strip()
    require(re.fullmatch(r"[\w][\w &.,:’'()\-]{1,130}",title) and
            title.lower() not in ('springer nature','elsevier','wiley','taylor & francis'),'journal')
    return title

def public_reviews(net,*,totals=None):
    record=net.json(ORC+'/peer-reviews')
    require(record.get('path')=='/'+ORCID+'/peer-reviews','owner')
    pairs, titles, incomplete = set(), {}, False
    seen={}
    for group in record['group']:
        for block in group['peer-review-group']:
            for item in block['peer-review-summary']:
                if item.get('visibility')!='public' or item.get('reviewer-role')!='reviewer' or item.get('review-type')!='review':
                    continue
                year=(((item.get('completion-date') or {}).get('year')) or {}).get('value','')
                issn=re.fullmatch(r'issn:(\d{4}-\d{3}[\dX])',item.get('review-group-id') or '',re.I)
                if not (issn and re.fullmatch(r'\d{4}',str(year)) and 1900<=int(year)<=datetime.date.today().year):
                    incomplete=True
                    continue
                key=issn[1].upper()
                if key not in titles:
                    try:
                        titles[key]=journal(net,key)
                    except (Hold,TypeError,KeyError,ValueError):
                        titles[key]=None
                if titles[key]:
                    if totals is not None:
                        ident=item.get('put-code')
                        if type(ident) is not int or ident<=0 or (ident in seen and seen[ident]!=(key,int(year))):
                            incomplete=True
                            continue
                        seen[ident]=(key,int(year))
                    pairs.add((titles[key],int(year)))
                else:
                    incomplete=True
    if totals is not None and not incomplete:
        totals.update(completed=len(seen),journals=len({j for j,_ in pairs}))
    return pairs,incomplete
