"""HTTP limitado por origem, com erros claros e verificação de robots.txt."""
from collections import OrderedDict
from .control import Control, PortalUnavailable
import logging
from pathlib import Path
from email.utils import parsedate_to_datetime
import os
import random
import time
from urllib.parse import urljoin, urlsplit, unquote, urlunsplit
import unicodedata
from urllib.robotparser import RobotFileParser

import requests

log = logging.getLogger(__name__)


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


class SecurityChallenge(requests.HTTPError):
    """Resposta HTTP 200 contém uma verificação de acesso, não documentos."""


def challenge_state(r):
    if r.status_code == 401:
        return 'AUTHENTICATION_REQUIRED'
    body = r.content[:65536].lower()
    if body.startswith(b'%pdf-'):
        return None
    if any(marker in body for marker in (b'g-recaptcha', b'h-captcha', b'cf-turnstile',
                                         b'<title>captcha', b'captcha required')):
        return 'CAPTCHA_REQUIRED'
    if r.status_code == 403 or '/browser-check/' in (r.url or '') or any(
        marker in body for marker in (b'cf-chl-', b'/cdn-cgi/challenge-platform/',
        b'<title>just a moment', b'<title>security check', b'<title>access denied',
        b'<title>attention required', b'<title>acesso negado')):
        return 'ACCESS_RESTRICTED'
    if b'type="password"' in body or b"type='password'" in body:
        return 'AUTHENTICATION_REQUIRED'
    if 'json' in r.headers.get('Content-Type','').lower() or body.lstrip().startswith(b'{'):
        try:
            obj = r.json()
            if isinstance(obj,dict):
                if obj.get('acesso') in ('browser','limitado'):
                    return 'ACCESS_RESTRICTED'
                if obj.get('error') in ('session_expired','unauthorized'):
                    return 'AUTHENTICATION_REQUIRED'
        except ValueError:
            pass
    return None


class RobotsDenied(RuntimeError):
    pass


class Client:
    respect_robots = True
    verify = True

    def __init__(self, base=None, policies=None):
        self.ua = os.getenv('USER_AGENT','LegMozBot/3.0')
        if 'COLOQUE-O-SEU-EMAIL' in self.ua:
            self.ua = 'LegMozBot/3.0'
        self.delay = max(0,float(os.getenv('REQUEST_DELAY','3')))
        self.jitter = max(0.0,min(2.0,float(os.getenv('REQUEST_JITTER','0.35'))))
        self.timeout = max(1,float(os.getenv('REQUEST_TIMEOUT','30')))
        self.max_bytes = int(os.getenv('MAX_DOWNLOAD_BYTES',str(150*1024*1024)))
        self.cooldown = max(1,float(os.getenv('HOST_COOLDOWN','120')))
        self.failure_threshold = max(1,int(os.getenv('HOST_FAILURE_THRESHOLD','3')))
        self.max_failures = max(1,int(os.getenv('MAX_CONSECUTIVE_FAILURES','6')))
        self.control = Control(Path(base or os.getenv('BASE_DIR','./data')))
        self.policies = policies or {}
        self.sessions = {}
        self.robots = {}
        self.pages = OrderedDict()

    def session_for(self, url):
        parts = urlsplit(url)
        key = (parts.scheme,parts.netloc.lower())
        if key not in self.sessions:
            s = requests.Session()
            s.trust_env = False
            s.headers.update({'User-Agent':self.ua,'Accept-Language':'pt-PT,pt;q=0.9'})
            proxy = os.getenv('TRANSPORT_PROXY')
            if proxy:
                s.proxies.update(http=proxy,https=proxy)
            self.sessions[key] = s
        return self.sessions[key]

    def close(self):
        for s in self.sessions.values():
            s.cookies.clear()
            s.close()
        self.sessions.clear()
        self.pages.clear()
        self.robots.clear()

    def pause_remaining(self, url):
        return self.control.status(urlsplit(url).netloc.lower())['remaining']

    def check_pause(self, url):
        host = urlsplit(url).netloc.lower()
        state = self.control.status(host)
        if state['held']:
            raise PortalUnavailable(f'{host} suspenso até revisão ({state["state"]})')
        if state['remaining']:
            raise PortalUnavailable(f'{host} em pausa por mais {int(state["remaining"])+1}s')

    def _pause(self, host, response):
        value = response.headers.get('Retry-After','').strip()
        try:
            seconds = int(value) if value.isdecimal() else parsedate_to_datetime(value).timestamp()-time.time()
        except (TypeError,ValueError,OverflowError,OSError):
            seconds = 0
        code = response.status_code
        fails = self.control.status(host)['failures']
        delay = max(self.delay,seconds,min(86400, (900 if code==429 else self.cooldown)*2**min(10,fails)) if seconds<=0 else 1)
        if seconds<=0:
            delay = self._jittered(delay)
        self.control.event(host,'RATE_LIMITED' if code==429 else 'TEMPORARILY_UNAVAILABLE',
                           f'http_{code}',code,delay=delay,failure=True,hold=fails+1>=self.max_failures)

    def _failed(self, host, reason, code=None):
        count = self.control.status(host)['failures']+1
        stop = count>=self.failure_threshold
        delay = min(86400,self.cooldown*2**min(10,count-self.failure_threshold)) if stop else 0
        if delay:
            delay = self._jittered(delay)
        self.control.event(host,'TEMPORARILY_UNAVAILABLE' if stop else 'DEGRADED',
                           reason,code,delay=delay,failure=True,hold=count>=self.max_failures)

    def _jittered(self, seconds):
        return seconds * (1 + random.uniform(0, self.jitter))

    def _request(self, url, limit, rules=False):
        parts = urlsplit(url)
        host = parts.netloc.lower()
        policy = self.policies.get(host,{})
        self.check_pause(url)
        interval = max(0,float(policy.get('interval',self.delay)))
        rp = self.robots.get((parts.scheme,host))
        if rp:
            interval = max(interval,rp[1].crawl_delay(self.ua) or rp[1].crawl_delay('*') or 0)
            rate = rp[1].request_rate(self.ua) or rp[1].request_rate('*')
            if rate and rate.requests:
                interval = max(interval,rate.seconds/rate.requests)
        self.control.reserve(host,interval,max(1,int(policy.get('requests',60))),
                             max(1,int(policy.get('window',60))))
        session = self.session_for(url)
        try:
            r = session.get(url,timeout=max(1,float(policy.get('timeout',self.timeout))),
                            verify=True,allow_redirects=False,stream=True)
            try:
                code = r.status_code
                if r.headers.get('cf-mitigated','').lower()=='challenge':
                    self._restrict(host,session,r,'ACCESS_RESTRICTED')
                if code in (429,503):
                    # Verificar uma amostra limitada antes de permitir uma retoma automática.
                    sample = next(r.iter_content(65536),b'')
                    r._content = sample
                    state = challenge_state(r)
                    if state:
                        self._restrict(host,session,r,state)
                    self._pause(host,r)
                    raise PortalUnavailable(f'HTTP {code} em {host}')
                if code in (401,403):
                    state = 'AUTHENTICATION_REQUIRED' if code==401 else 'ACCESS_RESTRICTED'
                    self._restrict(host,session,r,state)
                if code in (408,500,502,504):
                    if 'Retry-After' in r.headers:
                        self._pause(host,r)
                    else:
                        self._failed(host,f'http_{code}',code)
                    raise PortalUnavailable(f'HTTP {code} em {host}')
                if code>=400 and not (rules and code in (404,410)):
                    self.control.event(host,'DEGRADED',f'http_{code}',code)
                    r.raise_for_status()
                if int(r.headers.get('Content-Length') or 0)>limit:
                    raise ValueError('Conteúdo excede limite')
                buf = bytearray()
                for chunk in r.iter_content(128*1024):
                    if len(buf)+len(chunk)>limit:
                        raise ValueError('Conteúdo excede limite')
                    buf.extend(chunk)
                r._content = bytes(buf)
                r._content_consumed = True
                state = challenge_state(r)
                if state:
                    self._restrict(host,session,r,state)
                if not rules:
                    self.control.event(host,'HEALTHY' if code==200 else 'DEGRADED',f'http_{code}',code)
                return r
            finally:
                r.close()
        except requests.exceptions.SSLError:
            session.cookies.clear()
            self.control.event(host,'ACCESS_RESTRICTED','tls_error',hold=True)
            raise
        except requests.Timeout:
            self._failed(host,'timeout')
            raise
        except requests.ConnectionError:
            self._failed(host,'connection_error')
            raise

    def _restrict(self,host,session,response,state):
        self.control.event(host,state,'security_check',response.status_code,hold=True)
        session.cookies.clear()
        self.pages.clear()
        raise SecurityChallenge(f'{state} em {host}',response=response)

    def can_fetch(self, url):
        parts = urlsplit(url)
        host = parts.netloc.lower()
        key = (parts.scheme,host)
        self.check_pause(url)
        cached = self.robots.get(key)
        if not cached or time.monotonic()-cached[0]>=3600:
            rp = RobotFileParser(f'{parts.scheme}://{host}/robots.txt')
            r = self._request(rp.url, 1024*1024, rules=True)
            if r.status_code in (404,410):
                rp.parse([])
            elif not r.content.strip() and r.status_code==200:
                rp.parse([])
            elif r.status_code!=200 or 'html' in r.headers.get('Content-Type','').lower() or r.content.lstrip().startswith(b'<'):
                self.control.event(host,'DEGRADED','robots_unavailable',r.status_code,delay=self.cooldown)
                raise RobotsDenied(f'Regras indisponíveis em {host}')
            else:
                rp.parse(r.text.splitlines())
            self.robots[key] = (time.monotonic(),rp)
        return self.robots[key][1].can_fetch(self.ua,url)

    def get(self,url,*,params=None,stream=False,allow_redirects=True,max_bytes=None):
        if params:
            url = requests.Request('GET',url,params=params).prepare().url
        for _ in range(11):
            parts = urlsplit(url)
            if parts.scheme not in ('https','http') or not parts.hostname or parts.username is not None:
                raise ValueError('URL inválido ou com credenciais')
            host = parts.netloc.lower()
            if parts.scheme=='http' and parts.hostname not in ('127.0.0.1','localhost','::1'):
                raise RobotsDenied('É necessário HTTPS')
            with self.control.lock(host):
                self.check_pause(url)
                if not self.can_fetch(url):
                    self.control.event(host,'ACCESS_RESTRICTED','robots_denied')
                    raise RobotsDenied(f'robots.txt não permite este caminho em {host}')
                session = self.session_for(url)
                ttl = self.policies.get(host,{}).get('cache_seconds',120)
                cached = self.pages.get(url)
                if not stream and not session.cookies and cached and cached[0]>time.monotonic():
                    return cached[1]
                limit = self.max_bytes if stream else 8*1024*1024
                r = self._request(url,min(max_bytes or limit,limit))
                if allow_redirects and r.is_redirect:
                    url = urljoin(r.url,r.headers['Location'])
                    continue
                directives = r.headers.get('Cache-Control','').lower()
                if (not stream and ttl>0 and r.status_code==200 and not session.cookies
                        and 'Set-Cookie' not in r.headers and len(r.content)<=1024*1024
                        and not any(x in directives for x in ('private','no-store','no-cache','max-age'))):
                    self.pages[url] = (time.monotonic()+ttl,r)
                    if len(self.pages)>32:
                        self.pages.popitem(last=False)
                return r
        raise requests.TooManyRedirects('Demasiados redireccionamentos')

    def download(self, url, max_bytes=None):
        limit = self.max_bytes if max_bytes is None else max_bytes
        try:
            response = self.get(url, stream=True, max_bytes=limit)
        except requests.HTTPError as exc:
            if exc.response.status_code != 404:
                raise
            response = None
            for alternative in repaired_urls(exc.response.url):
                log.info('Tentar corrigir codificação do URL: %s', alternative)
                try:
                    response = self.get(alternative, stream=True, max_bytes=limit)
                    break
                except requests.HTTPError as retry_exc:
                    if retry_exc.response.status_code != 404:
                        raise
            if response is None:
                raise exc
        return response.content, response.headers
