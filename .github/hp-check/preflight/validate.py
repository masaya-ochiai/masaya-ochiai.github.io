"""Check actual build contents. No network or deployment status is simulated here."""
import re
from pathlib import Path
from urllib.parse import urljoin,urlsplit
import sys
from catalog import baseline, site_checks, AM, document, SITE
from sources import require
from render import inventory

class Built:
    def __init__(self,html):
        self.root=html.resolve()
    def file(self,url):
        require(url.startswith(SITE+'/'),'host')
        name=urlsplit(url).path[1:]
        if not name or name.endswith('/'):
            name+='index.html'
        path=self.root/name
        if not path.is_file() and not path.suffix:
            path=path.with_suffix('.html')
        require(path.resolve().is_relative_to(self.root) and path.is_file(),'broken-link')
        return path
    def get(self,url,*args):
        return self.file(url).read_bytes(),url

def verify_build(source,html):
    from pypdf import PdfReader
    rows,pairs=baseline(source)
    net=Built(html)
    checks=site_checks(source,rows,net,None,rendered=True)
    failed={k:v for k,v in checks.items() if v!='ok'}
    require(not failed,'content '+str(failed))
    links=0
    for k in checks:
        if k.endswith(('.xml','.png','.pdf')) or k in ('/about/','/about.html'):
            continue
        data=net.get(SITE+k)[0]
        tree=document(data)
        for href in tree.xpath('//a/@href|//img/@src|//link[@rel="stylesheet"]/@href|//script/@src'):
            target=urljoin(SITE+k,href)
            if target.startswith(SITE+'/'):
                net.file(target)
                links+=1
    files=inventory(html)
    for name in files:
        p=Path(name)
        require(not any(s.lower() in {'.git','.github','node_modules','private-app','fixtures','preflight','.bundle'} for s in p.parts)
                and p.suffix.lower() not in {'.gs','.env','.pem','.key','.log','.mjs','.cjs','.cmd','.ps1'}
                and p.name.lower() not in {'exclusions.json','orcid-public.json','result.json','manifest-hp.json','status.md','agents.md'},'private')
        if p.suffix in ('.html','.xml','.json','.js','.md','.txt','.yml','.yaml','.py','.ipynb'):
            require(not re.search(rb'github_pat_|gh[pousr]_[a-zA-Z0-9]{20}|-----BEGIN [A-Z ]*PRIVATE KEY|ya29\.[\w-]{10}|HP_EXCLUSIONS|ACTIONS_TOKEN|HISTORY_GID|ISSUES_GID|BOOK_ID|hp1/[^/]+/access/',(html/p).read_bytes()),'secret')
    pdf=PdfReader(net.file(SITE+AM))
    texts=[p.extract_text() for p in pdf.pages]
    require(len(texts)==35 and all(len(t.strip())>100 for t in texts) and
            all(x in texts[0] for x in ('Accepted Manuscript','Version of Record','10.1007/s11229-026-05580-3')),'pdf')
    return dict(pages=len(checks),internal=links,pdf=len(texts),journals=len({j for j,y in pairs}))

def compare(old,new):
    a,b=inventory(old),inventory(new)
    require(a.keys()<=b.keys(),'asset-loss')
    for name in a.keys()|b.keys():
        if name.endswith(('.xml','.html','redirects.json')):
            continue
        require(a.get(name)==b.get(name),'asset-change')
    return len(a)

if __name__=='__main__':
    source,html=map(Path,sys.argv[1:3])
    print(verify_build(source,html))
    if len(sys.argv)>3:
        print('baseline files preserved',compare(Path(sys.argv[3]),html))
