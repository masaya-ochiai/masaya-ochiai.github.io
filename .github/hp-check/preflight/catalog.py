"""Inspect the current Academic Pages layout. All projections are in memory."""
from pathlib import Path
import re
import hashlib
from html import unescape
from urllib.parse import urljoin, urlsplit
from lxml import html, etree
from sources import SITE, ORCID, GITHUB, REPO, DOIS, Hold, require, doi

AM='/files/process-essentialism-synthese-accepted-manuscript.pdf'
AM_HASH='90d7eeea9590519b95080604a0d49331828b555c02f65a7ef1234ae2f8ba00a1'
NAV=['/','/media/','/publications/','/service/']
ART_ID='arbitraging-the-absolute'
ART_URL='https://riviste.unimi.it/index.php/artology/article/view/30696'
ART_TITLE='Arbitraging the Absolute: The Infinite Cube and the Pricing of Infinity A Financial Response to W. J. T. Mitchell'

def record_url(row):
    if row['doi']:
        return 'https://doi.org/'+doi(row['doi'])
    # Only this article was verified independently of its unresolved DOI.
    require(row['id']==ART_ID and row['title']==ART_TITLE and row['authors']==['Masaya Ochiai']
            and row['venue']=='Artology: Studies in the Arts' and row['date']=='2026-10-14'
            and row['status']==row['stage']=='published' and row['volume']==row['issue']=='1'
            and row['issueYear']=='2026' and not row.get('pages') and not row.get('article')
            and row['file']=='_publications/2026-10-14-'+ART_ID+'.md'
            and row['path']=='/publication/'+ART_ID and not row['am'],'publisher-only')
    return ART_URL

LOCKED={
    'process-essentialism':'process-essentialism-and-the-epistemology-of-academic-knowledge',
    'third-option':'the-third-option-ai-training-data-licensing',
    'simultaneous-submission-bans':'simultaneous-submission-bans-as-peer-review-congestion-control',
}
def document(data):
    return html.fromstring(data,parser=html.HTMLParser(encoding='utf-8',no_network=True))

def words(s):
    return ' '.join(unescape(s).split())

def norm(s):
    return ''.join(c for c in words(s).casefold() if c.isalnum())

def body(text):
    require(text.startswith('---\n') and '\n---\n' in text,'layout')
    return text.split('\n---\n',1)[1]

def prop(text,key):
    m=re.search('^'+key+r': (.+)$',text,re.M)
    require(m,'layout')
    return m[1].strip('"').strip("'")

def read(base,path):
    f=(base/path).resolve()
    require(f.is_relative_to(base.resolve()) and f.is_file(),'source')
    return f.read_text(encoding='utf8')

def baseline(base):
    docs=sorted((base/'_publications').glob('*.md'))
    page=document(body(read(base,'_pages/publications.html')))
    rows={}
    for f in docs:
        relative=f.relative_to(base).as_posix()
        raw=read(base,relative)
        date=prop(raw,'date')
        name=f.stem[11:]
        path=prop(raw,'permalink')
        require(re.fullmatch('[a-z0-9-]+',name) and path=='/publication/'+LOCKED.get(name,name)
            and prop(raw,'collection')=='publications' and prop(raw,'category')=='manuscripts','layout')
        a=page.xpath('//h3/a[@href=$p]',p=path)
        require(len(a)==1 and a[0].text_content()==prop(raw,'title'),'mismatch')
        p=a[0].getparent().getnext()
        refs=p.xpath('./a/@href')
        publisher_only=name==ART_ID and not refs
        if publisher_only:
            require('doi' not in p.text_content().lower() and 'doi.org/' not in raw and
                    DOIS[ART_ID] not in raw,'unresolved-doi')
        else:
            require(len(refs)==1,'doi')
        d='' if publisher_only else doi(refs[0])
        extra=p.getnext()
        note=''
        if extra.tag=='p':
            require(words(extra.text_content()).startswith('Plain-language note: '),'layout')
            note=words(extra.text_content()).removeprefix('Plain-language note: ')
            extra=extra.getnext()
        require(extra.tag=='ul','layout')
        links=re.findall(r'\]\(([^)]+)\)',raw)
        target=ART_URL if publisher_only else 'https://doi.org/'+d
        require(links==extra.xpath('.//a/@href') and links and links[0]==target
                and (note in raw or (name==ART_ID and note.replace('Infinite Cube','*Infinite Cube*') in raw))
                and (target if publisher_only else d) in prop(raw,'citation')
                and prop(raw,'venue')==p.xpath('./em')[0].text_content(),'mismatch')
        # Each current article is checked against both its citation and the list.
        listing=words(p.text_content())
        facts={'volume':'','issue':'','article':'','pages':'','issueYear':'','stage':'advance'}
        m=re.fullmatch(r' ([A-Za-z0-9]+)(?:\(([A-Za-z0-9]+)\))?(?:, Article (\w+))?(?:, ([A-Za-z0-9–-]+))?(?: \((\d{4})\))?\.',(p.xpath('./em')[0].tail or '').rstrip())
        if m:
            facts.update(dict(zip(['volume','issue','article','pages','issueYear'],m.groups(''))))
            require(any(facts[k] for k in ('issue','article','pages')),'bibliography')
            if name in ('process-essentialism','third-option'):
                require(facts['article'] and facts['issueYear'],'bibliography')
            facts['stage']='published'
        else:
            require('Advance Access.' in listing and 'Advance Access.' in raw,'layout')
        names=words(p.text or '').split(' · ')
        require(names.count('Masaya Ochiai')==1 and name not in rows,'layout')
        rows[name]=dict(id=name,title=prop(raw,'title'),authors=names,venue=prop(raw,'venue'),
                        date=date,doi=d,status='published',path=path,file=relative,note=note,
                        am=AM if AM in links else '',citation=prop(raw,'citation'),**facts)
        require(record_url(rows[name])==target,"record")
    for item in page.xpath('//h2[.="Accepted for publication"]/following-sibling::ul[1]/li'):
        text=words(item.text_content())
        title=re.search(r'Masaya Ochiai, “(.+?),”',text)
        require(title,'layout')
        d=item.xpath('./a/@href')
        key=doi(d[0]) if d else ''
        if key==DOIS['validation-recognition-gap']:
            name='validation-recognition-gap'
        elif key:
            require(len(d)==1 and re.fullmatch(r'[a-z0-9./_-]+',key) and
                    d==['https://doi.org/'+key] and text.startswith('Masaya Ochiai, “') and
                    'sole-authored peer-reviewed articles' in words(item.getparent().getprevious().text_content()) and
                    words(item.text)=='Masaya Ochiai, “'+title[1]+',”' and
                    len(item.xpath('./em'))==1 and len(item.xpath('./p'))==1,'accepted-map')
            name='article-'+hashlib.sha256(key.encode()).hexdigest()[:12]
        else:
            require(not key and title[1]=='Arbitraging the Absolute: The Infinite Cube and the Pricing of Infinity: A Financial Response to W. J. T. Mitchell','accepted-map')
            name='arbitraging-the-absolute'
        require(name not in rows,'collision')
        rows[name]=dict(id=name,title=title[1],authors=['Masaya Ochiai'],venue=item.xpath('./em')[0].text_content(),
                        doi=key,status='accepted',path='',date='',file='',am='',stage='accepted',
                        note=words(item.xpath('./p')[0].text_content()).removeprefix('Plain-language note: '))
    review=read(base,'_pages/service.md')
    entries=re.findall(r'^- \*\*(.+?)\*\* — ad hoc referee, (\d{4}(?:, \d{4})*)$',review,re.M)
    pairs={(j,int(y)) for j,years in entries for y in years.split(', ')}
    require(len(pairs)==sum(len(ys.split(', ')) for _,ys in entries) and
            len({norm(j) for j,_ in entries})==len(entries)==review.count(' — ad hoc referee,'),'review-scope')
    paths=[r['path'] for r in rows.values() if r['path']]
    require(len(page.xpath('//h3/a'))==len(paths) and set(LOCKED)<=rows.keys()
            and len({r['doi'] for r in rows.values()})==len(rows)
            and all(rows[k]['doi']==DOIS[k] for k in LOCKED)
            and rows['process-essentialism']['am']==AM
            and set(paths)==set(re.findall(r'\]\((/publication/[^)]+)\)',read(base,'_pages/sitemap.md')))
            and len(pairs)>0,'migration')
    require(hashlib.sha256((base/AM[1:]).read_bytes()).hexdigest()==AM_HASH,'pdf')
    return rows,pairs

def projection(rows,pairs):
    papers=sorted((r for r in rows.values() if r['status']=='published'),key=lambda x:(-int(x['date'].replace('-','')),x['id']))
    accepted=[k for k,r in rows.items() if r['status']=='accepted']
    paths=[p['path'] for p in papers]
    require(len(paths)==len(set(paths)) and all(re.fullmatch('/publication/[a-z0-9-]+',p) for p in paths),'collision')
    years={}
    for journal,y in sorted(pairs):
        years.setdefault(journal,[]).append(y)
    return dict(published=[r['id'] for r in papers],accepted=accepted,showAccepted=bool(accepted),
                paths=paths,files=[r['file'] for r in papers],sitemap=paths,service=years,
                am=[p['am'] for p in papers if p['am']],keepNotice=True)

def local_links(section):
    return [a.removeprefix(SITE) for a in section.xpath('.//a/@href')]

def verify_page(tree, path, title, allowed_paths):
    """Check the destination and identity, including links outside the article body."""
    expected=SITE+path
    require(tree.xpath('//link[@rel="canonical"]/@href')==[expected] and
            tree.xpath('//meta[@property="og:url"]/@content')==[expected],'canonical')
    headings=tree.xpath('//h1[@class="page__title"]')
    social=tree.xpath('//meta[@property="og:title"]/@content')
    require(len(headings)==len(social)==1 and
            norm(social[0])==norm(headings[0].text_content())==norm(title),'title')
    require(not tree.xpath('//base[@href]'),'base')
    for value in tree.xpath('//a[@href]/@href'):
        require(value and not value.startswith('//') and '\\' not in value,'links')
        link=urlsplit(urljoin(expected,value))
        require(link.scheme in {'https','mailto'},'links')
        if link.hostname==urlsplit(SITE).hostname:
            require(link.netloc==link.hostname and (link.path or '/') in allowed_paths,'internal-link')

def verify_redirect(raw):
    tree=document(raw)
    target=SITE+'/'
    refresh=[n.get('content','') for n in tree.xpath('//meta[@http-equiv]')
             if n.get('http-equiv').lower()=='refresh']
    require(tree.xpath('//link[@rel="canonical"]/@href')==[target]
            and refresh==['0; url='+target] and local_links(tree)==['/'],'redirect')

def site_checks(base,rows,net,sha,*,rendered=False):
    results={}
    pages={'/':'about.md','/media/':'media.md','/service/':'service.md',
           '/sitemap/':'sitemap.md','/404.html':'404.md','/publications/':'publications.html'}
    titles={path:prop(read(base,'_pages/'+name),'title') for path,name in pages.items()}
    article_paths={r['path'] for r in rows.values() if r['path']}
    titles.update({r['path']:r['title'] for r in rows.values() if r['path']})
    allowed_paths=set(titles)|{AM,'/sitemap.xml','/about/','/about.html'}
    def check(name,func):
        try:
            func()
            results[name]='ok'
        except Hold as ex:
            results[name]=str(ex)
        except (KeyError,IndexError,ValueError,TypeError,etree.LxmlError,AttributeError):
            results[name]='layout'
    def git():
        repo=net.json(GITHUB)
        require(repo['default_branch']=='master' and repo['full_name']==REPO and repo['has_pages'],'repository')
        b=net.json(GITHUB+'/branches/master')
        require(b['commit']['sha']==sha,'head')
        dep=net.json(GITHUB+'/deployments?environment=github-pages&per_page=1')[0]
        require(dep['sha']==sha and dep['ref']=='master' and type(dep['id']) is int,'deployment')
        status=net.json(GITHUB+'/deployments/'+str(dep['id'])+'/statuses')[0]
        require(status['state']=='success' and status['environment_url']==SITE+'/','deployment')
    if not rendered:
        check('github',git)
    def section(path):
        raw,final=net.get(SITE+path)
        require(final==SITE+path,'redirect')
        tree=document(raw)
        verify_page(tree,path,titles[path],allowed_paths)
        require(tree.xpath('//nav[@class="greedy-nav"]//a/@href')==[SITE+'/']+[SITE+s for s in NAV],'nav')
        require(any(hashlib.sha256(token).hexdigest()=='b9f96f4a6efd44ed8968f5631755298b3ed5e663843f8e72c62ec9ba9301f991'
                    for token in re.findall(rb'\bG-[A-Z0-9]{10}\b',raw)) and tree.xpath('//meta[@property="og:title"]') and
                tree.xpath('//meta[@property="og:url"]'),'metadata')
        if path!='/404.html':
            require(ORCID.encode() in raw and b'profile.png' in raw and b'philpeople.org' in raw
                    and b'scholar.google.com' in raw, 'profile')
        return tree.xpath('//section[@class="page__content"]')[0]
    def publications():
        sec=section('/publications/')
        src=document(body(read(base,'_pages/publications.html')))
        require(norm(src.text_content())==norm(sec.text_content()),'body')
        require(local_links(src)==local_links(sec),'links')
    check('/publications/',publications)
    def markdown(path,file):
        sec=section(path)
        src=body(read(base,'_pages/'+file+'.md'))
        require(local_links(sec)==re.findall(r'\]\(([^)]+)\)',src),'links')
        src=re.sub(r'\[([^]]+)\]\([^)]+\)',r'\1',src)
        require(norm(src)==norm(sec.text_content()),'body')
    for path,file in [('/','about'),('/media/','media'),('/service/','service'),('/sitemap/','sitemap'),('/404.html','404')]:
        check(path,lambda:markdown(path,file))
    for alias in ('/about/','/about.html'):
        check(alias,lambda:verify_redirect(net.get(SITE+alias)[0]))
    def individual(r):
        sec=section(r['path'])
        links=local_links(sec)
        actual=norm(sec.text_content())
        require(norm(r['note']) in actual and norm(document('<div>'+r['citation'].replace("''","'")+'</div>').text_content()) in actual
                and norm(r['title']) in norm(sec.getroottree().getroot().text_content()),'citation')
        require(record_url(r) in links and (not r['am'] or r['am'] in links),'links')
    for r in rows.values():
        if r['path']:
            check(r['path'],lambda:individual(r))
    def xml():
        raw,_=net.get(SITE+'/sitemap.xml','application/xml')
        loc=etree.fromstring(raw,parser=etree.XMLParser(resolve_entities=False,no_network=True)).xpath('//*[local-name()="loc"]/text()')
        require(len(set(loc))==len(loc) and all(SITE+url in loc for url in NAV+['/sitemap/']+[r['path'] for r in rows.values() if r['path']])
                and SITE+'/404.html' not in loc
                and {u for u in loc if u.startswith(SITE+'/publication/')}=={SITE+s for s in article_paths},'sitemap')
    check('/sitemap.xml',xml)
    def binary(path,kind):
        content,_=net.get(SITE+path,kind,10_000_000)
        require(content==(base/path[1:]).read_bytes(),'changed')
    check(AM,lambda:binary(AM,'application/pdf'))
    check('/images/profile.png',lambda:binary('/images/profile.png','image/png'))
    def missing():
        data,_=net.get(SITE+'/growthlab-nonexistent-page-check/',expected=404)
        require(b'Page Not Found' in data and b'does not exist' in data,'404')
    if not rendered:
        check('missing',missing)
    return results
