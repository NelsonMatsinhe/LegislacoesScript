import logging
import os
import json
from pathlib import Path
import pymupdf as fitz
from .http import Client, RobotsDenied, SecurityChallenge
from .utils import (sha256_file, sha256_bytes, classify_instruments, safe_year,
                    pdf_metadata, archive_path, atomic_write, archive_operation)

log = logging.getLogger(__name__)


class Pipeline:
    def __init__(self, db, base):
        self.db, self.base, self.client = db, Path(base).resolve(), Client()
        self.min_year = safe_year(os.getenv('MIN_YEAR'),2025)

    def _inspect(self, source, ocr=None):
        digest = sha256_bytes(source) if isinstance(source,bytes) else sha256_file(source)
        mode = os.getenv('PDF_HEADER_OCR','1') if ocr is None else ('1' if ocr else '0')
        model = Path(os.getenv('TESSDATA_PREFIX',str(Path(__file__).resolve().parent.parent/'data/models/tessdata'))) / 'por.traineddata'
        stamp = str(model.stat().st_mtime_ns) if model.is_file() else 'none'
        cache = self.base / 'cache' / 'headers-v3' / (digest+'_'+mode+'_'+stamp+'.json')
        if mode=='0':
            verified_cache=cache.with_name(digest+'_1_'+stamp+'.json')
            if verified_cache.exists():
                saved=json.loads(verified_cache.read_text())
                previous=saved.get('metadata',saved)
                if previous.get('year_verified') and previous.get('year'): return previous

        if cache.exists():
            stored=json.loads(cache.read_text())
            if stored.get('parser')==6: return stored['metadata']
            previous=stored.get('metadata',stored)
            if previous.get('year'): return previous
        result = pdf_metadata(source,ocr=ocr)
        atomic_write(cache,json.dumps({'parser':6,'metadata':result},ensure_ascii=False).encode())
        return result

    def _organization_metadata(self,source,item):
        from .metadata import classification_metadata
        digest=sha256_bytes(source) if isinstance(source,bytes) else sha256_file(source)
        model=Path(os.getenv('TESSDATA_PREFIX',str(Path(__file__).resolve().parent.parent/'data/models/tessdata')))/'por.traineddata'
        mode=os.getenv('PDF_HEADER_OCR','1')
        stamp=str(model.stat().st_mtime_ns) if model.is_file() else 'none'
        cache=self.base/'cache'/'classification-v3'/(digest+'_'+mode+'_'+stamp+'.json')
        if cache.exists(): detected=json.loads(cache.read_text())
        else:
            previous_path=self.base/'cache'/'classification-v2'/cache.name
            previous=json.loads(previous_path.read_text()) if previous_path.exists() else None
            detected=classification_metadata(source,ocr=mode not in ('0','false','no'),previous=previous)
            atomic_write(cache,json.dumps(detected,ensure_ascii=False).encode())
        metadata={k:item.get(k) for k in ('year','publication_date','year_verified','year_basis','year_evidence','bulletin_number')}
        if metadata.get('year_basis')=='instrument_header':
            import re
            from .utils import norm
            heading=norm((metadata.get('year_evidence') or '').split(':',1)[-1])
            if not re.match(r'(?:lei|decreto|diploma|resolucao|circular|aviso|despacho|directiva)\b',heading):
                metadata.update(year=None,publication_date=None,year_verified=0,year_basis='unverified',year_evidence='')
        if not metadata.get('year_verified'): metadata.update(year=None,publication_date=None)
        metadata.update(detected)
        # Uma data antiga no catálogo não deve prevalecer sobre contradições legíveis no cabeçalho.
        from .metadata import header_metadata
        with (fitz.open(stream=source,filetype='pdf') if isinstance(source,bytes) else fitz.open(source)) as document:
            page=document[0]
            header=page.get_text('text',clip=fitz.Rect(0,0,page.rect.width,page.rect.height*.27),sort=True)
            fresh=header_metadata(header)
            for field in ('series','bulletin_number'):
                if fresh.get(field): metadata[field]=fresh[field]
            evidence=fresh.get('year_evidence','')
        if evidence.startswith('Datas contraditórias'):
            metadata['publication_date']=None
        elif not metadata.get('publication_date') and metadata.get('year_verified') and metadata.get('year_basis')=='instrument_header':
            # Data do próprio acto: ano no identificador e dia/mês na mesma epígrafe.
            import re
            from datetime import date
            from .metadata import MONTHS
            from .utils import norm
            heading=norm((metadata.get('year_evidence') or '').split(':',1)[-1])
            years=re.findall(r'\b(?:19|20)\d{2}\b',heading)
            own=re.match(r'(?:lei|decreto|diploma|resolucao|circular|aviso|despacho|directiva)\b',heading)
            day=re.search(r'\b(\d{1,2}) de ('+'|'.join(MONTHS)+r')\b',heading)
            if own and years==[str(metadata['year'])] and day:
                try: metadata['publication_date']=date(metadata['year'],MONTHS.index(day[2])+1,int(day[1])).isoformat()
                except ValueError: pass
        return metadata

    def _archive_root(self, item):
        if not item.get('year_verified') or not item.get('year'):
            return self.base / 'review'
        return self.base / 'excluded' if item['year'] < self.min_year else self.base


    def scan(self, source, year, pages, series=None):
        sid = self.db.source_id(source.url, source.name, source.kind)
        n = 0
        for item in source.discover(year, pages, series, self.db.known(sid)):
            if not isinstance(item, dict):
                continue
            item = dict(item)
            item['year'] = safe_year(item.get('year'))
            if item['year'] and item['year'] < self.min_year:
                continue
            self.db.upsert_publication(sid, item)
            n += 1
        return n

    def scan_years(self, source, years, pages, series=None):
        return sum(self.scan(source, y, pages, series) for y in sorted(set(years)))

    def _store(self, item, data, defer_ocr=False):
        # Abrir o PDF impede guardar HTML, PDFs truncados e falsos %PDF.
        metadata = self._inspect(data,ocr=False if defer_ocr else None)
        if not defer_ocr:
            metadata.update(self._organization_metadata(data,{**item,**metadata}))
        metadata.setdefault('series','SEM_SERIE')
        metadata.setdefault('bulletin_number',None)
        digest = sha256_bytes(data)
        item.update(metadata)
        self.db.update_metadata(item['id'], metadata)
        if item.get('year_verified') and item['year'] < self.min_year:
            self.db.mark_status(item['id'],'out_of_scope',{'min_year':self.min_year,'evidence':metadata.get('year_evidence')})
            return False
        existing = self.db.publication_with_local_by_sha(digest, item['id'])
        if existing and Path(existing['local_path']).is_file():
            self.db.set_download(item['id'], existing['local_path'], digest,
                                 status='duplicate_binary', duplicate_of=existing['id'])
            return bool(item.get('year_verified'))
        path = archive_path(self._archive_root(item), item, digest)
        if path.exists() and sha256_file(path) != digest:
            raise ValueError(f'Colisão de nome: {path}')
        atomic_write(path, data)
        self.db.set_download(item['id'], path.resolve(), digest,status='downloaded' if item.get('year_verified') else 'needs_year_review')
        log.info('PDF guardado: %s', path)
        return bool(item.get('year_verified'))

    def import_pdfs(self, folder, year=None):
        sid = self.db.source_id('local://manual', 'Importacao manual', 'manual')
        count = 0
        for path in sorted(Path(folder).rglob('*')):
            if not path.is_file() or path.suffix.lower() != '.pdf':
                continue
            try:
                data = path.read_bytes()
                pdf_metadata(data)
                item = {'external_id': 'manual:' + str(path.resolve()), 'title': path.stem,
                        'year': safe_year(year), 'pdf_url': path.resolve().as_uri(),
                        'detail_url': path.resolve().as_uri()}
                item['id'] = self.db.upsert_publication(sid, item)
                self._store(item, data)
                count += 1
            except Exception:
                log.exception('Falha ao importar %s', path)
        return count

    def download_pending(self, limit=500, retry_errors=False, source_ids=None, defer_ocr=False):
        count = 0
        for item in self.db.pending_downloads(limit, retry_errors, source_ids,self.min_year):
            url = item['pdf_url']
            try:
                previous = self.db.publication_with_local_by_pdf_url(url)
                if previous and previous['id'] != item['id'] and Path(previous['local_path']).is_file():
                    count += bool(self._store(item,Path(previous['local_path']).read_bytes(),defer_ocr))
                else:
                    data, _ = self.client.download(url)
                    count += bool(self._store(item, data,defer_ocr))
            except Exception as exc:
                status = 'security_challenge' if isinstance(exc,SecurityChallenge) else ('robots_blocked' if isinstance(exc, RobotsDenied) else 'download_error')
                log.warning('Download falhou id=%s %s: %s', item['id'], url, exc)
                self.db.mark_status(item['id'], status, {'url': url, 'error': str(exc)[:500]})
        return count

    def extract_pending(self, limit=500):
        count = 0
        for item in self.db.pending_extract(limit):
            try:
                with fitz.open(item['local_path']) as doc:
                    text = '\n'.join(p.get_text() for p in doc)
                if len(text.strip()) < 30:
                    text = '[PDF sem camada de texto; OCR nao executado automaticamente.]'
                root=self._archive_root(item)
                path=(root/'text'/Path(item['local_path']).relative_to(root/'raw')).with_suffix('.txt')
                atomic_write(path, text.encode('utf-8'))
                self.db.set_text(item['id'], path.resolve(), text, classify_instruments(text))
                count += 1
            except Exception as exc:
                log.warning('Extracção falhou id=%s: %s', item['id'], exc)
                self.db.mark_status(item['id'], 'extract_error', {'error': str(exc)[:500]})
        return count

    @archive_operation
    def organize(self, apply=False, publication_ids=None):
        """Planeia sem escrever; em aplicação actualiza todos os aliases do ficheiro."""
        with self.db.connect() as c:
            query='SELECT * FROM publications WHERE local_path IS NOT NULL'
            params=[]
            if publication_ids is not None:
                if not publication_ids: return []
                query+=' AND id IN ('+','.join('?' for _ in publication_ids)+')'
                params=list(publication_ids)
            rows = [dict(r) for r in c.execute(query+' ORDER BY id',params)]
        workers=max(1,min(4,int(os.getenv('OCR_WORKERS','1'))))
        if workers>1:
            from concurrent.futures import ProcessPoolExecutor,as_completed
            import multiprocessing
            from .metadata import cache_classification
            model=Path(os.getenv('TESSDATA_PREFIX',str(Path(__file__).resolve().parent.parent/'data/models/tessdata')))/'por.traineddata'
            stamp=str(model.stat().st_mtime_ns) if model.is_file() else 'none'
            mode=os.getenv('PDF_HEADER_OCR','1')
            tasks={}
            for row in rows:
                source=Path(row['local_path'])
                if not source.is_file(): continue
                digest=sha256_file(source)
                cache=self.base/'cache'/'classification-v3'/(digest+'_'+mode+'_'+stamp+'.json')
                if not cache.exists() and digest not in tasks:
                    previous_path=self.base/'cache'/'classification-v2'/cache.name
                    previous=json.loads(previous_path.read_text()) if previous_path.exists() else None
                    tasks[digest]=(str(source),str(cache),mode not in ('0','false','no'),previous)
            if tasks:
                log.info('Verificar %s cabeçalhos em %s processos',len(tasks),workers)
                with ProcessPoolExecutor(max_workers=workers,mp_context=multiprocessing.get_context('spawn')) as executor:
                    futures=[executor.submit(cache_classification,task) for task in tasks.values()]
                    for position,future in enumerate(as_completed(futures),1):
                        try: future.result()
                        except Exception: log.exception('Falha na preparação do cabeçalho')
                        if position%20==0: log.info('OCR preparado: %s/%s',position,len(futures))
        changes = []
        relocated = {}
        digest_targets = {}
        for position,item in enumerate(rows,1):
            if position % 20 == 1: log.info('Verificar cabeçalhos: %s/%s',position,len(rows))
            with self.db.connect() as c:
                item = dict(c.execute('SELECT * FROM publications WHERE id=?',(item['id'],)).fetchone())
            original_metadata = {k:item.get(k) for k in ('title','year','series','bulletin_number','publication_date','year_verified','year_basis','year_evidence')}
            old = Path(relocated.get(item['local_path'], item['local_path']))
            if not old.is_file():
                log.warning('Ficheiro ausente id=%s: %s', item['id'], old)
                continue
            try:
                from .sources.generic import _guess_year
                metadata = self._organization_metadata(old,item)
                metadata.setdefault('series','SEM_SERIE')
                metadata.setdefault('bulletin_number',None)
                from .sources.generic import GENERIC_LABELS, _title
                from bs4 import BeautifulSoup
                if GENERIC_LABELS.match(item.get('title') or '') and item.get('pdf_url'):
                    item['title'] = _title(BeautifulSoup('<a></a>', 'html.parser').a, item['pdf_url'])
                    metadata['title'] = item['title']
                item.update(metadata)
                digest = sha256_file(old)
                target = digest_targets.setdefault(digest, archive_path(self._archive_root(item), item, digest).resolve())
                text_old = Path(item['text_path']) if item['text_path'] else None
                root=self._archive_root(item)
                text_target=(root/'text'/target.relative_to(root/'raw')).with_suffix('.txt')
                expected_status = 'needs_year_review' if not item.get('year_verified') else ('out_of_scope' if item['year'] < self.min_year else None)
                status_ok = (item['status']==expected_status) if expected_status else item['status'] not in ('needs_year_review','out_of_scope')
                if old.resolve() == target and status_ok and all(original_metadata.get(k) == v for k,v in metadata.items()):
                    continue
                changes.append({'id': item['id'], 'from': str(old), 'to': str(target), 'metadata': metadata})
                if not apply:
                    continue
                if target.exists() and sha256_file(target) != digest:
                    raise ValueError(f'Destino contém outro PDF: {target}')
                if old.resolve() != target:
                    atomic_write(target, old.read_bytes())
                if text_old and text_old.is_file() and text_old.resolve() != text_target:
                    if text_target.exists() and text_target.read_bytes() != text_old.read_bytes():
                        raise ValueError(f'Destino contém outro texto: {text_target}')
                    atomic_write(text_target, text_old.read_bytes())
                # Todas as referências do mesmo ficheiro mudam numa única transacção.
                scope = 'needs_year_review' if not item.get('year_verified') else ('out_of_scope' if item['year'] < self.min_year else None)
                fields=[k for k in ('title','series','year','bulletin_number','publication_date','year_verified','year_basis','year_evidence') if k in metadata and k!='title']
                with self.db.connect() as c:
                    c.execute('UPDATE publications SET local_path=?,'+','.join(k+'=?' for k in fields)+' WHERE local_path=?',
                              [str(target)]+[metadata[k] for k in fields]+[str(old)])
                    if metadata.get('title'): c.execute('UPDATE publications SET title=? WHERE id=?',(metadata['title'],item['id']))
                    if text_old and text_old.is_file():
                        c.execute('UPDATE publications SET text_path=? WHERE text_path=?', (str(text_target), str(text_old)))
                    if scope:
                        c.execute('UPDATE publications SET status=? WHERE local_path=?',(scope,str(target)))
                    else:
                        c.execute("UPDATE publications SET status=CASE WHEN text_path IS NULL THEN 'downloaded' ELSE 'processed' END WHERE local_path=? AND status IN ('needs_year_review','out_of_scope')",(str(target),))
                relocated[item['local_path']] = str(target)
                # Os outros registos da mesma origem serão reavaliados na próxima execução.
                if old.resolve() != target and any(old.is_relative_to(self.base / folder) for folder in ('raw','review/raw','excluded/raw')):
                    old.unlink(missing_ok=True)
                if text_old and text_old.resolve() != text_target and any(text_old.is_relative_to(self.base / folder) for folder in ('text','review/text','excluded/text')):
                    text_old.unlink(missing_ok=True)
            except Exception:
                log.exception('Falha ao organizar id=%s', item['id'])
        if apply:
            self._remove_verified_orphans()
            for root in [self.base/folder for folder in ('raw','text','review/raw','review/text','excluded/raw','excluded/text')]:
                for folder in sorted(root.rglob('*'), key=lambda p: len(p.parts), reverse=True):
                    if folder.is_dir():
                        try: folder.rmdir()
                        except OSError: pass
        return changes

    def _remove_verified_orphans(self):
        # Uma execução interrompida pode deixar a cópia original depois de mudar as referências.
        # Só remover quando outra cópia catalogada tem exactamente os mesmos bytes.
        with self.db.connect() as c:
            referenced={r[0] for r in c.execute('SELECT local_path FROM publications WHERE local_path IS NOT NULL')}
        for path in (p for folder in ('raw','review/raw','excluded/raw') for p in (self.base/folder).rglob('*.pdf')):
            if str(path.resolve()) in referenced: continue
            digest=sha256_file(path)
            known=self.db.publication_with_local_by_sha(digest)
            if known and Path(known['local_path']).is_file() and sha256_file(known['local_path'])==digest:
                path.unlink()
                log.info('Cópia órfã reconciliada: %s',path)

        with self.db.connect() as c:
            text_paths={r[0] for r in c.execute('SELECT text_path FROM publications WHERE text_path IS NOT NULL')}
        text_hashes={sha256_file(p) for p in text_paths if Path(p).is_file()}
        for path in (self.base/'text').rglob('*.txt'):
            if str(path.resolve()) not in text_paths and sha256_file(path) in text_hashes:
                path.unlink()

    def verify(self, repair=False):
        issues = []
        with self.db.connect() as c:
            rows = [dict(r) for r in c.execute('SELECT * FROM publications WHERE local_path IS NOT NULL')]
        for item in rows:
            try:
                path = Path(item['local_path'])
                if sha256_file(path) != item['sha256']:
                    raise ValueError('SHA-256 não corresponde ao catálogo')
                detected = self._organization_metadata(path,item)
            except Exception as exc:
                issues.append({'id': item['id'], 'path': item['local_path'], 'error': str(exc)})
                if repair:
                    invalid = Path(item['local_path'])
                    if invalid.is_file() and invalid.is_relative_to(self.base.resolve() / 'raw'):
                        quarantine = self.base / 'quarantine' / (sha256_file(invalid) + '.bin')
                        atomic_write(quarantine, invalid.read_bytes())
                        invalid.unlink()
                    if item['text_path']:
                        invalid_text = Path(item['text_path'])
                        if invalid_text.is_file() and invalid_text.is_relative_to(self.base.resolve() / 'text'):
                            atomic_write(self.base / 'quarantine' / (str(item['id']) + '_texto.txt'), invalid_text.read_bytes())
                            invalid_text.unlink()
                    with self.db.connect() as c:
                        c.execute("UPDATE publications SET local_path=NULL,text_path=NULL,sha256=NULL,status='discovered' WHERE id=?", (item['id'],))
                        c.execute('DELETE FROM instruments WHERE publication_id=?', (item['id'],))
                    self.db.mark_status(item['id'], 'discovered', {'integrity_error': str(exc)})
                continue
            in_main=path.is_relative_to(self.base/'raw')
            expected=self._archive_root({**item,**detected})
            correct_folder=archive_path(expected,{**item,**detected},item['sha256']).parent
            if path.parent!=correct_folder:
                issues.append({'id':item['id'],'path':str(path),'error':'Pasta de ano/mês/série incorrecta; executar organize --apply','detected_year':detected.get('year')})
            if in_main and (expected!=self.base or detected.get('year')!=item['year']):
                issues.append({'id':item['id'],'path':str(path),'error':'Ano/pasta por confirmar: executar organize --apply','detected_year':detected.get('year')})
            if item['text_path'] and not Path(item['text_path']).is_file():
                issues.append({'id': item['id'], 'path': item['text_path'], 'error': 'Texto ausente'})
                if repair:
                    with self.db.connect() as c:
                        c.execute('UPDATE publications SET text_path=NULL WHERE id=?', (item['id'],))
        referenced={str(Path(r['local_path']).resolve()) for r in rows}
        for path in (p for folder in ('raw','review/raw','excluded/raw') for p in (self.base/folder).rglob('*.pdf')):
            if str(path.resolve()) not in referenced:
                issues.append({'path':str(path),'error':'PDF sem referência no catálogo; executar organize --apply'})
        by_hash={}
        for row in rows:
            path=row['local_path']
            if Path(path).is_file(): by_hash.setdefault(row['sha256'],set()).add(path)
        for digest,paths in by_hash.items():
            if len(paths)>1: issues.append({'sha256':digest,'paths':sorted(paths),'error':'PDF idêntico em mais de um ficheiro; executar organize --apply'})
        return issues
