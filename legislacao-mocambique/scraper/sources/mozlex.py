"""mozlex.ts.gov.mz — espelho público do Boletim da República (API com prova de trabalho)."""
import logging
import re
from datetime import date

from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

BASE = 'https://mozlex.ts.gov.mz'
FIRST_YEAR = 2025


def parse_index(html, year):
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
            'detail_url': f'{BASE}/diploma/{did}',
            'pdf_url': f'{BASE}/diplomas/{did}/pdf',
            'description': ementa,
        })
    return items


class MozlexSource:
    name = 'mozlex — Legislação de Moçambique'
    url = BASE
    kind = 'mozlex'

    def __init__(self, client):
        self.client = client
        self._accessed = False

    def _ensure_access(self):
        if not self._accessed:
            self.client.ensure_browser_access(f'{self.url}/legislacao')
            self._accessed = True

    def discover(self, year=None, pages=30, series=None, known=frozenset()):
        self._ensure_access()
        years = [int(year)] if year else list(range(FIRST_YEAR, date.today().year + 1))
        items = {}
        max_pages = max(1, int(pages))
        for y in years:
            total_pages = None
            for page in range(1, max_pages + 1):
                url = f'{self.url}/legislacao/{y}' + ('' if page == 1 else f'?pagina={page}')
                try:
                    resp = self.client.get(url)
                except Exception as exc:
                    log.error('mozlex %s pagina %s: %s', y, page, exc)
                    if page == 1:
                        raise
                    break
                if total_pages is None:
                    m = re.search(r'página\s+\d+\s+de\s+(\d+)', resp.text)
                    if m:
                        total_pages = int(m.group(1))
                found = parse_index(resp.text, y)
                fresh = 0
                for it in found:
                    if it['external_id'] in known or it['external_id'] in items:
                        continue
                    items[it['external_id']] = it
                    fresh += 1
                log.info('mozlex %s pagina %s: %s diplomas, %s novos', y, page, len(found), fresh)
                if total_pages and page >= total_pages:
                    break
                if not found:
                    break
        return list(items.values())
