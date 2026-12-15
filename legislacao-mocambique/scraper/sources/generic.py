"""Descoberta limitada de PDFs, WordPress SDM/WPDM e páginas relacionadas."""
import logging
import re
from collections import deque
from urllib.parse import urljoin, urlsplit, urldefrag, unquote, parse_qsl, urlencode, urlunsplit
from bs4 import BeautifulSoup
from ..utils import safe_year, norm
from ..http import SecurityChallenge, PortalUnavailable, RobotsDenied

log = logging.getLogger(__name__)
KEYWORDS = ['lei', 'decreto', 'diploma', 'aviso', 'circular', 'resol', 'despacho',
            'regulamento', 'portaria', 'delib', 'acord', 'estatuto', 'norma',
            'boletim', 'legisla', 'document', 'publica', 'constituicao']
GENERIC_LABELS = re.compile(r'^(baixar|download|download now|transferir|descarregar|pdf|ver)(\b|$)', re.I)


def _clean(text):
    return re.sub(r'\s+', ' ', text or '').strip()


def _document_slug(url):
    path = unquote(urlsplit(url).path).rstrip('/')
    if path.endswith('/file'):
        path = path.removesuffix('/file')
        return re.sub(r'^\d+-', '', path.rsplit('/', 1)[-1])
    return path.rsplit('/', 1)[-1]


def _guess_year(*texts):
    for text in texts:
        # URLs de uploads datam a publicação no site, não o diploma.
        if '://' in text:
            text = _document_slug(text)
        years = re.findall(r'(?<!\d)((?:19|20)\d{2})(?!\d)', text)
        if years:
            return safe_year(years[0])
    return None


def _guess_series(text):
    m = re.search(r'(?<![A-Z0-9])(I{1,3})[\s_-]*S[ÉE]RIE(?![A-Z0-9])', text, re.I)
    return m[1].upper() if m else None


def _is_pdf_url(url):
    return urlsplit(url).path.lower().endswith('.pdf')


def _download_url(url):
    if urlsplit(url).path.lower().endswith('/query/baixar_documento.php') and any(
        k == 'nome' and re.search(r'(?i)decreto|lei|diploma|resoluç|boletim', v)
        for k, v in parse_qsl(urlsplit(url).query)
    ):
        return True
    if re.search(r'/publicacoes/.+/\d+[^/]*/file/?$',urlsplit(url).path):
        return True
    return bool(re.search(r'[?&](?:sdm_process_download|wpdmdl|download_id)=', url, re.I))


def _same_domain(base, url):
    b = (urlsplit(base).hostname or '').lower().removeprefix('www.')
    u = (urlsplit(url).hostname or '').lower().removeprefix('www.')
    return bool(b and u and (u == b or u.endswith('.' + b)))


def _title(a, url):
    text = _clean(a.get_text(' ', strip=True)) or _clean(a.get('title') or a.get('aria-label') or '')
    if not text or text.lower()=='file' or GENERIC_LABELS.match(text):
        explicit = _clean(a.get('title') or a.get('aria-label') or '')
        if explicit and not GENERIC_LABELS.match(explicit):
            return explicit[:300]
        # Procurar o título no bloco específico de cada documento.
        for parent in list(a.parents)[:5]:
            heading = parent.select_one('[class*="download_title"], .package-title, .w3eden .title, h2, h3, h4, h5')
            if heading and len(parent.get_text()) < 3500:
                candidate = _clean(heading.get_text(' ', strip=True))
                if candidate and not GENERIC_LABELS.match(candidate):
                    return candidate[:300]
        text = _document_slug(url).removesuffix('.pdf').replace('_', ' ')
    return (text or 'Documento')[:300]


def parse_page_for_pdfs(html, page_url, base_url=None, source_name=None):
    soup = BeautifulSoup(html or '', 'html.parser')
    items = {}
    for a in soup.select('a[href], a[data-downloadurl], iframe[src], embed[src], object[data]'):
        href = a.get('data-downloadurl') or a.get('href') or a.get('src') or a.get('data') or ''
        if not href or href.startswith('#'):
            continue
        url = urldefrag(urljoin(page_url, href))[0]
        if urlsplit(url).scheme not in {'http', 'https'}:
            continue
        if not (_is_pdf_url(url) or _download_url(url)):
            continue
        title = _title(a, url)
        parts=urlsplit(url)
        identity=urlunsplit(parts._replace(query=urlencode([(k,v) for k,v in parse_qsl(parts.query) if k not in {'refresh','_wpdmkey'}])))
        items[url] = dict(external_id='pdf:' + identity, title=title, series=_guess_series(title + ' ' + unquote(url)),
                          year=_guess_year(title, url), bulletin_number=None, publication_date=None,
                          detail_url=page_url, pdf_url=url, description=source_name or 'Fonte oficial')
    return list(items.values())


class GenericSource:
    kind = 'generic'

    def __init__(self, client, name, url, config=None):
        self.client, self.name, self.url, self.config = client, name, url, config or {}

    def discover(self, year=None, pages=5, series=None, known=frozenset()):
        target = safe_year(year)
        seeds = [self.url] + [urljoin(self.url, p) for p in self.config.get('extra_pages', [])]
        queue = deque((u, 0) for u in dict.fromkeys(seeds))
        seen = set(seeds)
        items = {}
        for doc in self.config.get('documents', []):
            url = doc['pdf_url']
            if not _same_domain(self.url,url) or (target and doc.get('year')!=target) or (series and doc.get('series')!=series):
                continue
            items[url] = dict(doc,external_id='pdf:'+url,detail_url=self.url)
        scanned = 0
        while queue and scanned < max(1, int(pages)):
            url, depth = queue.popleft()
            scanned += 1  # Cada tentativa consome orçamento, mesmo em erro.
            try:
                r = self.client.get(url)
                if 'application/pdf' in r.headers.get('Content-Type', '').lower():
                    continue
                html, page_url = r.text, r.url
                for original, replacement in self.config.get('url_rewrites', {}).items():
                    html = html.replace(original, replacement)
                for item in parse_page_for_pdfs(html, page_url, self.url, self.name):
                    if self.config.get('legal_only'):
                        label = norm(item['title']+' '+unquote(item['pdf_url']))
                        if not _same_domain(self.url,item['pdf_url']) or not re.search(
                            r'\b(?:br|decreto|lei|resolucao|despacho|diploma|boletim|regulamento|estatuto)\b',label):
                            continue
                    # Ano desconhecido fica SEM_ANO até verificar o PDF.
                    if target and item['year'] and item['year'] != target:
                        continue
                    if series and item['series'] and item['series'] != series:
                        continue
                    items[item['pdf_url']] = item
                if depth >= int(self.config.get('max_depth', 2)):
                    continue
                soup = BeautifulSoup(html, 'html.parser')
                links = []
                for a in soup.select('a[href]'):
                    link = urldefrag(urljoin(page_url, a['href']))[0]
                    if not _same_domain(self.url, link) or urlsplit(link).scheme not in {'http', 'https'}:
                        continue
                    if _is_pdf_url(link) or _download_url(link) or link in seen:
                        continue
                    label = norm(a.get_text(' ', strip=True) + ' ' + unquote(link))
                    pagination = a.get('rel') == ['next'] or bool(re.search(r'[?&](?:page|paged)=\d+|/page/\d+', link))
                    if pagination or '/download/' in link or any(k in label for k in KEYWORDS):
                        links.append((not pagination, link))
                for _, link in sorted(links):
                    if link not in seen and len(seen) < 200:
                        seen.add(link)
                        queue.append((link, depth + 1))
            except (SecurityChallenge,PortalUnavailable,RobotsDenied):
                if not items:
                    raise
                break
            except Exception as exc:
                log.warning('%s: %s: %s', self.name, url, exc)
        log.info('%s: %s candidatos, %s páginas tentadas', self.name, len(items), scanned)
        return list(items.values())
