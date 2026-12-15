import logging
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pymupdf as fitz
import pytest
import requests

from scraper.db import Database
from scraper.http import Client, PortalUnavailable, SecurityChallenge
from scraper.pipeline import Pipeline
from scraper.privacy import SafeFormatter
from scraper.ocr import extract_pages


@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('REQUEST_DELAY','0')
    monkeypatch.setenv('REQUEST_JITTER','0')
    c=Client(tmp_path)
    yield c
    c.close()


def response(url, code=200, body=b'public', **headers):
    r=requests.Response()
    r.url=url
    r.status_code=code
    r._content=body
    r._content_consumed=True
    r.headers.update(headers)
    return r


def install(client,monkeypatch,handler,host='a.test'):
    monkeypatch.setattr(client.session_for('https://'+host),'get',handler)
    monkeypatch.setattr(client,'can_fetch',lambda url:True)


@pytest.mark.parametrize('code,body,state',[
    (401,b'','AUTHENTICATION_REQUIRED'),(403,b'','ACCESS_RESTRICTED'),
    (200,b'<div class="g-recaptcha"></div>','CAPTCHA_REQUIRED'),
    (503,b'<title>Just a moment...</title>','ACCESS_RESTRICTED'),
    (200,b'<title>Just a moment...</title>','ACCESS_RESTRICTED'),
    (200,b'{"error":"session_expired"}','AUTHENTICATION_REQUIRED')])
def test_persistent_hold(client,tmp_path,monkeypatch,code,body,state):
    install(client,monkeypatch,lambda url,**kw:response(url,code,body))
    with pytest.raises(SecurityChallenge):
        client.download('https://a.test/file.pdf')
    other=Client(tmp_path)
    assert other.control.status('a.test')['state']==state
    with pytest.raises(PortalUnavailable):
        other.check_pause('https://a.test/new')
    other.check_pause('https://b.test/')
    assert other.control.resume('a.test')
    other.check_pause('https://a.test/')


def test_sessions_cache_and_cleanup(client,monkeypatch):
    calls=[]
    def get(url,**kw):
        assert kw['verify'] is True and not kw['allow_redirects']
        calls.append(url)
        return response(url)
    install(client,monkeypatch,get)
    for _ in range(2):
        client.get('https://a.test/page')
    assert len(calls)==1
    a=client.session_for('https://a.test')
    a.cookies.set('session','test-only')
    assert not client.session_for('https://b.test').cookies
    client.get('https://a.test/page')
    assert len(calls)==2
    client.close()
    assert not a.cookies and not client.pages and not client.sessions


def test_requests_per_host(client,monkeypatch):
    clock=[1000.]
    monkeypatch.setattr('time.time',lambda:clock[0])
    monkeypatch.setattr('time.sleep',lambda d:clock.__setitem__(0,clock[0]+d))
    client.policies['a.test']={'requests':2,'window':60,'interval':5,'timeout':11}
    def mock(url,**kw):
        assert kw['timeout']==11
        return response(url)
    install(client,monkeypatch,mock)
    client.get('https://a.test/1')
    client.get('https://a.test/2')
    assert clock[0]==1005
    with pytest.raises(PortalUnavailable):
        client.get('https://a.test/3')
    assert client.pause_remaining('https://a.test')==55
    assert client.pause_remaining('https://b.test')==0


@pytest.mark.parametrize('code',[408,500,502,503,504])
def test_backoff_bounded(client,monkeypatch,code):
    now=[1000]
    monkeypatch.setattr('time.time',lambda:now[0])
    client.failure_threshold=1
    client.max_failures=3
    client.cooldown=5
    install(client,monkeypatch,lambda url,**k:response(url,code))
    for delay in (5,10,20):
        with pytest.raises(PortalUnavailable):
            client.get('https://a.test/file')
        assert client.pause_remaining('https://a.test')==delay
        now[0]+=delay
    assert client.control.status('a.test')['held']


@pytest.mark.parametrize('error,reason',[(requests.Timeout,'timeout'),(requests.exceptions.SSLError,'tls_error')])
def test_transport_errors(client,monkeypatch,error,reason):
    def fail(*a,**k):
        raise error('simulado')
    install(client,monkeypatch,fail)
    with pytest.raises(error):
        client.get('https://a.test/file')
    assert client.control.status('a.test')['reason']==reason


def test_concurrent_origins_and_single_host_exclusion(client,tmp_path,monkeypatch):
    barrier=Barrier(2)
    def get(url,**kw):
        barrier.wait(timeout=5)
        return response(url)
    for host in ('a.test','b.test'):
        install(client,monkeypatch,get,host)
    with ThreadPoolExecutor(2) as pool:
        assert all(r.ok for r in pool.map(client.get,['https://a.test/','https://b.test/']))
    second=Client(tmp_path)
    with client.control.lock('a.test'),pytest.raises(PortalUnavailable):
        second.get('https://a.test/x')


def test_privacy():
    msg='https://name:abc@portal.test/path?key=secret user@example.com Authorization: Bearer 12345'
    record=logging.LogRecord('test',30,'',0,msg,(),None)
    text=SafeFormatter().format(record)
    assert 'portal.test' in text
    assert all(s not in text for s in ('abc','secret','example.com','12345'))


def test_pages_and_reference(tmp_path):
    pdf=tmp_path/'doc.pdf'
    with fitz.open() as doc:
        for text in ('Introdução','Lei n. 5/2025','Lei n. 5/2025'):
            doc.new_page().insert_text((50,50),text)
        doc.save(pdf)
    text,rows=extract_pages(pdf)
    assert len(rows)==1 and rows[0]['page']==2
    db=Database(tmp_path/'local.db')
    pid=db.upsert_publication(db.source_id('x','x','generic'),{'external_id':'a'})
    db.set_text(pid,tmp_path/'text',text,rows)
    with db.connect() as conn:
        assert conn.execute('select page from instruments').fetchone()[0]==2


def test_ocr_document(tmp_path,monkeypatch):
    monkeypatch.setenv('PDF_TEXT_OCR','1')
    pdf=tmp_path/'scan.pdf'
    with fitz.open() as source,fitz.open() as doc:
        page=source.new_page()
        page.insert_text((40,100),'Boletim da Republica de 2025',fontsize=24)
        doc.new_page().insert_image(page.rect,pixmap=page.get_pixmap(dpi=150))
        doc.save(pdf)
    assert '2025' in extract_pages(pdf)[0]


def test_classification_error_preserves_original(tmp_path,monkeypatch):
    db=Database(tmp_path/'t.db')
    p=Pipeline(db,tmp_path)
    sid=db.source_id('x','x','generic')
    pid=db.upsert_publication(sid,dict(external_id='a'))
    with fitz.open() as doc:
        doc.new_page().insert_text((50,50),'2 de Maio de 2025')
        data=doc.tobytes()
    assert p._store({'id':pid},data)
    def fail(*a):
        raise RuntimeError('OCR')
    monkeypatch.setattr(p,'_organization_metadata',fail)
    assert p.verify(True)
    from pathlib import Path
    assert Path(db.recent(1)[0]['local_path']).read_bytes()==data


def test_default_scope(tmp_path,monkeypatch):
    from main import years_for_scan
    monkeypatch.setenv('MIN_YEAR','1900')
    p=Pipeline(Database(tmp_path/'t.db'),tmp_path)
    assert p.min_year==2025
    assert years_for_scan(None)==[None]
    assert years_for_scan(2025)==[2025]
    with pytest.raises(ValueError):
        years_for_scan(2024)

def test_retry_limits_and_ocr(tmp_path):
    db=Database(tmp_path/'catalogue.db')
    sid=db.source_id('https://a.test','A','generic')
    pid=db.upsert_publication(sid,dict(pdf_url='https://a.test/a.pdf',year=2025))
    for _ in range(3):
        assert db.pending_downloads(10,True)
        db.mark_status(pid,'download_error')
    assert not db.pending_downloads(10,True)
    db.set_download(pid,tmp_path/'a.pdf','digest')
    db.set_text(pid,tmp_path/'a.txt','[PDF sem texto]',[])
    assert not db.pending_extract(10)
    assert db.pending_extract(10,True)[0]['id']==pid


def test_redirect_checks_destination(tmp_path,monkeypatch):
    from scraper.http import RobotsDenied
    monkeypatch.setenv('REQUEST_DELAY','0')
    monkeypatch.setenv('VERIFY_TLS','0')
    monkeypatch.setenv('RESPECT_ROBOTS','0')
    seen=[]
    def fetch(self,url,**kwargs):
        assert kwargs['verify']
        seen.append(url)
        if url.endswith('robots.txt'):
            return response(url,body=b'User-agent: *\nDisallow: /private')
        return response(url,302,Location='https://b.test/private')
    monkeypatch.setattr(requests.Session,'get',fetch)
    with pytest.raises(RobotsDenied):
        Client(tmp_path).get('https://a.test/index')
    assert seen==['https://a.test/robots.txt','https://a.test/index','https://b.test/robots.txt']


def test_monitor_two_cycles(tmp_path,monkeypatch):
    import main
    monkeypatch.setattr(main,'BASE',tmp_path)
    monkeypatch.setattr(main,'configure_logs',lambda base:None)
    monkeypatch.setenv('REQUEST_DELAY','0')
    monkeypatch.setenv('MIN_YEAR','2025')
    monkeypatch.setenv('PDF_HEADER_OCR','0')
    monkeypatch.setattr(main,'load_config',lambda:dict(sources=[
        dict(id='a',name='A',url='https://a.test/',enabled=True,kind='generic'),
        dict(id='b',name='B',url='https://b.test/',enabled=True,kind='generic')]))
    downloads=[]
    def fetch(self,url,**kw):
        if url.endswith('robots.txt'):
            return response(url,404)
        if url.startswith('https://a.test/'):
            return response(url,403)
        if url.endswith('.pdf'):
            downloads.append(url)
            year=url[-8:-4]
            with fitz.open() as doc:
                doc.new_page().insert_text((40,40),'II SERIE - Numero 12 - 2 de Maio de '+year)
                return response(url,body=doc.tobytes(),**{'Content-Type':'application/pdf'})
        return response(url,body=''.join(f'<a href="/{y}.pdf">Boletim II Serie {y}</a>'
                                         for y in (2024,2025,2026)).encode())
    monkeypatch.setattr(requests.Session,'get',fetch)
    monkeypatch.setattr(sys,'argv',['main.py','monitor','--once'])
    for _ in range(2):
        main.main()
    assert sorted(downloads)==['https://b.test/2025.pdf','https://b.test/2026.pdf']
    assert len(list((tmp_path/'raw').glob('*/05 maio/series-ii/*.pdf')))==2
    gaps=json.loads((tmp_path/'reports/lacunas-series.json').read_text())
    assert gaps['series'][0]['pdfs']==1
    assert (tmp_path/'reports/catalogo_2025_em_diante.csv').exists()
