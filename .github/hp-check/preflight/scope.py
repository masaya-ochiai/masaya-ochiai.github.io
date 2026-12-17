"""Reject unsafe proposals before rendering. This module never writes site files."""
import re
from datetime import date
from catalog import projection,record_url,norm,ART_ID
from sources import doi,require,DOIS

def inspect_changes(before,old_reviews,after,new_reviews,diff):
    require(before.keys()<=after.keys() and old_reviews<=new_reviews,'deletion')
    additions=set(diff['add'])
    moves=set(diff['move'])
    updates=set(diff['update'])
    changes=additions|moves|updates
    require(len(changes)==sum(len(diff[k]) for k in ('add','move','update')),'collision')
    require(additions==after.keys()-before.keys() and
            changes=={k for k,v in after.items() if before.get(k)!=v},'unexpected-change')
    require(new_reviews-old_reviews=={tuple(x) for x in diff['review']},'review-scope')
    require(not changes.intersection(k for k,reason in diff['hold']),'unresolved')
    old_view=projection(before,old_reviews)
    view=projection(after,new_reviews)
    require(set(old_view['paths'])<=set(view['paths']) and set(old_view['files'])<=set(view['files']),'permalink')
    files=set()
    keys=set()
    for k,item in after.items():
        require(item['id']==k and re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',k),'unsafe-id')
        if item['doi']:
            key=doi(item['doi'])
            require(key not in keys,'duplicate-doi')
            keys.add(key)
        if k not in changes:
            continue
        require(item['status']=='published','stage')
        if not item['doi']:
            require(k in moves and not before[k]['doi'] and norm(before[k]['title'])==norm(item['title'])
                    and before[k]['venue']==item['venue'],'publisher-only')
            record_url(item)
        if k in updates:
            old=before[k]
            require(old['status']=='published','stage')
            immutable=('path','file','date','title','authors','venue','am','note')
            require(item['doi']==old['doi'] or
                    (k==ART_ID and not old['doi'] and item['doi']==DOIS[k]),'protected-field')
            require(all(old.get(f)==item.get(f) for f in immutable),'protected-field')
            require(not any(old.get(f) and old[f]!=item.get(f) for f in
                            ('volume','pages','issue','issueYear','article')),'metadata-loss')
        else:
            if k in moves:
                old=before[k]
                require(old['status']=='accepted' and old['authors']==item['authors']
                        and old['note']==item['note'] and (not old['doi'] or old['doi']==item['doi']),'accepted')
            require(not item.get('am') and not item.get('paperurl'),'pdf')
            require(item['path']=='/publication/'+k,'permalink')
        require(date.fromisoformat(item['date']).isoformat()==item['date'] and
                item['file']=='_publications/'+item['date']+'-'+k+'.md','path')
        require('paperurl' not in item,'pdf')
        files.add(item['file'])
    require(len(files)==len(changes),'path')
    if changes:
        files.add('_pages/publications.html')
    if additions or moves:
        files.add('_pages/sitemap.md')
    if new_reviews!=old_reviews:
        files.add('_pages/service.md')
    return {'impact':sorted(files),'published':len(view['published']),'accepted':len(view['accepted']),
            'individual':len(view['paths']),'journals':len(view['service']),'deletions':0}
