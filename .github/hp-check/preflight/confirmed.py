"""The 17 December release is a floor, never evidence of new publications."""
import hashlib
import json
from catalog import ART_ID, ART_URL, norm, record_url
from sources import DOIS, ORCID, DOMAINS, require, doi, safe_url
from plan import PERSON, authors

# Hash the actual published records including paths, dates, notes and citations.
SEALED={
    "process-essentialism": "3e64570b339a37af422ce792be659b8d07a5ef2c74cbd2b1a26164884b470931",
    "third-option": "d38b51e45fbf62561d18c148bffa40f959bd1d59cdefa5d19e7cfd750f2e3070",
    "simultaneous-submission-bans": "d16b8956ddabd55591b4460021a8cb949df2f7551b06dde13bfd6968e70c52ea",
    "validation-recognition-gap": "b777d33bc9ad326488b7e88bf1ecb7cce8ad36905a9732fb032c1900ec409530",
    "normative-translation-audit": "b04987db890d7b5ce6a41e4183ba4a0a78fa42b10f9ecf0eb68b8ac56cf6253f",
    "ai-convenor": "47db160f8b5f885df0142788e6698df9a7cd1bdd1f662c3ad45baffb7011291a",
    "arbitraging-the-absolute": "2e92cddf3cb8da36110c1e29a7d578d48133394d75eb41829c7f641b2e760a79"
}
JOURNALS={'AI & SOCIETY','AI and Ethics','Big Data & Society','Discover Artificial Intelligence',
          'International Journal of Law and Information Technology','Philosophical Psychology','Scientific Reports'}

def sealed(row):
    r=dict(row)
    name=r['id']
    key=r.pop('doi')
    if name==ART_ID and key:
        url=record_url(row)
        require(r['citation'].count(url)==1,'baseline')
        r['citation']=r['citation'].replace(url,ART_URL)
    require(name in SEALED and (key==DOIS[name] or (name==ART_ID and key=='')) and
            hashlib.sha256(json.dumps(r,sort_keys=True).encode()).hexdigest()==SEALED[name],'baseline')

def protect(rows,pairs):
    require(SEALED.keys()<=rows.keys() and {(j,2026) for j in JOURNALS}<=pairs,'baseline')
    for name in SEALED:
        sealed(rows[name])

def registration(net,key):
    data=net.json('https://doi.org/ra/'+doi(key))
    require(len(data)==1 and doi(data[0]['DOI'])==key,'agency')
    entry=data[0]
    if not entry.get('RA') and entry.get('status')=='DOI does not exist':
        return 'unregistered'
    require(entry.get('RA') in ('Crossref','DataCite'),'agency')
    return entry['RA']

def handle(net,key):
    payload=net.json('https://doi.org/api/handles/'+doi(key))
    require(payload['responseCode']==1 and doi(payload['handle'])==key,'handle')
    targets=[v['data']['value'] for v in payload['values'] if v['type']=='URL']
    require(len(targets)==1,'handle')
    target=targets[0]
    safe_url(target,DOMAINS[key.split('/')[0]])
    return target

def crosscheck(row,cr,works,target):
    """Registry + handle corroboration for a sealed record, never a new link."""
    sealed(row)
    key=DOIS[row['id']]
    require(key in works and cr and doi(cr['DOI'])==key and cr['type']=='journal-article'
            and not cr.get('subtype') and not cr.get('update-to') and not cr.get('updated-by')
            and not cr.get('relation',{}).get('is-retracted-by'),'registry')
    require(authors(cr) in ([(PERSON,ORCID)],[(PERSON,'')]) and
            len(cr['title'])==len(cr['container-title'])==1 and norm(cr['title'][0])==norm(row['title'])
            and norm(cr['container-title'][0])==norm(row['venue']),'conflict')
    require(target==cr['resource']['primary']['URL'],'handle')
    for src,field in [('volume','volume'),('issue','issue'),('page','pages'),('article-number','article')]:
        require(cr.get(src,'').replace('-','–')==row[field],'bibliography')
    online=cr.get('published-online',{}).get('date-parts')
    if row['id']=='simultaneous-submission-bans' and online is None:
        # The approved online-first date is earlier than the issue date.
        require(cr['published-print']['date-parts']==[[2026,10,1]],'date')
    else:
        require(online==[list(map(int,row['date'].split('-')))],'date')

def datacite(net,row,works):
    sealed(row)
    key=DOIS['ai-convenor']
    require(row['doi']==key and key in works and registration(net,key)=='DataCite','agency')
    data=net.json('https://api.datacite.org/dois/'+key)['data']
    a=data['attributes']
    require(doi(data['id'])==doi(a['doi'])==key and a['state']=='findable' and
            a['types']['resourceTypeGeneral']=='JournalArticle' and a.get('isActive') is not False and
            not any(r.get('relationType') in ('IsObsoletedBy','IsReplacedBy','IsRetractedBy')
                    for r in a.get('relatedIdentifiers',[])),'registry')
    require(len(a['creators'])==1,'author')
    p=a['creators'][0]
    require(p['name'] in ('Ochiai, Masaya',PERSON) and
            ('givenName' not in p and 'familyName' not in p or p['givenName']+' '+p['familyName']==PERSON) and
            all(x['nameIdentifier'] in (ORCID,'https://orcid.org/'+ORCID)
                for x in p.get('nameIdentifiers',[]) if x.get('nameIdentifierScheme')=='ORCID'),'author')
    c=a['container']
    require(len(a['titles'])==1 and norm(a['titles'][0]['title'])==norm(row['title']) and
            norm(c['title'])==norm(row['venue']) and c['volume']==row['volume'] and c['issue']==row['issue']
            and c['firstPage']+'–'+c['lastPage']==row['pages'] and
            [d['date'] for d in a['dates'] if d['dateType']=='Issued']==[row['date']]
            and handle(net,key)==a['url'],'registry')
