"""mozlex.ts.gov.mz — espelho público do Boletim da República."""
import logging
import re
from datetime import date

from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

BASE = 'https://mozlex.ts.gov.mz'
FIRST_YEAR = 2025


def parse_index(html, year, base=BASE):
    soup = BeautifulSoup(html, 'html.parser')
    items = []
    for a in soup.select('a[href^="/diploma/"]'):
        m = re.search(r'/diploma/(\d+)', a.get('href', ''))
        if not m:
            continue
        did = m.group(1)
        title = ' '.join(a.get_text(' ', strip=True).split())
        span = a.find_next_sibling('span', class_='mut')
        ementa = ' '.join(span.get_text(' ', strip=True).split()) if span else ''
        items.append({
            'external_id': f'mozlex:{did}',
            'title': title or f'Diploma {did}',
            'series': None,
            'bulletin_number': None,
            'publication_date': None,
            'year': year,
            'detail_url': f'{base}/diploma/{did}',
            'pdf_url': f'{base}/diplomas/{did}/pdf',
            'description': ementa,
        })
    return items


class MozlexSource:
    name = 'mozlex — Legislação de Moçambique'
    url = BASE
    kind = 'mozlex'

    def __init__(self, client):
        self.client = client

    @property
    def base(self):
        return (self.url or BASE).rstrip('/')

    def discover(self, year=None, pages=30, series=None, known=frozenset()):
        return list(self.discover_resumable(year,pages,series,known,None,lambda *args: None))

    def discover_resumable(self,year,pages,series,known,position,save):
        years = [int(year)] if year else list(range(FIRST_YEAR,date.today().year+1))
        seen = set(known)
        for y in years:
            if position and y < position[0]:
                continue
            first = position[1] if position and y==position[0] else 1
            for page in range(first,first+max(1,int(pages))):
                # Só avançar depois de o consumidor ter persistido a página anterior.
                save(y,page)
                url = f'{self.base}/legislacao/{y}' + ('' if page==1 else f'?pagina={page}')
                resp = self.client.get(url)
                match = re.search(r'página\s+\d+\s+de\s+(\d+)',resp.text,re.I)
                found = parse_index(resp.text,y,self.base)
                fresh = 0
                for item in found:
                    if item['external_id'] in seen:
                        continue
                    yield item
                    seen.add(item['external_id'])
                    fresh += 1
                log.info('mozlex %s página %s: %s novos',y,page,fresh)
                if not found or (match and page>=int(match[1])):
                    break
        save()
