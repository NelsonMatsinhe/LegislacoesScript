import tempfile, threading, http.server, socketserver, os
from pathlib import Path
from scraper.db import Database
from scraper.utils import classify_instruments, norm
from scraper.pipeline import Pipeline
import pymupdf as fitz
import pytest

@pytest.fixture(autouse=True)
def clean_environment(monkeypatch,tmp_path):
    monkeypatch.setenv("BASE_DIR",str(tmp_path))
    monkeypatch.setenv('MIN_YEAR','1900')
    monkeypatch.setenv('PDF_HEADER_OCR','0')
    monkeypatch.setenv('REQUEST_DELAY','0')
    monkeypatch.setenv('REQUEST_JITTER','0')
    monkeypatch.setenv('RESPECT_ROBOTS','1')

def valid_pdf(text='Documento de teste\n1 de Janeiro de 2026'):
    with fitz.open() as doc:
        page=doc.new_page()
        page.insert_text((50,50),text)
        return doc.tobytes()


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        data=self.server.routes.get(self.path)
        if data is None:
            self.send_response(404); self.end_headers(); return
        body, ctype = data
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a): pass

def _serve(routes):
    class S(socketserver.TCPServer): allow_reuse_address=True
    httpd=S(('127.0.0.1',0), _Handler)
    httpd.routes=routes
    t2=threading.Thread(target=httpd.serve_forever, daemon=True)
    t2.start()
    return httpd

def test_db_and_sources():
    with tempfile.TemporaryDirectory() as td:
        db=Database(Path(td)/'test.sqlite3')
        sid=db.source_id('https://www.inm.gov.mz/pt-br/bulletin','INM','inm')
        pid=db.upsert_publication(sid, {'external_id':'n1','title':'BR 234','series':'I','bulletin_number':'234','publication_date':'2026-12-08','year':2026,'detail_url':'https://www.inm.gov.mz/x','pdf_url':None,'description':''})
        assert pid == 1 and db.stats()['publications'] == 1

def test_instrument_detection():
    found=classify_instruments('Lei n.º 7/2026; Decreto n.º 52/2026; Diploma Ministerial n.º 72/2026')
    assert len(found) == 3
    assert {x['kind'] for x in found} == {'Lei','Decreto','Diploma Ministerial'}

def test_normalization():
    assert norm('Legislação Pública') == 'legislacao publica'

def test_decreto_lei_e_aviso():
    k=[x['kind'] for x in classify_instruments('Decreto-Lei n.º 8/2026; Aviso n.º 5/GBM/2026')]
    assert sorted(k)==['Aviso','Decreto-Lei']

def test_rescan_nao_apaga_pdf(tmp_path):
    db=Database(tmp_path/'t.db'); sid=db.source_id('https://example.com','n','inm')
    db.upsert_publication(sid,{'external_id':'a','pdf_url':'https://x/a.pdf'})
    db.upsert_publication(sid,{'external_id':'a','pdf_url':None})
    assert db.pending_downloads(1)

def test_parsers():
    from scraper.sources import inm, bancomoc
    r=inm.parse_listing('<a href="/pt-br/content/x">BR Nº 221 de 19.11.26, Boletim da República - III Serie</a>')
    assert r[0]['series']=='III' and r[0]['publication_date']=='2026-11-19'
    b=bancomoc.parse('<a href="/media/a/lei.pdf">16-07-2026 LEI N.º 15/2026, DE 2 DE JULHO 9,83 MB</a>','Leis')
    assert b[0]['year']==2026 and b[0]['title'].endswith('JULHO')

def test_bancomoc_dedupes_and_handles_missing_date():
    from scraper.sources.bancomoc import parse
    html = '''<a href="/media/a.pdf">AVISO N. 1/GBM/2026 - X 1,2 MB</a>
              <a href="/media/a.pdf">AVISO N. 1/GBM/2026 - X 1,2 MB</a>'''
    b=parse(html,'Avisos')
    assert len(b)==1
    assert b[0]['year']==2026
    assert b[0]['publication_date'] is None

def test_download_dedup_same_url_and_same_binary(tmp_path):
    pdf=valid_pdf()
    httpd=_serve({
        '/a.pdf': (pdf, 'application/pdf'),
        '/b.pdf': (pdf, 'application/pdf'),
        '/robots.txt': (b'User-agent: *\nAllow: /\n', 'text/plain'),
    })
    base=f'http://127.0.0.1:{httpd.server_address[1]}'
    os.environ['RESPECT_ROBOTS']='0'
    os.environ['REQUEST_DELAY']='0'
    try:
        db=Database(tmp_path/'t.db'); sid=db.source_id(base,'local','generic')
        db.upsert_publication(sid,{'external_id':'1','title':'A','year':2026,'pdf_url':base+'/a.pdf'})
        db.upsert_publication(sid,{'external_id':'2','title':'A2','year':2026,'pdf_url':base+'/a.pdf'})
        db.upsert_publication(sid,{'external_id':'3','title':'B','year':2026,'pdf_url':base+'/b.pdf'})
        pipe=Pipeline(db,tmp_path)
        n=pipe.download_pending(10)
        assert n==3
        rows=db.recent(10)
        statuses={r['title']:r['status'] for r in rows}
        assert statuses['A'] in ('downloaded','duplicate_binary')
        assert statuses['A2']=='duplicate_binary'
        assert statuses['B']=='duplicate_binary'
        files=list((tmp_path/'raw').rglob('*.pdf'))
        assert len(files)==1
    finally:
        httpd.shutdown(); httpd.server_close()

def test_download_rejects_non_pdf(tmp_path):
    httpd=_serve({
        '/x.pdf': (b'<html>not pdf</html>', 'text/html'),
        '/robots.txt': (b'User-agent: *\nAllow: /\n', 'text/plain'),
    })
    base=f'http://127.0.0.1:{httpd.server_address[1]}'
    os.environ['RESPECT_ROBOTS']='0'; os.environ['REQUEST_DELAY']='0'
    try:
        db=Database(tmp_path/'t.db'); sid=db.source_id(base,'local','generic')
        db.upsert_publication(sid,{'external_id':'1','title':'X','year':2026,'pdf_url':base+'/x.pdf'})
        pipe=Pipeline(db,tmp_path)
        n=pipe.download_pending(10)
        assert n==0
        row=db.recent(1)[0]
        assert row['status']=='download_error'
        assert row['local_path'] is None
    finally:
        httpd.shutdown(); httpd.server_close()

def test_import_pdfs_dedupes_binary(tmp_path):
    src=tmp_path/'src'; src.mkdir()
    pdf=valid_pdf()
    (src/'a.pdf').write_bytes(pdf)
    (src/'b.pdf').write_bytes(pdf)
    db=Database(tmp_path/'t.db')
    pipe=Pipeline(db,tmp_path)
    n=pipe.import_pdfs(src,2026)
    assert n==2
    stats=db.stats()
    assert stats['publications']==2
    assert stats['downloaded']==2
    assert stats['duplicates']==1


def test_generic_year_is_not_upload_year():
    from scraper.sources.generic import parse_page_for_pdfs
    rows=parse_page_for_pdfs('<a href="/uploads/2026/Lei-7_2012.pdf">Transferir (PDF)</a>', 'https://x.test/')
    assert rows[0]['year']==2012
    assert rows[0]['title']=='Lei-7 2012'
    assert rows[0]['series'] is None


def test_wordpress_download_endpoints():
    from scraper.sources.generic import parse_page_for_pdfs
    html='''<div class="sdm_fancy2_wrapper"><div class="sdm_fancy2_download_title">Lei 13/2023</div>
    <div><a href="/?sdm_process_download=1&amp;download_id=12">Download Now!</a></div></div>
    <a href="#" data-downloadurl="/download/diploma/?wpdmdl=7&amp;refresh=abc">Download</a>'''
    rows=parse_page_for_pdfs(html,'https://inss.test/legislacao/')
    assert len(rows)==2 and rows[0]['title']=='Lei 13/2023'
    assert rows[0]['pdf_url'].endswith('download_id=12')
    assert 'refresh' not in rows[1]['external_id']
    assert 'refresh=abc' in rows[1]['pdf_url']


def test_header_corrects_year_series_and_number():
    from scraper.utils import pdf_metadata
    data=valid_pdf('I SERIE - Numero 110\nQuinta-feira, 8 de Junho de 2023\nDecreto n. 32/2023')
    m=pdf_metadata(data)
    assert {k:m[k] for k in ('series','year','publication_date','bulletin_number')}=={'series':'I','year':2023,'publication_date':'2023-06-08','bulletin_number':'110'}
    assert m['year_verified']==1


def test_organize_is_read_only_without_apply(tmp_path):
    from scraper.utils import sha256_bytes
    db=Database(tmp_path/'t.db'); pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    data=valid_pdf('I SERIE - Numero 110\n8 de Junho de 2023')
    path=tmp_path/'raw'/'old.pdf';path.parent.mkdir();path.write_bytes(data)
    pid=db.upsert_publication(sid,{'external_id':'a','title':'BR','series':'Leis','year':2026})
    db.set_download(pid,path,sha256_bytes(data))
    before=db.recent(1)
    assert pipe.organize(False)
    assert db.recent(1)==before and path.exists()
    pipe.organize(True)
    row=db.recent(1)[0]
    assert row['year']==2023 and row['series']=='I'
    assert '/2023/06 junho/series-i/' in row['local_path']
    assert not path.exists() and Path(row['local_path']).is_file()
    assert pipe.organize(True)==[]


def test_duplicate_after_first_download_not_stuck(tmp_path):
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    a=db.upsert_publication(sid,{'external_id':'a','pdf_url':'https://x.test/a.pdf'})
    data=valid_pdf();pipe._store({'id':a,'title':'A'},data)
    db.upsert_publication(sid,{'external_id':'b','pdf_url':'https://x.test/a.pdf'})
    assert pipe.download_pending(1)==1
    assert db.recent(1)[0]['status']=='duplicate_binary'
    assert not db.pending_downloads(10)


def test_failed_download_retry_is_explicit(tmp_path):
    db=Database(tmp_path/'t.db');sid=db.source_id('https://x.test','x','generic')
    pid=db.upsert_publication(sid,{'external_id':'a','pdf_url':'https://x.test/a.pdf'})
    db.mark_status(pid,'download_error')
    assert not db.pending_downloads(10)
    assert len(db.pending_downloads(10,True))==1


def test_at_api_tree():
    from scraper.sources.at import parse_documents
    rows=parse_documents([{'rawId':'LEIS','children':[{'documents':[
        {'id':'a','title':'Lei_8_2023','modifiedAt':'2026-01-01','downloadUrl':'/api/webdav?path=a.pdf'}]}]}])
    assert rows[0]['year']==2023 and rows[0]['external_id']=='at:a'


def test_size_guard_and_robots(tmp_path, monkeypatch):
    from scraper.http import Client, RobotsDenied
    httpd=_serve({'/robots.txt':(b'User-agent: *\nDisallow: /private\n','text/plain'),
                  '/big.pdf':(b'%PDF-'+b'x'*1000,'application/pdf')})
    base=f'http://127.0.0.1:{httpd.server_address[1]}'
    try:
        client=Client()
        with pytest.raises(RobotsDenied):client.get(base+'/private')
        with pytest.raises(ValueError,match='limite'):client.download(base+'/big.pdf',max_bytes=20)
    finally:
        httpd.shutdown();httpd.server_close()


def test_integrity_requeues_missing_pdf(tmp_path):
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    pid=db.upsert_publication(sid,{'external_id':'a','pdf_url':'https://x.test/a.pdf'})
    pipe._store({'id':pid,'title':'A'},valid_pdf())
    Path(db.recent(1)[0]['local_path']).unlink()
    assert len(pipe.verify())==1
    assert db.recent(1)[0]['local_path']
    pipe.verify(True)
    assert db.recent(1)[0]['local_path'] is None
    assert db.pending_downloads(10)


def test_redirect_filename_encoding_recovery(monkeypatch):
    from scraper.http import Client, repaired_urls
    from urllib.parse import quote
    pdf=valid_pdf()
    filename='Decreto-N°-2023.pdf'
    broken=filename.encode('utf8').decode('latin1')
    httpd=_serve({'/'+quote(filename):(pdf,'application/pdf')})
    base=f'http://127.0.0.1:{httpd.server_address[1]}'
    monkeypatch.setenv('RESPECT_ROBOTS','0')
    try:
        data,_=Client().download(base+'/'+quote(broken))
        assert data==pdf
        assert list(repaired_urls(base+'/normal.pdf'))==[]
    finally:
        httpd.shutdown();httpd.server_close()


def test_retry_after_persists_across_runs(monkeypatch):
    import requests
    from scraper.http import Client, PortalUnavailable
    monkeypatch.setenv('RESPECT_ROBOTS','0')
    monkeypatch.setattr('scraper.http.time.time',lambda: 1000)
    response = requests.Response()
    response.status_code = 429
    response.headers['Retry-After'] = '7200'
    response._content = b''
    response._content_consumed = True
    client = Client()
    monkeypatch.setattr(client.session_for('https://a.test'),'get',lambda *a, **kw:response)
    with pytest.raises(PortalUnavailable):
        client.get('https://a.test/1')
    another = Client()
    monkeypatch.setattr('scraper.http.time.time',lambda: 8199)
    with pytest.raises(PortalUnavailable):
        another.check_pause('https://a.test/2')
    another.check_pause('https://b.test/1')
    monkeypatch.setattr('scraper.http.time.time',lambda: 8201)
    another.check_pause('https://a.test/2')


def test_paused_portal_keeps_queue_and_releases_limit(tmp_path,monkeypatch):
    from scraper.http import PortalUnavailable
    db=Database(tmp_path/'test.db')
    pipe=Pipeline(db,tmp_path)
    for host,series in [('b','I'),('a','III'),('a','II')]:
        url='https://'+host+'.test/'
        sid=db.source_id(url,host,'generic')
        db.upsert_publication(sid,dict(pdf_url=url+series,series=series,year=2026))
    calls=[]
    def download(url):
        calls.append(url)
        if 'a.test' in url: raise PortalUnavailable()
        return valid_pdf(),{}
    monkeypatch.setattr(pipe.client,'download',download)
    assert pipe.download_pending(1)==1
    assert calls==['https://a.test/III','https://b.test/I']
    assert len(db.pending_downloads(5))==2


def _rotation_queue(tmp_path):
    db = Database(tmp_path/'queue.db')
    for host in ('a','b'):
        root = f'https://{host}.test/'
        sid = db.source_id(root, host, 'generic')
        for i in range(4):
            db.upsert_publication(sid,dict(pdf_url=root+str(i),year=2026))
    return Pipeline(db,tmp_path)


def test_rotation_continues_after_restart(tmp_path,monkeypatch):
    pipe = _rotation_queue(tmp_path)
    calls = []
    def download(url):
        calls.append(url[8]+url[-1])
        return valid_pdf(), {}
    monkeypatch.setattr(pipe.client,'download',download)
    assert pipe.download_pending(2,batch_size=2)==2
    resumed = Pipeline(Database(tmp_path/'queue.db'),tmp_path)
    monkeypatch.setattr(resumed.client,'download',download)
    assert resumed.download_pending(6,batch_size=2)==6
    assert calls == ['a0','a1','b0','b1','a2','a3','b2','b3']


def test_skip_paused_hosts_continue_with_others(tmp_path,monkeypatch):
    from types import SimpleNamespace
    pipe = _rotation_queue(tmp_path)
    pipe.client._pause('a.test',SimpleNamespace(status_code=429,headers={'Retry-After':'90'}))
    calls = []
    def download(url):
        calls.append(url)
        return valid_pdf(), {}
    def no_sleep(seconds):
        raise AssertionError('Não deve aguardar quando skip_paused está activo')
    monkeypatch.setattr(pipe.client,'download',download)
    monkeypatch.setattr('scraper.pipeline.time.sleep',no_sleep)
    assert pipe.download_pending(8,batch_size=2,skip_paused=True)==4
    assert calls == [f'https://b.test/{i}' for i in range(4)]
    assert len(pipe.db.pending_downloads(10))==4
    assert pipe.client.pause_remaining('https://a.test') > 0


def test_expired_pause_returns_host_without_manual_resume(tmp_path,monkeypatch):
    from scraper.control import Control
    control = Control(tmp_path)
    now = [1000]
    monkeypatch.setattr('scraper.control.time.time',lambda:now[0])
    control.event('a.test','RATE_LIMITED','http_429',429,delay=10,failure=True)
    assert control.status('a.test')['remaining'] == 10
    assert not control.expire('a.test')
    now[0] += 11
    assert control.expire('a.test')
    assert control.status('a.test')['remaining'] == 0
    assert control.status('a.test')['state'] == 'DEGRADED'
    control.event('b.test','RATE_LIMITED','http_429',429,delay=1,hold=True,failure=True)
    now[0] += 2
    assert not control.expire('b.test')


def test_download_priority_and_paused_high_priority(tmp_path,monkeypatch):
    from types import SimpleNamespace
    pipe = _rotation_queue(tmp_path)
    calls = []
    def download(url):
        calls.append(url[8]+url[-1])
        return valid_pdf(), {}
    monkeypatch.setattr(pipe.client,'download',download)
    priorities = {'a.test':9,'b.test':1}
    assert pipe.download_pending(4,batch_size=2,priorities=priorities)==4
    assert calls == ['b0','b1','a0','a1']

    paused = _rotation_queue(tmp_path/'paused')
    calls.clear()
    paused.client._pause('b.test',SimpleNamespace(status_code=429,headers={'Retry-After':'90'}))
    def download_paused(url):
        calls.append(url[8]+url[-1])
        return valid_pdf(), {}
    monkeypatch.setattr(paused.client,'download',download_paused)
    assert paused.download_pending(2,batch_size=2,skip_paused=True,priorities=priorities)==2
    assert calls == ['a0','a1']


def test_rotation_waits_and_retries_interrupted_item(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from scraper.http import PortalUnavailable
    pipe = _rotation_queue(tmp_path)
    calls = []
    now = [1000]
    monkeypatch.setattr('scraper.http.time.time',lambda:now[0])
    monkeypatch.setattr('scraper.pipeline.time.sleep',lambda seconds:now.__setitem__(0,now[0]+seconds))
    def download(url):
        calls.append((url[8]+url[-1],now[0]))
        if len(calls)==2:
            pipe.client._pause('a.test',SimpleNamespace(status_code=429,headers={'Retry-After':'90'}))
            raise PortalUnavailable()
        return valid_pdf(),{}
    monkeypatch.setattr(pipe.client,'download',download)
    assert pipe.download_pending(8,batch_size=3,wait_seconds=89)==5
    assert calls==[(k,1000) for k in ('a0','a1','b0','b1','b2','b3')]
    with pipe.db.connect() as db:
        assert db.execute("SELECT batch FROM download_turns WHERE host='a.test'").fetchone()[0]==1
    assert pipe.download_pending(8,batch_size=3,wait_seconds=90)==3
    assert calls[6:]==[(k,1090) for k in ('a1','a2','a3')]
    assert not pipe.db.pending_downloads(10)


def test_refused_portal_stops_for_cycle(tmp_path,monkeypatch):
    import requests
    pipe = _rotation_queue(tmp_path)
    monkeypatch.setattr(pipe.client,'can_fetch',lambda url: True)
    calls = []
    def get(url, **kw):
        calls.append(url)
        r = requests.Response()
        r.url = url
        r.status_code = 403 if 'a.test' in url else 200
        r._content = b'Forbidden' if r.status_code == 403 else valid_pdf()
        r._content_consumed = True
        return r
    for host in ('a','b'):
        monkeypatch.setattr(pipe.client.session_for(f'https://{host}.test'),'get',get)
    assert pipe.download_pending(8,batch_size=2,wait_seconds=20000)==4
    assert len(calls)==5 and calls[0]=='https://a.test/0'
    assert len(pipe.db.pending_downloads(10))==4


def test_page_date_precedes_article_reference():
    from scraper.metadata import header_metadata
    text = '4 DE ABRIL DE 2025            431\nArtigo 4\nAos 25 de Fevereiro de 2025'
    assert header_metadata(text)['publication_date']=='2025-04-04'
    assert not header_metadata(text.replace('            431','')).get('publication_date')


def test_ocr_roman_and_official_document_urls():
    from scraper.metadata import header_metadata
    from scraper.sources.generic import parse_page_for_pdfs
    assert header_metadata('Ill SÉRIE — Número 51')['series']=='III'
    assert not header_metadata('Ill SÉRIE de exemplos').get('series')
    rows=parse_page_for_pdfs('<a href="/query/Baixar_documento.php?nome=DECRETO+46%2F2026">Decreto 46/2026</a><a href="/BR_12_II_SERIE_2026.pdf">BR</a>','https://www.ufsa.gov.mz/')
    assert len(rows)==2 and rows[1]['series']=='II'


@pytest.mark.parametrize('series',['I','II','III'])
def test_all_bulletin_series(series):
    from scraper.utils import pdf_metadata
    for header in [f'{series} SERIE',f'SERIE {series}']:
        assert pdf_metadata(valid_pdf(header+' - Numero 21\n1 de Abril de 2024'))['series']==series


def test_twentieth_century_instruments():
    assert classify_instruments('Lei n.º 3/1993')[0]['year']=='1993'


def test_package_page_is_not_a_pdf():
    from scraper.sources.generic import parse_page_for_pdfs
    assert not parse_page_for_pdfs('<a href="/download/lei-3-2023/">Lei 3/2023</a>','https://x.test/')


def test_organize_shared_pdf_is_stable(tmp_path):
    from scraper.utils import sha256_bytes
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    data=valid_pdf();path=tmp_path/'raw'/'old.pdf';path.parent.mkdir();path.write_bytes(data)
    for title in ['A','B']:
        pid=db.upsert_publication(sid,{'external_id':title,'title':title,'year':2026})
        db.set_download(pid,path,sha256_bytes(data))
    pipe.organize(True)
    assert len({r['local_path'] for r in db.recent(10)})==1
    assert len(list((tmp_path/'raw').rglob('*.pdf')))==1
    assert pipe.organize(True)==[]


def test_download_title_attribute():
    from scraper.sources.generic import parse_page_for_pdfs
    rows=parse_page_for_pdfs('<a href="/?sdm_process_download=1&amp;download_id=1" title="Constituição da República">Descarregar</a>','https://minec.test/')
    assert rows[0]['title']=='Constituição da República'


def test_integrity_quarantines_false_pdf_and_text(tmp_path):
    from scraper.utils import sha256_bytes
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    pid=db.upsert_publication(sid,{'external_id':'a','pdf_url':'https://x.test/a.pdf'})
    data=b'<html>File not found</html>'
    raw=tmp_path/'raw'/'bad.pdf';raw.parent.mkdir();raw.write_bytes(data)
    text=tmp_path/'text'/'bad.txt';text.parent.mkdir();text.write_text('File not found')
    db.set_download(pid,raw,sha256_bytes(data))
    db.set_text(pid,text,'File not found',[])
    assert len(pipe.verify(True))==1
    assert not raw.exists() and not text.exists()
    assert next((tmp_path/'quarantine').glob('*.bin')).read_bytes()==data
    assert db.recent(1)[0]['local_path'] is None


def test_pdf_year_overrides_mislabelled_listing(tmp_path,monkeypatch):
    monkeypatch.setenv('MIN_YEAR','2026')
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    pid=db.upsert_publication(sid,{'external_id':'a','title':'Lei 2026','year':2026})
    assert not pipe._store({'id':pid,'title':'Lei 2026','year':2026},valid_pdf('I SERIE - Numero 252\n26 de Dezembro de 2018'))
    row=db.recent(1)[0]
    assert row['year']==2018 and row['status']=='out_of_scope' and row['local_path'] is None
    with db.connect() as c: assert c.execute('SELECT listed_year FROM publications WHERE id=?',(pid,)).fetchone()[0]==2026
    assert not list((tmp_path/'raw').rglob('*.pdf'))


def test_unknown_year_does_not_enter_2026(tmp_path):
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    pid=db.upsert_publication(sid,{'external_id':'a','year':2026})
    assert not pipe._store({'id':pid,'title':'Lei 2026','year':2026},valid_pdf('Documento sem data'))
    row=db.recent(1)[0]
    assert row['year'] is None and row['status']=='needs_year_review'
    assert '/review/raw/SEM_ANO/' in row['local_path']


def test_ocr_reads_scanned_old_bulletin():
    from scraper.utils import pdf_metadata
    model=Path(__file__).resolve().parents[1]/'data/models/tessdata/por.traineddata'
    if not model.is_file():pytest.skip('Execute main.py setup-ocr para testar OCR real')
    with fitz.open(stream=valid_pdf('I SERIE - Numero 252\nQuarta-feira, 26 de Dezembro de 2018'),filetype='pdf') as original:
        pix=original[0].get_pixmap(dpi=200)
        with fitz.open() as scanned:
            page=scanned.new_page(width=595,height=842)
            page.insert_image(page.rect,stream=pix.tobytes('png'))
            metadata=pdf_metadata(scanned.tobytes(),ocr=True)
    assert metadata['year']==2018 and metadata['year_verified']==1
    assert metadata['year_basis']=='ocr_header'


def test_cited_dates_do_not_date_document():
    from scraper.metadata import header_metadata
    assert not header_metadata('Lei n.º 2/2026, de 3 de Abril de 2026, revoga a Lei anterior.').get('year')
    actual=header_metadata('I SERIE - Numero 50\n14 de Maio de 2024\nLei n. 2/2026, de 3 de Abril de 2026')
    assert actual['year']==2024


def test_scope_applies_to_retry_queue(tmp_path):
    db=Database(tmp_path/'t.db');sid=db.source_id('https://x.test','x','generic')
    for year in (2024,2026,2027):
        pid=db.upsert_publication(sid,{'external_id':str(year),'year':year,'pdf_url':f'https://x.test/{year}.pdf'})
        db.mark_status(pid,'download_error')
    assert {x['year'] for x in db.pending_downloads(10,True,min_year=2026)}=={2026,2027}


def test_organize_removes_mislabelled_2026_without_deleting(tmp_path,monkeypatch):
    monkeypatch.setenv('MIN_YEAR','2026')
    from scraper.utils import sha256_bytes
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    data=valid_pdf('I SERIE - Numero 90\n1 de Maio de 2018')
    path=tmp_path/'raw'/'2026'/'wrong.pdf';path.parent.mkdir(parents=True);path.write_bytes(data)
    pid=db.upsert_publication(sid,{'external_id':'a','year':2026})
    db.set_download(pid,path,sha256_bytes(data))
    pipe.organize(True)
    row=db.recent(1)[0]
    assert row['year']==2018 and row['status']=='out_of_scope'
    assert '/excluded/raw/2018/' in row['local_path'] and Path(row['local_path']).read_bytes()==data
    assert pipe.organize(True)==[]


def test_wordpress_api_media_is_not_dated_by_upload():
    from scraper.sources.wordpress import parse_media
    items=parse_media([{'id':1,'mime_type':'application/pdf','date':'2026-01-01','title':{'rendered':'Lei 4/2018'},'source_url':'https://ts.test/uploads/2026/lei-4-2018.pdf'}],'https://ts.test/')
    assert items[0]['year']==2018


def test_inm_inline_pdf_and_host_are_preserved():
    from scraper.sources.inm import parse_listing
    html='<div class="views-row"><a href="/br234">BR Nº 234 de 08.12.26, Boletim da República - I Serie</a><a href="/files/br234.pdf">Baixar</a></div>'
    item=parse_listing(html,'https://inm.gov.mz/pt-br/bulletin')[0]
    assert item['detail_url']=='https://inm.gov.mz/br234'
    assert item['pdf_url']=='https://inm.gov.mz/files/br234.pdf'


def test_verify_flags_wrong_year_folder(tmp_path):
    from scraper.utils import sha256_bytes
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    data=valid_pdf('I SERIE - Numero 21\n1 de Maio de 2018')
    path=tmp_path/'raw'/'2026'/'wrong.pdf';path.parent.mkdir(parents=True);path.write_bytes(data)
    pid=db.upsert_publication(sid,{'external_id':'a','year':2026})
    db.set_download(pid,path,sha256_bytes(data))
    assert pipe.verify()[0]['detected_year']==2018


def test_accents_in_primary_instrument_header():
    from scraper.utils import pdf_metadata
    result=pdf_metadata(valid_pdf('REPÚBLICA DE MOÇAMBIQUE\nResolução nº 01/TS/CJ/2026, de 27 de Março'),ocr=False)
    assert result['year']==2026 and result['year_basis']=='instrument_header'


def test_interrupted_organization_orphan_is_reconciled(tmp_path):
    from scraper.utils import sha256_bytes
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    pid=db.upsert_publication(sid,{'external_id':'a','year':2026})
    data=valid_pdf();pipe._store({'id':pid,'title':'A','year':2026},data)
    orphan=tmp_path/'raw'/'old-copy.pdf';orphan.write_bytes(data)
    assert pipe.verify()[0]['error'].startswith('PDF sem referência')
    pipe.organize(True)
    assert not orphan.exists() and not pipe.verify()


def test_ocr_primary_act_below_letterhead():
    from scraper.utils import pdf_metadata
    model=Path(__file__).resolve().parents[1]/'data/models/tessdata/por.traineddata'
    if not model.is_file():pytest.skip('Execute main.py setup-ocr para testar OCR real')
    with fitz.open() as source:
        p=source.new_page();p.insert_text((50,50),'AUTORIDADE NACIONAL')
        p.insert_text((50,280),'Circular n. 03/GPCA/2026',fontsize=15)
        pix=p.get_pixmap(dpi=180)
        with fitz.open() as scanned:
            page=scanned.new_page(width=595,height=842);page.insert_image(page.rect,stream=pix.tobytes('png'))
            metadata=pdf_metadata(scanned.tobytes(),ocr=True)
    assert metadata['year']==2026 and metadata['year_verified']==1
    assert metadata['year_basis']=='instrument_header'


def test_year_remains_readable_when_ocr_loses_act_number():
    from scraper.utils import pdf_metadata
    result=pdf_metadata(valid_pdf('AUTORIDADE NACIONAL\nCIRCULAR No O | I GPCA / 2026'),ocr=False)
    assert result['year']==2026 and result['year_verified']==1


def test_diagnostic_uses_working_api_without_blocked_html(tmp_path):
    import requests,json
    from scraper.diagnostics import probe_sources
    class Client:
        respect_robots=True
        def get(self,url,**kwargs):
            assert '/wp-json/wp/v2/pages' in url
            r=requests.Response();r.status_code=200;r.url=url
            r._content=json.dumps([{'content':{'rendered':'<a href="/a.pdf">Lei</a>'}}]).encode()
            return r
    result=probe_sources([{'id':'ts','kind':'wordpress','url':'https://ts.test/legislacao/','name':'TS'}],Client(),tmp_path/'probe.json')[0]
    assert result['state']=='public_api' and result['candidates']==1


def test_host_failures_pause_requests(monkeypatch):
    from scraper.http import Client,PortalUnavailable
    import requests
    monkeypatch.setenv('RESPECT_ROBOTS','0');monkeypatch.setenv('HOST_FAILURE_THRESHOLD','2')
    client=Client();calls=[]
    def fail(*args,**kwargs):
        calls.append(args[0]);raise requests.ConnectionError('offline')
    monkeypatch.setattr(client.session_for('https://offline.test'),'get',fail)
    for _ in range(2):
        with pytest.raises(requests.ConnectionError):client.get('https://offline.test/a')
    with pytest.raises(PortalUnavailable):client.get('https://offline.test/b')
    assert len(calls)==2


def test_json_browser_challenge_is_explicit(monkeypatch):
    from scraper.http import Client,SecurityChallenge
    import requests
    monkeypatch.setenv('RESPECT_ROBOTS','0')
    r=requests.Response();r.status_code=403;r.url='https://portal.test/pesquisa'
    r._content_consumed=True
    r._content=b'{"acesso":"browser"}';r.headers['Content-Type']='application/json'
    client=Client();monkeypatch.setattr(client.session_for(r.url),'get',lambda *a,**kw:r)
    with pytest.raises(SecurityChallenge):client.get(r.url)


def test_report_selected_catalog_uses_configured_minimum(tmp_path,monkeypatch):
    from scraper.report import build_report
    monkeypatch.setenv('MIN_YEAR','2025')
    db=Database(tmp_path/'t.db')
    build_report(db,tmp_path)
    assert (tmp_path/'reports/catalogo.csv').read_bytes()==(tmp_path/'reports/catalogo_2025_em_diante.csv').read_bytes()


def test_defer_ocr_keeps_unverified_pdf_out_of_year_folder(tmp_path,monkeypatch):
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    pid=db.upsert_publication(sid,{'external_id':'a','year':2025})
    monkeypatch.setattr('scraper.pipeline.pdf_metadata',lambda data,ocr=None: {'year':None,'year_verified':0,'year_basis':'unverified'})
    pipe._store({'id':pid,'year':2025,'title':'candidate'},valid_pdf('No date'),defer_ocr=True)
    row=db.recent(1)[0]
    assert row['year'] is None and '/review/raw/' in row['local_path']
    assert row['status']=='needs_year_review'


def test_deferred_download_reuses_verified_ocr_cache(tmp_path):
    import json
    from scraper.utils import sha256_bytes
    pipe=Pipeline(Database(tmp_path/'t.db'),tmp_path)
    data=valid_pdf('no date')
    pipe._inspect(data,ocr=True)
    cache=next((tmp_path/'cache/headers-v3').glob('*_1_*.json'))
    cache.write_text(json.dumps({'parser':6,'metadata':{'year':2025,'year_verified':1,'year_basis':'ocr_header'}}))
    assert pipe._inspect(data,ocr=False)['year']==2025


def test_wordpress_page_failure_does_not_hide_media():
    from scraper.sources.wordpress import WordPressSource
    from types import SimpleNamespace
    class Client:
        def get(self,url,**kwargs):
            if url.endswith('/pages'):raise RuntimeError('page unavailable')
            return SimpleNamespace(headers={'X-WP-TotalPages':'1'},json=lambda:[{'id':1,'mime_type':'application/pdf','title':{'rendered':'Lei 2025'},'source_url':'https://x.test/lei2025.pdf'}])
    rows=WordPressSource(Client(),'test','https://x.test/').discover(None,2)
    assert len(rows)==1 and rows[0]['pdf_url'].endswith('lei2025.pdf')


def test_organize_can_review_selected_publications(tmp_path):
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    assert pipe.organize(True,publication_ids=[])==[]


def test_archive_month_uses_valid_document_date():
    from scraper.utils import archive_path
    assert str(archive_path('/tmp',{'year':2025,'publication_date':'2025-03-12','series':'II'},'abc')).startswith('/tmp/raw/2025/03 março/series-ii/')
    assert '/2025/SEM_MES/' in str(archive_path('/tmp',{'year':2025,'publication_date':'2026-03-12'},'abc'))


def test_series_without_date_is_detected():
    from scraper.metadata import classification_metadata
    for ser in ('I','II','III'):
        assert classification_metadata(valid_pdf(ser+' SERIE'),ocr=False)['series']==ser


def test_catalog_selected_has_one_row_per_binary(tmp_path):
    import csv
    from scraper.report import build_report
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic');data=valid_pdf()
    for title in ('A','B'):
        pid=db.upsert_publication(sid,{'external_id':title,'year':2026,'title':title})
        pipe._store({'id':pid,'year':2026,'title':title},data)
    build_report(db,tmp_path)
    with (tmp_path/'reports/catalogo.csv').open(encoding='utf-8-sig') as f:assert len(list(csv.DictReader(f)))==1
    with (tmp_path/'reports/catalogo_completo.csv').open(encoding='utf-8-sig') as f:assert len(list(csv.DictReader(f)))==2
    assert len(list((tmp_path/'raw').rglob('*.pdf')))==1


def test_two_organizations_cannot_run_together(tmp_path):
    import fcntl
    pipe=Pipeline(Database(tmp_path/'t.db'),tmp_path)
    directory=tmp_path/'database';directory.mkdir()
    with (directory/'organize.lock').open('a') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with pytest.raises(RuntimeError,match='reorganização'):pipe.organize(True)
    assert pipe.organize(False)==[]


def test_download_checks_pdf_series_even_when_old_cache_has_series(tmp_path,monkeypatch):
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    pid=db.upsert_publication(sid,{'external_id':'a','year':2026,'series':'I'})
    monkeypatch.setattr(pipe,'_inspect',lambda *a,**kw:{'year':2026,'year_verified':1,'series':'I'})
    pipe._store({'id':pid,'title':'BR','year':2026},valid_pdf('III SERIE - Numero 20\n2 de Maio de 2026'))
    row=db.recent(1)[0]
    assert row['series']=='III' and '/2026/05 maio/series-iii/' in row['local_path']


def test_requested_bulletin_name_and_written_month():
    from scraper.utils import archive_path
    p=archive_path('/tmp',{'year':2019,'series':'I','publication_date':'2019-12-24','bulletin_number':'248'},'abcdef123456789')
    assert str(p)=='/tmp/raw/2019/12 dezembro/series-i/br-series-i-24-12-2019-n.º-248--abcdef123456.pdf'


def test_conflicting_header_days_do_not_confirm_a_date():
    from scraper.metadata import header_metadata
    assert not header_metadata('I SERIE - Numero 20\n1 de Maio de 2026\n2 de Maio de 2026').get('publication_date')


def test_conflicting_dates_clear_previous_catalog_date(tmp_path):
    pipe=Pipeline(Database(tmp_path/'t.db'),tmp_path)
    result=pipe._organization_metadata(valid_pdf('I SERIE - Numero 20\n1 de Maio de 2026\n2 de Maio de 2026'),{'year':2026,'year_verified':1,'publication_date':'2026-05-01'})
    assert result['publication_date'] is None


def test_parallel_header_preparation_migrates_files(tmp_path,monkeypatch):
    from scraper.utils import sha256_bytes
    monkeypatch.setenv('OCR_WORKERS','2')
    db=Database(tmp_path/'t.db');pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://x.test','x','generic')
    for index in range(2):
        data=valid_pdf(f'I SERIE - Numero {index+1}\n24 de Dezembro de 2025')
        path=tmp_path/'raw'/f'old-{index}.pdf';path.parent.mkdir(exist_ok=True);path.write_bytes(data)
        pid=db.upsert_publication(sid,{'external_id':str(index),'year':2025})
        db.set_download(pid,path,sha256_bytes(data))
    pipe.organize(True)
    assert len(list((tmp_path/'raw/2025/12 dezembro/series-i').glob('*.pdf')))==2
    assert not pipe.verify()


def test_header_accepts_abbreviated_bulletin_number():
    from scraper.metadata import header_metadata
    for label in ('N.º','Nº','N.°','Número'):
        parsed=header_metadata(f'I SÉRIE — {label} 248\n24 de Dezembro de 2019')
        assert parsed['bulletin_number']=='248' and parsed['series']=='I'


def test_month_from_date_in_primary_act_heading(tmp_path):
    pipe=Pipeline(Database(tmp_path/'t.db'),tmp_path)
    data=valid_pdf('TRIBUNAL SUPREMO\nResolução nº 01/TS/CJ/2026, de 27 de Março')
    item={'year':2026,'year_verified':1,'year_basis':'instrument_header','year_evidence':'página 1: Resolução nº 01/TS/CJ/2026, de 27 de Março'}
    result=pipe._organization_metadata(data,item)
    assert result['publication_date']=='2026-03-27'


def test_old_year_from_cited_act_is_not_preserved(tmp_path):
    pipe=Pipeline(Database(tmp_path/'t.db'),tmp_path)
    data=valid_pdf('No ambito da implementacao do Diploma Ministerial 111/2025')
    old={'year':2025,'year_verified':1,'year_basis':'instrument_header','year_evidence':'página 1: No âmbito da implementação do Diploma Ministerial 111/2025'}
    result=pipe._organization_metadata(data,old)
    assert result['year'] is None and result['year_verified']==0


def test_classification_reads_missing_date_even_with_known_series(monkeypatch):
    from scraper import metadata

    def read_header(page, tessdata, **options):
        assert options['dpi'] == 300
        return 'II SÉRIE — Número 22\n5 de Março de 2025'

    monkeypatch.setattr(metadata, '_ocr_header', read_header)
    monkeypatch.setattr(metadata.Path, 'is_file', lambda self: True)
    result = metadata.classification_metadata(
        valid_pdf('II SERIE - Numero 22'),
        previous={'series': 'II', 'bulletin_number': '22'}
    )
    assert result['publication_date'] == '2025-03-05'
    assert result['year_basis'] == 'ocr_header'


def test_mef_docman_link_is_a_download_candidate():
    from scraper.sources.generic import parse_page_for_pdfs
    links = parse_page_for_pdfs(
        '<a href="/index.php/publicacoes/legislacao-dngrh/2238-br-43-i-serie-2025/file">BR 43 de 2025</a>',
        'https://www.mef.gov.mz/'
    )
    assert len(links) == 1
    assert links[0]['pdf_url'].endswith('/2238-br-43-i-serie-2025/file')


def test_edition_dedup_keeps_different_supplement(tmp_path):
    db=Database(tmp_path/'test.db')
    pipe=Pipeline(db,tmp_path)
    sid=db.source_id('https://public.test','Official','generic')
    header='III SERIE - Numero 51\n17 de Marco de 2026\n'
    for i,body in enumerate(['Texto original','Texto original','Suplemento']):
        item=dict(pdf_url=f'https://public.test/{i}',year=2026)
        item['id']=db.upsert_publication(sid,item)
        with fitz.open(stream=valid_pdf(header+body),filetype='pdf') as doc:
            doc.set_metadata({'producer':str(i)})
            pipe._store(item,doc.tobytes())
    assert len(list((tmp_path/'raw').rglob('*.pdf')))==2
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM publications WHERE status='duplicate_content'").fetchone()[0]==1

@pytest.mark.parametrize('failure',['pause','stop','denied','timeout'])
def test_resume_exact_document_before_new_scan(tmp_path,monkeypatch,failure):
    from scraper.http import PortalUnavailable, SecurityChallenge
    from main import scan_unless_interrupted
    from types import SimpleNamespace
    pipe=_rotation_queue(tmp_path)
    root='https://a.test/'
    seen=[]
    def download(url):
        seen.append(url)
        if url==root+'2':
            if failure=='timeout':
                from requests import Timeout
                raise Timeout()
            if failure=='stop':
                raise KeyboardInterrupt()
            if failure=='denied':
                pipe.client.control.event('a.test','ACCESS_RESTRICTED','http_403',hold=True)
                raise SecurityChallenge()
            raise PortalUnavailable()
        return valid_pdf(),{}
    monkeypatch.setattr(pipe.client,'download',download)
    if failure=='stop':
        with pytest.raises(KeyboardInterrupt):
            pipe.download_pending(source_ids=[root])
    else:
        assert pipe.download_pending(source_ids=[root])==2
    resumed=Pipeline(Database(tmp_path/'queue.db'),tmp_path)
    pending=resumed.db.interrupted(root,2025)
    assert len(pending)==1
    sid=resumed.db.source_id(root,'a','generic')
    resumed.db.upsert_publication(sid,dict(pdf_url=root+'new',year=2026,series='III'))
    monkeypatch.setattr(resumed,'scan',lambda *a:pytest.fail('repetiu a pesquisa'))
    scan_unless_interrupted(resumed,SimpleNamespace(url=root,name='a'),None,5)
    def success(url):
        seen.append(url)
        return valid_pdf(),{}
    monkeypatch.setattr(resumed.client,'download',success)
    if failure=='denied':
        assert resumed.download_pending(1,source_ids=[root])==0
        assert resumed.client.control.resume('a.test')
    assert resumed.download_pending(1,source_ids=[root])==1
    assert seen==[root+x for x in ('0','1','2','2')]
    assert not resumed.db.interrupted(root,2025)


def test_mozlex_resume_page_after_restart(tmp_path,monkeypatch):
    from scraper.sources.mozlex import MozlexSource
    from scraper.http import PortalUnavailable
    from types import SimpleNamespace
    calls=[]
    def fetch(url):
        calls.append(url)
        page=int(url.split('=')[-1]) if '=' in url else 1
        if len(calls)==2:
            raise PortalUnavailable()
        return SimpleNamespace(text=f'página {page} de 3 <a href="/diploma/{page}">Lei</a>')
    def scan():
        pipe=Pipeline(Database(tmp_path/'queue.db'),tmp_path)
        monkeypatch.setattr(pipe.client,'get',fetch)
        return pipe.scan(MozlexSource(pipe.client),2025,3)
    with pytest.raises(PortalUnavailable):
        scan()
    assert len(Database(tmp_path/'queue.db').pending_downloads(10))==1
    assert scan()==2
    assert calls[1]==calls[2] and calls[2].endswith('pagina=2')
    assert len(Database(tmp_path/'queue.db').pending_downloads(10))==3
    assert scan()==0
    assert calls[4]==calls[0]

def test_legacy_download_cursor(tmp_path):
    pipe=_rotation_queue(tmp_path)
    with pipe.db.connect() as db:
        db.execute("INSERT INTO download_turns VALUES('a.test',1,2,3)")
        db.execute("ALTER TABLE publications DROP COLUMN interrupted")
    restored=Database(tmp_path/'queue.db')
    assert restored.interrupted('https://a.test/',2025)==[3]
    assert restored.pending_downloads(1)[0]['id']==3
    restored.mark_status(3,'download_error')
    assert not Database(tmp_path/'queue.db').interrupted('https://a.test/',2025)

def test_legacy_denied_requires_authorization(tmp_path,monkeypatch):
    pipe=_rotation_queue(tmp_path)
    for _ in range(3):
        pipe.db.mark_status(3,'download_error',{'error':'403 Client Error: Forbidden'})
    with pipe.db.connect() as db:
        db.execute("INSERT INTO download_turns VALUES('a.test',1,2,3)")
        db.execute("ALTER TABLE publications DROP COLUMN interrupted")
    def restart():
        return Pipeline(Database(tmp_path/'queue.db'),tmp_path)
    resumed=restart()
    root='https://a.test/'
    assert resumed.db.interrupted(root,2025)==[3]
    assert resumed.download_pending(1,True,[root])==0
    assert resumed.client.control.resume('a.test')
    resumed=restart()
    calls=[]
    monkeypatch.setattr(resumed.client,'download',lambda url:(calls.append(url) or valid_pdf(),{}))
    assert resumed.download_pending(1,True,[root])==1
    assert calls==[root+'2']
