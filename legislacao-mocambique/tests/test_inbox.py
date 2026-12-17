import os
import time
import pymupdf as fitz
from scraper.db import Database
from scraper.pipeline import Pipeline
from scraper.inbox import Inbox


def prepare(tmp_path,monkeypatch):
    monkeypatch.setenv('PDF_HEADER_OCR','0')
    p=Pipeline(Database(tmp_path/'database/catalogue.db'),tmp_path)
    folder=tmp_path/'entrada'
    folder.mkdir()
    return p,folder


def pdf(path,year=2026):
    with fitz.open() as d:
        d.new_page().insert_text((40,40),f'20 de Janeiro de {year}\nII SERIE - Numero 12\nBOLETIM DA REPUBLICA')
        d.save(path)
    os.utime(path,(time.time()-10,time.time()-10))
    return path.read_bytes()


def test_restart_and_duplicate_preserve_original(tmp_path,monkeypatch):
    p,folder=prepare(tmp_path,monkeypatch)
    original=pdf(folder/'a.pdf')
    assert Inbox(p).collect()[0]['status']=='downloaded'
    (folder/'copy.PDF').write_bytes(original)
    os.utime(folder/'copy.PDF',(time.time()-10,time.time()-10))
    p=Pipeline(Database(p.db.path),tmp_path)
    assert all(x['status']=='already_processed' for x in Inbox(p).collect())
    assert (folder/'a.pdf').read_bytes()==original
    assert len(list((tmp_path/'raw').rglob('*.pdf')))==1
    with p.db.connect() as c: assert c.execute('select count(*) from publications').fetchone()[0]==1


def test_replaced_file_is_new_document(tmp_path,monkeypatch):
    p,folder=prepare(tmp_path,monkeypatch)
    pdf(folder/'same.pdf',2025)
    first=Inbox(p).collect()[0]['destination']
    (folder/'same.pdf').unlink()
    pdf(folder/'same.pdf',2026)
    second=Inbox(p).collect()[0]['destination']
    assert first!=second
    assert len(list((tmp_path/'raw').rglob('*.pdf')))==2


def test_old_corrupted_and_in_progress(tmp_path,monkeypatch):
    p,folder=prepare(tmp_path,monkeypatch)
    pdf(folder/'old.pdf',2024)
    (folder/'broken.pdf').write_bytes(b'not a pdf')
    os.utime(folder/'broken.pdf',(time.time()-10,time.time()-10))
    (folder/'current.pdf').write_bytes(b'pending')
    rows={x['original'].split('/')[-1]:x for x in Inbox(p).collect()}
    assert rows['old.pdf']['status']=='out_of_scope'
    assert rows['broken.pdf']['status']=='error'
    assert rows['current.pdf']['status']=='waiting'
    assert not list((tmp_path/'raw').rglob('*.pdf'))
