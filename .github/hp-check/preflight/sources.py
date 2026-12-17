"""Read-only HTTPS transport for public records. Never persist responses."""
import json
import hashlib
from pathlib import Path
import re
import socket
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit, quote, urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.error import HTTPError, URLError

SITE = 'https://masaya-ochiai.github.io'
def current_site():
    root=Path(__file__).resolve().parents[2]
    if root.name=='.github':
        return root.parent
    from development import local_site
    return local_site()

def researcher():
    site=current_site()
    config=(site/'_config.yml').read_text(encoding='utf8')
    ids=re.findall(r'^ +orcid +: "https://orcid.org/([0-9X-]{19})"$',config,re.M)
    if len(ids)!=1 or hashlib.sha256(ids[0].encode()).hexdigest()!='dc296a6c4f289f04593f4c40cde13527516caec86258ad2e73b64c1cdbe87106':
        raise ValueError('Researcher configuration mismatch')
    return ids[0]

ORCID = researcher()
CROSS = 'https://api.crossref.org/works'
ORC = 'https://pub.orcid.org/v3.0/' + ORCID
REPO = 'masaya-ochiai/masaya-ochiai.github.io'
GITHUB = 'https://api.github.com/repos/' + REPO
DOIS = {
    'process-essentialism':'10.1007/s11229-026-05580-3',
    'third-option':'10.1629/uksg.776',
    'simultaneous-submission-bans':'10.3138/jsp-2025-0006',
    'validation-recognition-gap':'10.1093/reseval/rvag047',
    'arbitraging-the-absolute':'10.54103/artology/30696',
    'normative-translation-audit':'10.1007/s00146-026-03362-6',
    'ai-convenor':'10.23726/cij.2026.1824',
}
DOMAINS = {
    '10.1007':{'link.springer.com'},
    '10.1629':{'insights.uksg.org'},
    '10.3138':{'utppublishing.com','www.utppublishing.com','utpjournals.press','www.utpjournals.press'},
    '10.1093':{'academic.oup.com'},
    '10.54103':{'riviste.unimi.it'},
    '10.23726':{'e-publishing.cern.ch'},
}
HOSTS = {'masaya-ochiai.github.io','api.crossref.org','api.datacite.org','pub.orcid.org','api.github.com','doi.org'} | set.union(*DOMAINS.values())

class Hold(Exception):
    """A fixed diagnostic code, never raw HTTP text."""
    pass

def require(ok, reason='incomplete'):
    if not ok:
        raise Hold(reason)

def doi(value):
    value = re.sub(r'^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)', '', str(value or '').strip().lower())
    require(len(value) <= 192 and re.fullmatch(r'10\.[0-9]{4,9}/[a-z0-9._;/():-]+',value)
            and all(p not in ('','.','..') for p in value.split('/')), 'doi')
    return value

def safe_url(value, hosts=HOSTS):
    try:
        p = urlsplit(value)
        require(p.scheme=='https' and p.netloc in hosts and not re.search(r'[\x00-\x20\\<>"{}]',value)
                and len(value) <= 4096, 'unsafe-url')
        return p.hostname
    except (TypeError, ValueError):
        raise Hold('unsafe-url') from None

class Direct(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

class Public:
    def __init__(self, opener=None, sleep=time.sleep):
        self.open = opener or build_opener(Direct()).open
        self.sleep = sleep
        self.requests = 0

    def get(self, url, accept='text/html', limit=4_000_000, hosts=None, expected=200):
        allowed = hosts or {safe_url(url)}
        for hop in range(6):
            safe_url(url, allowed & HOSTS)
            if urlsplit(url).hostname=='api.datacite.org':
                require(url=='https://api.datacite.org/dois/'+DOIS['ai-convenor'] and hop==0,'unsafe-url')
            for n in range(3):
                self.requests += 1
                require(self.requests <= 250, 'limit')
                req = Request(url,headers={'Accept':accept,'User-Agent':'AcademicSiteAudit/1.0 (+https://masaya-ochiai.github.io/)'})
                try:
                    with self.open(req,timeout=12) as r:
                        require(r.status==expected, 'status')
                        body = r.read(limit+1)
                        require(0 < len(body) <= limit,'size')
                        return body,url
                except HTTPError as e:
                    with e:
                        if e.code==expected:
                            body=e.read(limit+1)
                            require(0<len(body)<=limit,'size')
                            return body,url
                        if e.code in (301,302,303,307,308) and e.headers.get('Location'):
                            url = urljoin(url,e.headers['Location'])
                            if url.startswith('http://insights.uksg.org/articles/'):
                                url = 'https:'+url[5:]
                            break
                        if n==2 or (e.code!=429 and e.code<500):
                            raise Hold('http-'+str(e.code)) from None
                        wait = e.headers.get('Retry-After','')
                        try:
                            seconds = int(wait) if wait.isdigit() else (parsedate_to_datetime(wait)-datetime.now(timezone.utc)).total_seconds() if wait else 2**n
                        except (ValueError, TypeError, OverflowError):
                            seconds = 2**n
                        require(seconds<=30,'rate-limit')
                        self.sleep(max(seconds,2**n))
                except (TimeoutError, socket.timeout, URLError, OSError):
                    if n==2:
                        raise Hold('network') from None
                    self.sleep(2**n)
        raise Hold('redirect')

    def json(self, url):
        try:
            raw,_=self.get(url,'application/json',8_000_000)
            return json.loads(raw)
        except (ValueError, UnicodeError):
            raise Hold('json') from None

    def crossref(self, key):
        key = doi(key)
        m = self.json(CROSS+'/'+quote(key,safe='/')).get('message') or {}
        require(doi(m.get('DOI'))==key,'doi')
        return m

    def discover(self):
        cursor, seen, found = '*',set(),set()
        for _ in range(50):
            data=self.json(CROSS+'?'+urlencode({'filter':'orcid:'+ORCID+',type:journal-article','rows':100,'cursor':cursor,'select':'DOI'}))
            m=data.get('message',{})
            items=m.get('items')
            require(isinstance(items,list) and type(m.get('total-results')) is int,'partial')
            for item in items:
                found.add(doi(item.get('DOI')))
            if len(items)<100:
                require(len(found)==m['total-results'],'partial')
                return found
            cursor=m.get('next-cursor')
            require(cursor and cursor not in seen,'partial')
            seen.add(cursor)
        raise Hold('partial')

    def resolve(self,key):
        key = doi(key)
        domains = DOMAINS.get(key.split('/')[0])
        require(domains,'publisher')
        data,url = self.get('https://doi.org/'+key,hosts={'doi.org'}|domains)
        safe_url(url,domains)
        return data,url
