import re, logging
from urllib.parse import urljoin
from bs4 import BeautifulSoup

log=logging.getLogger(__name__)
URL="https://www.bancomoc.mz/pt/o-banco/normativos/"
CATEGORIES=["Leis","Decretos","Decretos - Leis","Avisos","Circulares","Resoluções","Despachos"]

def _clean(s):
    return re.sub(r'\s+',' ',' '.join((s or '').split())).strip()

def parse(html,category):
    out=[]
    soup=BeautifulSoup(html,'html.parser')
    for a in soup.select('a[href]'):
        href=a.get('href') or ''
        pdf=urljoin(URL,href)
        text=_clean(a.get_text(' ',strip=True))
        if not text or '.pdf' not in pdf.lower():
            continue
        d=re.search(r'(\d{1,2})-(\d{2})-(20\d{2})',text)
        title=text
        if d: title=_clean(text[d.end():])
        # remove trailing file size like "9,83 MB"
        title=re.sub(r'\s*[\d,.]+\s*[KMGT]?B\s*$','',title, flags=re.I).strip(' -–')
        n=re.search(r'N\.?\s*[ºo°]?\s*([0-9A-Za-z]+(?:/[A-Z]+)*)/(20\d{2})',title,re.I)
        year=int(n.group(2)) if n else (int(d.group(3)) if d else None)
        pub_date=f"{d.group(3)}-{d.group(2)}-{int(d.group(1)):02d}" if d else None
        bulletin=None
        mbr=re.search(r'BR[_\s-]*(\d+)', title, re.I)
        if mbr: bulletin=mbr.group(1)
        out.append({'external_id':pdf,'title':title or pdf.rsplit('/',1)[-1],'series':category,
          'bulletin_number':bulletin,
          'publication_date':pub_date,
          'year':year,'detail_url':pdf,'pdf_url':pdf,'description':f"Banco de Moçambique / {category}"})
    # dedupe within page by external_id
    uniq={}
    for x in out: uniq[x['external_id']]=x
    return list(uniq.values())

class BMSource:
    name='Banco de Mocambique'; url=URL; kind='bancomoc'
    def __init__(self,client): self.client=client
    def discover(self,year,pages,series=None,known=frozenset()):
        items={}; target=int(year) if year else None
        for cat in CATEGORIES:
            seen=set(); empty=0
            for page in range(1,max(1,int(pages))+1):
                try:
                    resp=self.client.get(self.url,params={'category':cat,'page':page})
                    found=parse(resp.text,cat)
                except Exception as e:
                    log.error('BM %s p.%s: %s',cat,page,e); break
                new=[x for x in found if x['external_id'] not in seen]
                if not new: break
                empty=0
                seen.update(x['external_id'] for x in new)
                for x in new:
                    if target and x.get('year') != target: continue
                    if x['external_id'] in known: continue
                    items[x['external_id']]=x
            log.info('BM categoria %s: %s itens %s', cat, len([x for x in items.values() if x['description'].endswith('/ '+cat)]), target)
        return list(items.values())
