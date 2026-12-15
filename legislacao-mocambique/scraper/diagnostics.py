"""Diagnóstico da via efectivamente usada por cada adaptador."""
import json
import time
from urllib.parse import urlsplit,urljoin
import requests
from bs4 import BeautifulSoup
from .http import RobotsDenied, SecurityChallenge, PortalUnavailable
from .sources.generic import parse_page_for_pdfs
from .utils import atomic_write
from .privacy import redact


def probe_sources(sources, client, output):
    results=[]
    for source in sources:
        start=time.monotonic()
        entry={'id':source['id'],'url':source['url'],'kind':source['kind'],
               'enabled':source.get('enabled',False),'robots_enforced':client.respect_robots}
        try:
            if source['kind']=='wordpress':
                r=client.get(urljoin(source['url'],'/wp-json/wp/v2/pages'),
                             params={'slug':urlsplit(source['url']).path.strip('/'),'per_page':10})
                candidates=[]
                for page in r.json():
                    candidates.extend(parse_page_for_pdfs(page.get('content',{}).get('rendered',''),page.get('link') or source['url']))
                title,state=source['name'],'public_api'
            elif source['kind']=='at':
                from .sources.at import parse_documents
                r=client.get(urljoin(source['url'],'/api/documents'),params={'root':'LEGISLAÇÃO'})
                candidates=parse_documents(r.json(),source['url'])
                title,state=source['name'],'public_api'
            else:
                r=client.get(source['url'])
                soup=BeautifulSoup(r.content,'html.parser')
                title=soup.title.get_text(' ',strip=True) if soup.title else ''
                candidates=parse_page_for_pdfs(r.text,r.url)
                state='pdf_links' if candidates else 'no_pdf_links'
                blob=(title+' '+r.url).lower()
                if any(k in blob for k in ['security check','browser-check','captcha','just a moment']):
                    state='security_challenge'
                elif 'manuten' in blob:state='maintenance'
                elif soup.select_one('#root') and soup.select_one('script[type="module"]'):state='javascript_app'
            entry.update(http=r.status_code,final_url=r.url,title=title,state=state,
                         candidates=len(candidates),bytes=len(r.content))
        except SecurityChallenge as exc:entry.update(state='security_challenge',error=str(exc))
        except PortalUnavailable as exc:entry.update(state='temporarily_unavailable',error=str(exc))
        except RobotsDenied as exc:entry.update(state='robots_blocked_or_unavailable',error=str(exc))
        except requests.exceptions.SSLError as exc:entry.update(state='tls_error',error=str(exc))
        except requests.HTTPError as exc:entry.update(state='http_error',http=exc.response.status_code,error=str(exc))
        except Exception as exc:entry.update(state='network_error',error=str(exc))
        if 'error' in entry:
            entry['error']=redact(entry['error'])
        if 'final_url' in entry:
            entry['final_url']=entry['final_url'].split('?')[0].split('#')[0]
        if hasattr(client,'control'):
            entry['health']=client.control.status(urlsplit(source['url']).netloc.lower())
        entry['seconds']=round(time.monotonic()-start,2)
        results.append(entry)
        print(source['id'],entry['state'],flush=True)
        atomic_write(output,json.dumps(results,ensure_ascii=False,indent=2).encode())
    return results
