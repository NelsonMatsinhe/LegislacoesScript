"""API REST pública WordPress: alternativa ao HTML quando exige JavaScript."""
import logging,os
from html import unescape
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup
from .generic import parse_page_for_pdfs, _guess_year, _guess_series
from ..utils import norm, safe_year
from ..http import SecurityChallenge, PortalUnavailable, RobotsDenied

log=logging.getLogger(__name__)


def parse_media(rows, base):
    items=[]
    for row in rows:
        url=row.get('source_url')
        if not url or row.get('mime_type')!='application/pdf':
            continue
        title=BeautifulSoup(unescape(row.get('title',{}).get('rendered','')),'html.parser').get_text(' ',strip=True)
        if norm(title).startswith(('discurso','intervencao','foto','relatorio')):
            continue
        items.append(dict(external_id='wp-media:'+str(row['id']),title=title,pdf_url=url,
                          detail_url=row.get('link') or base,year=_guess_year(title,url),
                          series=_guess_series(title),description='PDF da API pública WordPress'))
    return items


class WordPressSource:
    kind='wordpress'

    def __init__(self,client,name,url,config=None):
        self.client,self.name,self.url,self.config=client,name,url,config or {}

    def discover(self,year=None,pages=5,series=None,known=frozenset()):
        root=urljoin(self.url,'/wp-json/wp/v2/')
        slug=urlsplit(self.url).path.strip('/').split('/')[-1]
        items={}
        # O conteúdo da página inclui PDFs antigos e novos; o filtro não usa a data da página.
        try:
            response=self.client.get(root+'pages',params={'slug':slug,'per_page':10})
            for page in response.json():
                for item in parse_page_for_pdfs(page.get('content',{}).get('rendered',''),page.get('link') or self.url,source_name=self.name):
                    items[item['pdf_url']]=item
        except (SecurityChallenge, PortalUnavailable, RobotsDenied):
            raise
        except Exception as exc:
            log.warning('%s: página indisponível; tentar anexos públicos: %s',self.name,exc)
        start=max(2025,safe_year(year or os.getenv('MIN_YEAR'),2025))
        for page in range(1,max(1,pages)+1):
            response=self.client.get(root+'media',params={'after':f'{start}-01-01T00:00:00',
                                      'mime_type':'application/pdf','per_page':100,'page':page})
            data=response.json()
            for item in parse_media(data,self.url):items.setdefault(item['pdf_url'],item)
            if page>=int(response.headers.get('X-WP-TotalPages',page)) or len(data)<100:break
        return [x for x in items.values() if (not year or not x['year'] or x['year']==year)
                and (not series or not x['series'] or x['series']==series)]
