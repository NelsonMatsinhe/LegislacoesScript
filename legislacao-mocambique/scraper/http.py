"""HTTP limitado por origem, com erros claros e política robots configurável."""
import hashlib
import logging
import os
import random
import time
from urllib.parse import urljoin, urlsplit, unquote, urlunsplit
import unicodedata
from urllib.robotparser import RobotFileParser

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger(__name__)


class BoundedRetry(Retry):
    def get_retry_after(self, response):
        value = super().get_retry_after(response)
        return min(60, value) if value is not None else None


def repaired_urls(url):
    """Corrige apenas codificação do mesmo caminho, após HTTP 404."""
    parts = urlsplit(url)
    path = unquote(parts.path)
    fixed = path
    for _ in range(2):
        try:
            candidate = fixed.encode('latin1').decode('utf-8')
        except (UnicodeEncodeError, UnicodeDecodeError):
            break
        if candidate == fixed:
            break
        fixed = candidate
    variants = [fixed, unicodedata.normalize('NFC', fixed), unicodedata.normalize('NFD', fixed)]
    seen = {path}
    for candidate in variants:
        if candidate not in seen:
            seen.add(candidate)
            yield urlunsplit(parts._replace(path=candidate))


class PortalUnavailable(RuntimeError):
    """A origem falhou repetidamente; aguardar antes de novos pedidos."""


class SecurityChallenge(requests.HTTPError):
    """Resposta HTTP 200 contém uma verificação de acesso, não documentos."""


def challenge_response(response):
    if 'json' in response.headers.get('Content-Type','').lower():
        try: return response.json().get('acesso')=='browser'
        except (ValueError,AttributeError): return False
    if 'html' not in response.headers.get('Content-Type','').lower(): return False
    if '/browser-check/' in response.url: return True
    import re
    title=re.search(r'<title[^>]*>(.*?)</title>',response.text[:16000],re.I|re.S)
    return bool(title and any(x in title[1].lower() for x in ('just a moment','security check','access denied','captcha')))


class RobotsDenied(RuntimeError):
    pass


class Client:
    def __init__(self):
        self.ua = os.getenv('USER_AGENT', 'LegMozBot/3.0')
        self.delay = max(0, float(os.getenv('REQUEST_DELAY', '3')))
        self.timeout = max(1, float(os.getenv('REQUEST_TIMEOUT', '30')))
        self.max_bytes = int(os.getenv('MAX_DOWNLOAD_BYTES', str(150 * 1024 * 1024)))
        # A política pode ser alterada explicitamente para recolha pública autorizada.
        self.respect_robots = os.getenv('RESPECT_ROBOTS', '1').lower() not in {'0', 'false', 'no'}
        self.verify = os.getenv('VERIFY_TLS', '1').lower() not in {'0', 'false', 'no'}
        self.s = requests.Session()
        self.s.headers.update({'User-Agent': self.ua, 'Accept-Language': 'pt-PT,pt;q=0.9,en;q=0.7'})
        retry = BoundedRetry(total=int(os.getenv('HTTP_RETRIES', '2')), backoff_factor=1,
                      status_forcelist=[429, 500, 502, 503, 504],
                      allowed_methods=['GET', 'HEAD'], raise_on_status=False,
                      respect_retry_after_header=True, backoff_max=30)
        # Limita também Retry-After para não prender o processo durante horas.
        adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)
        self.s.mount('https://', adapter)
        self.s.mount('http://', adapter)
        self.robots = {}
        self._last = {}
        self._failures = {}
        self.failure_threshold = max(1,int(os.getenv('HOST_FAILURE_THRESHOLD','3')))
        self.cooldown = max(0,float(os.getenv('HOST_COOLDOWN','120')))

    def _failed(self, origin):
        count,_=self._failures.get(origin,(0,0))
        count+=1
        self._failures[origin]=(count,time.monotonic()+self.cooldown if count>=self.failure_threshold else 0)


    def _rules(self, url):
        p = urlsplit(url)
        root = f'{p.scheme}://{p.netloc}'
        cached = self.robots.get(root)
        if cached and time.monotonic() - cached[0] < 3600:
            return cached[1]
        rp = RobotFileParser(root + '/robots.txt')
        try:
            self._wait(url)
            with self.s.get(rp.url, timeout=self.timeout, verify=self.verify) as r:
                if r.status_code in (401, 403) or r.status_code >= 500 or r.status_code == 429:
                    rp.parse(['User-agent: *', 'Disallow: /'])
                elif r.status_code >= 400:
                    rp.parse([])
                elif 'text/html' in r.headers.get('Content-Type', '').lower():
                    # Não interpretar uma página CAPTCHA/erro como regras vazias.
                    rp.parse(['User-agent: *', 'Disallow: /'])
                else:
                    rp.parse(r.text.splitlines())
        except requests.RequestException as e:
            log.warning('robots.txt inacessível em %s: %s', root, e)
            rp.parse(['User-agent: *', 'Disallow: /'])
        self.robots[root] = (time.monotonic(), rp)
        return rp

    def _wait(self, url):
        p = urlsplit(url)
        origin = f'{p.scheme}://{p.netloc}'
        delay = self.delay
        cached = self.robots.get(origin)
        if self.respect_robots and cached:
            rp = cached[1]
            delay = max(delay, rp.crawl_delay(self.ua) or rp.crawl_delay('*') or 0)
            rate = rp.request_rate(self.ua) or rp.request_rate('*')
            if rate and rate.requests:
                delay = max(delay, rate.seconds / rate.requests)
        pause = delay + random.uniform(0, min(0.5, delay * .1))
        remaining = pause - (time.monotonic() - self._last.get(origin, 0))
        if remaining > 0:
            time.sleep(remaining)
        self._last[origin] = time.monotonic()

    def can_fetch(self, url):
        return not self.respect_robots or self._rules(url).can_fetch(self.ua, url)

    def _mozlex_pow(self, base='https://mozlex.ts.gov.mz'):
        """Prova de trabalho de /acesso do mozlex; define o cookie mozlex_acesso."""
        try:
            r = self.s.get(base + '/acesso', timeout=self.timeout)
            r.raise_for_status()
            d = r.json()
            desafio, bits = d['desafio'], int(d['bits'])
            for nonce in range(20_000_000):
                digest = hashlib.sha256((desafio + str(nonce)).encode()).digest()
                zeros = 0
                for byte in digest:
                    if byte == 0:
                        zeros += 8
                        continue
                    zeros += 8 - byte.bit_length()
                    break
                if zeros >= bits:
                    break
            else:
                return False
            resp = self.s.post(base + '/acesso', json={'desafio': desafio, 'nonce': str(nonce)}, timeout=self.timeout)
            return resp.status_code in (200, 201, 204)
        except Exception:
            log.warning('mozlex /acesso falhou', exc_info=True)
            return False

    def ensure_browser_access(self, url):
        """Resolve desafios de acesso conhecidos (mozlex) antes de pedir conteúdo."""
        host = urlsplit(url).netloc.lower()
        if host.endswith('mozlex.ts.gov.mz'):
            return self._mozlex_pow()
        return False

    def _access_challenge(self, response, url):
        if response.status_code not in (401, 403):
            return False
        try:
            if response.json().get('acesso') != 'browser':
                return False
        except Exception:
            return False
        return self.ensure_browser_access(url)

    def get(self, url, **kw):
        params = kw.pop('params', None)
        if params:
            url = requests.Request('GET', url, params=params).prepare().url
        kw.setdefault('timeout', self.timeout)
        kw.setdefault('verify', self.verify)
        follow = kw.pop('allow_redirects', True)
        retried_auth = set()
        for _ in range(11):
            if urlsplit(url).scheme not in {'http', 'https'}:
                raise ValueError(f'Protocolo não permitido: {url}')
            if not self.can_fetch(url):
                raise RobotsDenied(f'Bloqueado por robots.txt (ou regras inacessíveis): {url}')
            origin=urlsplit(url).netloc.lower()
            count,until=self._failures.get(origin,(0,0))
            if until>time.monotonic():
                raise PortalUnavailable(f'Origem temporariamente indisponível: {origin}; tentar após {int(until-time.monotonic())+1}s')
            self._wait(url)
            try:
                r = self.s.get(url, allow_redirects=False, **kw)
            except requests.RequestException:
                self._failed(origin)
                raise
            if r.status_code in (429,500,502,503,504): self._failed(origin)
            elif r.status_code<400: self._failures.pop(origin,None)

            if r.status_code in (401, 403) and origin not in retried_auth and self._access_challenge(r, url):
                retried_auth.add(origin)
                r.close()
                continue

            if follow and r.status_code in (301, 302, 303, 307, 308) and r.headers.get('Location'):
                url = urljoin(r.url, r.headers['Location'])
                r.close()
                continue
            if not kw.get('stream') and challenge_response(r):
                r.close()
                raise SecurityChallenge(f'Verificação de acesso no portal: {url}',response=r)
            try:
                r.raise_for_status()
            except Exception:
                r.close()
                raise
            return r
        raise requests.TooManyRedirects(f'Demasiados redireccionamentos: {url}')

    def download(self, url, max_bytes=None):
        limit = self.max_bytes if max_bytes is None else max_bytes
        try:
            response = self.get(url, stream=True)
        except requests.HTTPError as exc:
            if exc.response.status_code != 404:
                raise
            response = None
            for alternative in repaired_urls(exc.response.url):
                log.info('Tentar corrigir codificação do URL: %s', alternative)
                try:
                    response = self.get(alternative, stream=True)
                    break
                except requests.HTTPError as retry_exc:
                    if retry_exc.response.status_code != 404:
                        raise
            if response is None:
                raise exc
        with response as r:
            if int(r.headers.get('Content-Length') or 0) > limit:
                raise ValueError(f'Conteúdo excede limite de {limit} bytes: {url}')
            chunks, total = [], 0
            for chunk in r.iter_content(128 * 1024):
                total += len(chunk)
                if total > limit:
                    raise ValueError(f'Conteúdo excede limite de {limit} bytes: {url}')
                chunks.append(chunk)
            return b''.join(chunks), r.headers
