import re, logging
from urllib.parse import urljoin, urlsplit, urlunsplit
import requests
from ..http import SecurityChallenge, PortalUnavailable, RobotsDenied
from bs4 import BeautifulSoup

log=logging.getLogger(__name__)
BASE_URL="https://www.inm.gov.mz"; LIST_URL=BASE_URL+"/pt-br/bulletin"
TITLE=re.compile(r'BR\s*N[ºo.]*\s*(\d+)\s+de\s+(\d{1,2})\.(\d{1,2})\.(\d{2,4}).*?\b(I{1,3})\s+S[eé]rie',re.I)

def parse_listing(html,base_url=BASE_URL):
    out={}
    soup=BeautifulSoup(html,'html.parser')
    for a in soup.select('a[href]'):
        title=' '.join(a.get_text(' ',strip=True).split()); m=TITLE.search(title)
        if not m: continue
        num,d,mo,y,ser=m.groups(); y=int(y) if len(y)==4 else 2000+int(y)
        url=urljoin(base_url,a['href'])
        out[url]={'external_id':url,'title':title,'series':ser.upper(),'bulletin_number':num,
                  'publication_date':f"{y}-{int(mo):02d}-{int(d):02d}",'year':y,'detail_url':url,'pdf_url':url if '.pdf' in url.lower() else None,'description':''}
        block=a.find_parent(class_=re.compile(r'(views-row|node-product)')) or a.find_parent('article')
        if block and not out[url]['pdf_url']:
            out[url]['pdf_url'],_=parse_detail(str(block),url)
    return list(out.values())

def _pdf_candidate(url, text):
    u=(url or '').lower(); t=(text or '').strip().lower()
    return ('.pdf' in u) or (t in {'baixar','download','descarregar','ver pdf','pdf'})

def parse_detail(html,url):
    soup=BeautifulSoup(html,'html.parser'); pdf=None
    for a in soup.select('a[href]'):
        href=urljoin(url,a['href'])
        if _pdf_candidate(href, a.get_text(' ', strip=True)):
            pdf=href; break
    # fallback: any link containing .pdf
    if not pdf:
        for a in soup.select('a[href*=".pdf"],a[href*=".PDF"]'):
            pdf=urljoin(url,a['href']); break
    text=' '.join(soup.get_text(' ',strip=True).split())
    i=text.upper().find('SUMÁRIO')
    if i < 0: i=text.upper().find('SUMARIO')
    return pdf,(text[i:i+4000] if i>=0 else '')

class INMSource:
    name='Imprensa Nacional de Mocambique'; url=LIST_URL; kind='inm'
    def __init__(self,client): self.client=client
    def discover(self,year,pages,series=None,known=frozenset()):
        items={}; empty_pages=0; seen=set()
        for page in range(max(1,int(pages))):
            try:
                params={'page':page}
                if series: params['field_tipo_de_produto_tid_br']={'I':43,'II':44,'III':45}[series]
                variants=[self.url]
                parts=urlsplit(self.url)
                host=parts.netloc.removeprefix('www.') if parts.netloc.startswith('www.') else 'www.'+parts.netloc
                variants.append(urlunsplit(parts._replace(netloc=host)))
                failure=None
                for endpoint in variants:
                    try:
                        resp=self.client.get(endpoint,params=params)
                        self.url=endpoint
                        break
                    except (SecurityChallenge,PortalUnavailable,RobotsDenied,requests.exceptions.SSLError): raise
                    except (requests.RequestException,RuntimeError) as exc: failure=exc
                else: raise failure
                found=parse_listing(resp.text,resp.url)
            except Exception as e:
                log.error('INM pagina %s: %s',page,e)
                if page==0: raise
                break
            if not found:
                empty_pages += 1
                log.warning('INM pagina %s sem registos reconhecidos',page)
                if empty_pages >= 2: break
                continue
            empty_pages=0
            fresh={x['external_id'] for x in found}-seen
            if not fresh: break
            seen.update(fresh)
            page_added=0
            for it in found:
                if (it.get('year') and int(it['year'])<2025) or (year and it['year']!=int(year)) or (series and it['series']!=series): continue
                if it['detail_url'] in known:
                    continue
                try:
                    if it['pdf_url']:
                        items[it['detail_url']]=it
                        page_added+=1
                        continue
                    it['pdf_url'],it['description']=parse_detail(self.client.get(it['detail_url']).text,it['detail_url'])
                except (SecurityChallenge,PortalUnavailable,RobotsDenied,requests.exceptions.SSLError):
                    if items: return list(items.values())
                    raise
                except Exception as e:
                    log.warning('Detalhe INM %s: %s',it['detail_url'],e)
                items[it['detail_url']]=it
                page_added += 1
            log.info('INM pagina %s: %s titulos, %s novos para %s',page,len(found),page_added,year)
            # heuristic: if we're scanning a recent year and page content is all older than target, keep going a bit only
        return list(items.values())
