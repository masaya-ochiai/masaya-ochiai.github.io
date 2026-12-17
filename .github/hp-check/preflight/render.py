"""Render an audited delta into a new, isolated directory, never the source checkout."""
from pathlib import Path, WindowsPath
from html import escape
import re
import shutil
from catalog import baseline, projection, read, norm, document, record_url, ART_ID, ART_URL
from plan import clean, PERSON
from sources import require, doi
from scope import inspect_changes

LIST='_pages/publications.html'
MAP='_pages/sitemap.md'
SERVICE='_pages/service.md'
ACCEPTED='<h2>Accepted for publication</h2>'
NOTICE='<p><small>'
REVIEW=re.compile(r'^- \*\*(.+?)\*\* — ad hoc referee, (\d{4}(?:, \d{4})*)$',re.M)

def safe(value):
    clean(value)
    require(not re.search(r'["&](?:#|[A-Za-z]+;)|[\r\n\u0085\u2028\u2029]',value),'unsafe')
    return value

def bibliographic(r):
    if r['stage']=='advance':
        return ' ('+r['date'][:4]+'). Advance Access.'
    v=r.get('volume')
    require(v and re.fullmatch('[A-Za-z0-9]+',v),'volume')
    for field in ('issue','article','pages','issueYear'):
        require(not r.get(field) or re.fullmatch('[A-Za-z0-9–-]{1,32}',r[field]),'metadata')
    return (' '+v+('('+r['issue']+')' if r.get('issue') else '')+
            (', Article '+r['article'] if r.get('article') else '')+
            (', '+r['pages'] if r.get('pages') else '')+
            (' ('+r['issueYear']+')' if r.get('issueYear') else '')+'.')

def article(r,previous=None):
    title,venue=safe(r['title']),safe(r['venue'])
    names=[safe(x) for x in r['authors']]
    require(all(' · ' not in x for x in names) and names.count(PERSON)==1,'authors')
    if r['doi']:
        require(doi(r['doi'])==r['doi'] and re.fullmatch('[a-z0-9./_-]+',r['doi']),'doi')
    require('"' not in title+venue and not r.get('paperurl'),'unsafe')
    url=record_url(r)
    details=bibliographic(r)
    who='Ochiai, Masaya' if names==[PERSON] else ', '.join(names)
    cite_details=details
    if r.get('issueYear')==r['date'][:4]:
        cite_details=details.removesuffix(' ('+r['issueYear']+').')+'.'
    citation=f'{escape(who,quote=False)}. {r["date"][:4]}. "{escape(title,quote=False)}." <i>{escape(venue,quote=False)}</i>{cite_details} {url}.'
    cite="citation: '"+citation.replace("'","''")+"'"
    if previous is not None:
        require(len(re.findall('^citation: ',previous,re.M))==1,'citation')
        md=re.sub('^citation: .+$',lambda _:cite,previous,flags=re.M)
    else:
        note=safe(r['note'])+'\n\n' if r['note'] else ''
        if r['id']==ART_ID:
            note=note.replace('Infinite Cube','*Infinite Cube*')
        md=(f'---\ntitle: "{title}"\ncollection: publications\ncategory: manuscripts\n'
            f'permalink: {r["path"]}\ndate: {r["date"]}\nvenue: "{venue}"\n{cite}\n---\n\n'
            f'{note}- [Version of Record]({url})\n')
    block=(f'<h3><a href="{r["path"]}">{escape(title)}</a></h3>\n\n<p>\n'
           f'  {escape(" · ".join(names))}<br>\n  <em>{escape(venue)}</em>{details}')
    if r['doi']:
        block+=f'<br>\n  DOI: <a href="{url}">{r["doi"]}</a>'
    block+='\n</p>\n'
    if r['note']:
        note_html=escape(safe(r['note']),quote=False)
        if r['id']==ART_ID:
            note_html=note_html.replace('Infinite Cube','<em>Infinite Cube</em>')
        block+='<p><strong>Plain-language note:</strong> '+note_html+'</p>\n'
    block+=f'\n<ul>\n  <li><a href="{url}">Version of Record</a></li>\n'
    if r['am']:
        block+=f'  <li><a href="{r["am"]}">Accepted Manuscript</a></li>\n'
    return md,block+'</ul>\n\n'

def render(site,before,pairs,after,newpairs,diff):
    impact=inspect_changes(before,pairs,after,newpairs,diff)['impact']
    view=projection(after,newpairs)
    out={}
    if LIST in impact:
        raw=read(site,LIST)
        require(raw.count(NOTICE)==1 and raw.count('<h2>Published</h2>')==1,'layout')
        body,notice=raw.split(NOTICE)
        articles,sep,accepted=body.partition(ACCEPTED)
        start=articles.index('<h3>')
        chunks=re.split(r'(?=<h3>)',articles[start:])[1:]
        ordered=projection(before,pairs)['published']
        require(len(chunks)==len(ordered) and all(c.startswith('<h3><a href="'+before[k]['path']+'">')
                                                   for k,c in zip(ordered,chunks)),'layout')
        blocks=dict(zip(ordered,chunks))
        if diff['move']:
            require(sep and '<ul>' in accepted and accepted.count('</ul>')==1,'layout')
            prefix,items=accepted.split('<ul>',1)
            entries=re.findall(r'  <li>.*?  </li>',items,re.S)
            keys=projection(before,pairs)['accepted']
            require(len(entries)==len(keys) and all(norm(before[k]['title']) in norm(document(item).text_content())
                    for k,item in zip(keys,entries)),'layout')
            retained=[item for k,item in zip(keys,entries) if k not in diff['move']]
            accepted=prefix+'<ul>\n'+'\n'.join(retained)+'\n</ul>\n' if retained else ''
            if not retained:
                sep=''
                notice=notice.removeprefix('\nBibliographic details for forthcoming articles will be updated when they are publicly available. ')
                notice='\n'+notice.lstrip('\n')
        for key in diff['add']+diff['move']+diff['update']:
            row=after[key]
            old=read(site,row['file']) if key in diff['update'] else None
            require(old is not None or not (site/row['file']).exists(),'collision')
            md,block=article(row,old)
            if old is not None and key==ART_ID and not before[key]['doi']:
                url=record_url(row)
                require(md.count('('+ART_URL+')')==1 and blocks[key].count(ART_URL)==1,'publisher-only')
                md=md.replace('('+ART_URL+')','('+url+')')
                prior=blocks[key].replace(ART_URL,url)
                suffix=bibliographic(row)+'\n</p>'
                require(prior.count(suffix)==1,'publisher-only')
                block=prior.replace(suffix,bibliographic(row)+f'<br>\n  DOI: <a href="{url}">{row["doi"]}</a>\n</p>')
            elif old is not None:
                # Only replace the bibliographic suffix of the existing list entry.
                block,n=re.subn(r'(?<=</em>)[^<]+(?=<br>)',lambda _:bibliographic(row),blocks[key])
                require(n==1,'layout')
            out[row['file']]=md
            blocks[key]=block
        out[LIST]=articles[:start]+''.join(blocks[k] for k in view['published'])+sep+accepted+NOTICE+notice
    if MAP in impact:
        raw=read(site,MAP)
        lines=re.findall(r'^  - \[.*?\]\((/publication/[^)]+)\)$',raw,re.M)
        require(lines==projection(before,pairs)['paths'],'sitemap')
        existing=[line for line in raw.splitlines() if line.startswith('  - [') and '](/publication/' in line]
        old=dict(zip(lines,existing))
        ordered=[]
        for key in view['published']:
            row=after[key]
            label=escape(safe(row['title'].split(': ',1)[0]),quote=False)
            ordered.append(old.get(row['path'],f"  - [{label}]({row['path']})"))
        require('\n'.join(existing) in raw,'layout')
        out[MAP]=raw.replace('\n'.join(existing),'\n'.join(ordered),1)
    if SERVICE in impact:
        raw=read(site,SERVICE)
        section='\n'.join(m[0] for m in REVIEW.finditer(raw))
        require(section and raw.count(section)==1,'layout')
        entries=[]
        for j,years in view['service'].items():
            safe(j)
            require(re.fullmatch(r"[\w][\w &.,:’'()\-]{1,130}",j),'journal')
            entries.append('- **'+j+'** — ad hoc referee, '+', '.join(map(str,years)))
        out[SERVICE]=raw.replace(section,'\n'.join(entries))
    require(sorted(out)==impact,'scope')
    return out

def inventory(root):
    import hashlib
    result={}
    for f in root.rglob('*'):
        name=f.relative_to(root).as_posix()
        if name.split('/')[0]=='.git':
            continue
        require(not f.is_symlink() and (not isinstance(f,WindowsPath) or not f.is_junction()),'link')
        if f.is_file():
            result[name]=hashlib.sha256(f.read_bytes()).hexdigest()
    return result

def stage(site,target,before,pairs,after,newpairs,diff):
    site,target=site.resolve(),target.resolve()
    require(not target.exists() and not target.is_relative_to(site) and not site.is_relative_to(target),'destination')
    files=render(site,before,pairs,after,newpairs,diff)
    prior=inventory(site)
    shutil.copytree(site,target,ignore=shutil.ignore_patterns('.git'),symlinks=True)
    for name,content in files.items():
        path=target/name
        require(path.resolve().is_relative_to(target) and not path.is_symlink(),'destination')
        eol='\r\n' if path.exists() and b'\r\n' in path.read_bytes() else '\n'
        path.write_text(content,encoding='utf8',newline=eol)
    now=inventory(target)
    require(prior.keys()<=now.keys() and {k for k in now if now[k]!=prior.get(k)}==files.keys(),'scope')
    actual,found=baseline(target)
    require(found==newpairs and actual.keys()==after.keys(),'roundtrip')
    for k,r in after.items():
        for field,value in r.items():
            require(actual[k].get(field,'')==value,'roundtrip-'+field)
    return sorted(files)
