"""Evidence -> conservative proposals. No renderer, Git mutation or publishing API."""
import hashlib
import re
from copy import deepcopy
from datetime import date
from html import unescape
from collections import defaultdict
from sources import DOIS, DOMAINS, ORCID, doi, require, Hold, safe_url
from catalog import document, norm, words, projection

FIELDS=('volume','issue','pages','article','issueYear')
PERSON='Masaya Ochiai'
CERN_TOC='https://e-publishing.cern.ch/index.php/CIJ/issue/view/280'
CERN_POLICY='https://e-publishing.cern.ch/index.php/CIJ/about'
AI_POLICY='https://link.springer.com/journal/146/submission-guidelines'
NAMES={v:k for k,v in DOIS.items()}

def clean(value):
    require(isinstance(value,str) and 0<len(value)<=500 and value==value.strip()
            and not re.search(r'[\x00-\x1f\x7f<>{}\[\]$\\|~' + chr(96) + r'*\u202a-\u202e\u2066-\u2069]|^[+=@#!-]|https?://',value,re.I),'unsafe')
    return value

def authors(cr):
    return [(words(a.get('given','')+' '+a.get('family','')),str(a.get('ORCID','')).removeprefix('https://orcid.org/')) for a in cr.get('author',[])]

def open_forum(policy):
    tree=document(policy)
    return (any(words(h.text_content())=='Open Forum' for h in tree.xpath('//h2|//h3|//h4|//h5')) and
            'No article is accepted without two complete and final reviews.' in words(tree.text_content()))

def parse_article(data,url,d,net):
    host=safe_url(url,DOMAINS[d.split('/')[0]])
    tree=document(data)
    meta=defaultdict(list)
    for el in tree.xpath('//meta[@name and @content]'):
        meta[el.get('name').lower()].append(words(el.get('content')))
    def one(*keys):
        for k in keys:
            if meta[k]:
                require(len(set(meta[k]))==1,'ambiguous')
                return meta[k][0]
        return ''
    require(doi(one('citation_doi','dc.identifier.doi','prism.doi','dc.identifier') or
                ('10.1629/uksg.776' if d==DOIS['third-option'] and b'doi.org/10.1629/uksg.776' in data else ''))==d,'doi')
    title=one('citation_title')
    venue=one('citation_journal_title')
    if d==DOIS['third-option'] and venue=='Insights':
        venue='Insights: the UKSG journal'
    names=[words(' '.join(reversed(name.split(', ',1)))) if ', ' in name else name for name in meta['citation_author']]
    # Bind identifiers to the same author object. Never search for an ID in the whole page.
    author_ids=meta['citation_author_orcid']
    linked=False
    if author_ids and len(names)==1:
        require(len(author_ids)==1 and names==[PERSON] and
                author_ids[0] in (ORCID,'https://orcid.org/'+ORCID),'author')
        linked=True
    for author in tree.xpath('//*[@itemprop="author" and @itemscope]'):
        labels=[words(n.text_content()) for n in author.xpath('.//*[@itemprop="name"]')]
        refs=author.xpath('.//a[starts-with(@href,"https://orcid.org/")]/@href')
        if refs and (PERSON in labels or 'https://orcid.org/'+ORCID in refs):
            require(labels==[PERSON] and names.count(PERSON)==1 and set(refs)=={'https://orcid.org/'+ORCID},'author')
            linked=True
    dateval=one('citation_online_date','citation_publication_date','citation_date').split('T')[0].replace('/','-')
    first,last=one('citation_firstpage'),one('citation_lastpage')
    volume,issue=one('citation_volume'),one('citation_issue')
    article=one('citation_article_number','citation_elocation_id')
    # Require both a publication signal and an actual article on the correct platform.
    text=words(tree.text_content())
    require(norm(title) in norm(text) and norm(PERSON) in norm(text),'article')
    require(not re.search(r'\b(retracted|retraction|withdrawn|correction|erratum|corrigendum|expression of concern|uncorrected proof|forthcoming|coming soon)\b',title+' '+' '.join(tree.xpath('//h1//text()')),re.I),'withdrawn')
    published=reviewed=False
    if host in {'riviste.unimi.it','e-publishing.cern.ch'}:
        published='Published '+dateval in text or 'Published: '+dateval in text
        if d==DOIS['ai-convenor']:
            toc=document(net.get(CERN_TOC)[0])
            require(any(norm(a.text_content())==norm(title) for a in toc.xpath('//a[@href=$url]',url=url))
                    and '10'==volume and '2'==issue and dateval in toc.text_content(),'toc')
            policy=words(document(net.get(CERN_POLICY)[0]).text_content())
            reviewed=('Categories Original articles' in text and 'Peer Review Process' in policy
                      and 'a minimum of 2 reviewers' in policy and 'double-blind review process' in policy)
    elif host=='insights.uksg.org':
        published=bool(one('citation_publication_date') and volume and 'Research Articles' in text)
    else:
        published=bool(re.search(r'\bPublished(?: online)?\s*:?\s+\d{1,2} [A-Z][a-z]+ \d{4}',text)
                       and one('citation_online_date','citation_publication_date'))
        if d.startswith('10.1007/s00146-') and host=='link.springer.com' and venue=='AI & SOCIETY':
            kind=one('citation_article_type','prism.section')
            if kind=='Open Forum' and 'Open Forum' in text:
                policy,final=net.get(AI_POLICY)
                reviewed=final==AI_POLICY and open_forum(policy) and (d==DOIS['normative-translation-audit']
                    or (url=='https://link.springer.com/article/'+d and names==[PERSON] and linked))
    stage='published' if volume else 'advance'
    require(volume or re.search('Advance (Access|Article)|Online First|First published online',text,re.I),'stage')
    return dict(doi=d,title=title,authors=names,venue=venue,date=dateval,volume=volume,issue=issue,
                article=article,pages=first+'–'+last if first and last else '',
                issueYear=dateval[:4] if volume and host in {'riviste.unimi.it','e-publishing.cern.ch'} else '',
                published=published,stage=stage,reviewed=reviewed,source=url,publisher_identity=linked)

def verify(e,cr,works,old,scholarly):
    key=doi(e['doi'])
    require(e.get('published') is True and e.get('stage') in ('advance','published'),'stage')
    require(not e.get('withdrawn') and not e.get('correction'),'withdrawn')
    require(e.get('type','journal-article')=='journal-article','type')
    safe_url(e['source'],DOMAINS.get(key.split('/')[0],set()))
    title,venue=clean(e['title']),clean(e['venue'])
    require(not re.search(r'^(?:correction|retraction|erratum|withdrawn|corrigendum|retracted)\b',title,re.I),'withdrawn')
    names=[clean(x) for x in e['authors']]
    require(names.count(PERSON)==1,'author')
    identity=key in works or e.get('publisher_identity') is True
    if cr is not None:
        require(doi(cr['DOI'])==key and cr.get('type')=='journal-article','type')
        require(not cr.get('update-to') and not cr.get('updated-by') and not cr.get('subtype')=='preprint','withdrawn')
        people=authors(cr)
        require([n for n,_ in people]==names and all(not o or (n==PERSON)==(o==ORCID) for n,o in people),'author')
        identity=identity or (PERSON,ORCID) in people
        require(norm(cr['title'][0])==norm(title) and norm(cr['container-title'][0])==norm(venue),'conflict')
        if not old or old['status']=='accepted' or key not in NAMES:
            require(len(cr['title'])==len(cr['container-title'])==1 and not cr.get('subtype'),'type')
            online=cr.get('published-online',{}).get('date-parts')
            if online:
                require(online==[list(map(int,e['date'].split('-')))],'conflict')
            for field,label in [('volume','volume'),('issue','issue'),('article-number','article'),('page','pages')]:
                if cr.get(field):
                    require(cr[field].replace('-','–')==e.get(label,'').replace('-','–'),'conflict')
    require(identity,'identity')
    try:
        day=date.fromisoformat(e['date'])
    except (ValueError,TypeError):
        raise Hold('date') from None
    require(day.isoformat()==e['date'] and day<=date.today(),'date')
    if old:
        require(norm(old['title'])==norm(title) and norm(old['venue'])==norm(venue) and old['authors']==names,'conflict')
        require(not old['date'] or old['date']==e['date'],'conflict')
    if not old:
        require(scholarly or e.get('reviewed') is True,'peer-status')
    for k in FIELDS:
        v=e.get(k,'')
        require(isinstance(v,str) and (not v or re.fullmatch(r'[A-Za-z0-9]{1,15}(?:[–-][A-Za-z0-9]{1,15})?',v)),'bibliography')
        if old and old.get(k) and v:
            require(old[k]==v,'conflict')
    require(not e.get('issueYear') or re.fullmatch('[12][0-9]{3}',e['issueYear']),'date')
    if e['stage']=='published':
        require(e.get('volume') and (e.get('article') or e.get('pages') or e.get('issue')
                or (old and (old.get('article') or old.get('pages')))),'bibliography')
    return key

def propose(rows,pairs,evidence,review_pairs,*,works=(),scholarly=False,mapping=None,excluded=()):
    records=deepcopy(rows)
    bydoi={doi(r['doi']):r['id'] for r in records.values() if r['doi']}
    require(len(bydoi)==sum(bool(r['doi']) for r in records.values()),'collision')
    diff={k:[] for k in ('add','move','update','review','hold','same','excluded')}
    mapping=mapping or {}
    groups=defaultdict(list)
    for d,e,cr in evidence:
        groups[doi(d)].append((e,cr))
    for d,group in sorted(groups.items()):
        name=bydoi.get(d) or mapping.get(d) or NAMES.get(d) or ('article-'+hashlib.sha256(d.encode()).hexdigest()[:12])
        old=records.get(name)
        if d in excluded or name in excluded:
            diff['excluded'].append(name)
            continue
        try:
            e,cr=group[0]
            require(all(x==e and y==cr for x,y in group),'collision')
            require(doi(e['doi'])==d,'doi')
            if old:
                require((not old['doi'] and mapping.get(d)==name) or old['doi']==d,'accepted-map')
            require(not any(norm(r['title'])==norm(e['title']) and r['id']!=name for r in records.values()),'collision')
            verify(e,cr,works,old,scholarly)
            row=deepcopy(old) if old else dict(id=name,note='',am='',path='',file='')
            if not old or old['status']!='published':
                row.update(title=e['title'],venue=e['venue'],authors=e['authors'],date=e['date'],doi=d,
                           status='published',path='/publication/'+name,file='_publications/'+e['date']+'-'+name+'.md')
            for k in FIELDS:
                if e.get(k):
                    row[k]=e[k]
            if row.get('stage')!='published':
                row['stage']=e['stage']
            if old==row:
                diff['same'].append(name)
                continue
            row.pop('citation',None)
            diff['add' if not old else 'move' if old['status']=='accepted' else 'update'].append(name)
            records[name]=row
            bydoi[d]=name
        except Hold as ex:
            diff['hold'].append([name,str(ex)])
        except (KeyError,IndexError,TypeError,ValueError,AttributeError):
            diff['hold'].append([name,'incomplete'])
    merged=set(pairs)
    titles={norm(j):j for j,y in pairs}
    for j,y in sorted(review_pairs):
        require(isinstance(y,int) and 1900<=y<=date.today().year,'year')
        title=titles.setdefault(norm(j),'AI & SOCIETY' if j=='AI & Society' else clean(j))
        if (title,y) not in merged and title not in excluded:
            merged.add((title,y))
            diff['review'].append([title,y])
    return records,merged,diff,projection(records,merged)

def next_step(*,prior,head,base,changed,own_breakage=False,recorded=False,verified=False):
    if verified:
        return 'done' if recorded else 'record-only'
    if head!=base:
        return 'stop-conflict'
    if own_breakage:
        return 'pause-revert' if prior=='deployed' else 'pause'
    if prior=='committed':
        return 'deploy-pending'
    if prior=='deployed':
        return 'verify-pending'
    if prior=='failed':
        return 'pause'
    return 'propose' if changed else 'no-deploy'
