"""Entrada manual com progresso por conteúdo e preservação dos originais."""
import json
import time
from pathlib import Path
from .utils import atomic_write, sha256_bytes, sha256_file, archive_operation


class Inbox:
    def __init__(self, pipeline):
        self.pipe = pipeline
        self.base = pipeline.base

    @archive_operation
    def collect(self, folder=None, retry_review=False):
        folder = Path(folder or self.base/'entrada').resolve()
        for name in ('raw','review','excluded','text'):
            root = self.base/name
            if folder.is_relative_to(root) or root.is_relative_to(folder):
                raise ValueError('Escolha uma pasta de entrada separada do arquivo')
        folder.mkdir(parents=True,exist_ok=True)
        db = self.pipe.db
        with db.connect() as c:
            c.execute('CREATE TABLE IF NOT EXISTS manual_receipts(digest TEXT PRIMARY KEY, publication_id INTEGER, original_path TEXT, updated REAL)')
        sid = db.source_id('local://manual','Importacao manual','manual')
        results = []
        for path in sorted(folder.rglob('*')):
            if path.is_symlink() or not path.is_file() or path.suffix.lower()!='.pdf':
                continue
            result = dict(original=str(path),status='error')
            try:
                before = path.stat()
                if time.time()-before.st_mtime<5:
                    result['status']='waiting'
                    continue
                if before.st_size>self.pipe.client.max_bytes:
                    raise ValueError('PDF excede o tamanho máximo configurado')
                data = path.read_bytes()
                after = path.stat()
                if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                    result['status']='waiting'
                    continue
                digest = sha256_bytes(data)
                with db.connect() as c:
                    prior = c.execute('SELECT p.* FROM manual_receipts r JOIN publications p ON p.id=r.publication_id WHERE r.digest=?',(digest,)).fetchone()
                if prior and not retry_review:
                    saved = prior['local_path']
                    if prior['status']=='out_of_scope' or (saved and Path(saved).is_file() and sha256_file(saved)==prior['sha256']):
                        result.update(status='already_processed',publication_id=prior['id'],destination=saved)
                        continue
                item = dict(external_id='manual-sha256:'+digest,title=path.stem,
                            detail_url=path.as_uri(),pdf_url=path.as_uri(),year=None)
                item['id'] = db.upsert_publication(sid,item)
                self.pipe._store(item,data)
                with db.connect() as c:
                    c.execute('INSERT OR REPLACE INTO manual_receipts VALUES(?,?,?,?)',(digest,item['id'],str(path),time.time()))
                    stored = c.execute('SELECT status,local_path FROM publications WHERE id=?',(item['id'],)).fetchone()
                result.update(status=stored['status'],publication_id=item['id'],destination=stored['local_path'])
            except Exception as exc:
                result['error']=type(exc).__name__
            finally:
                results.append(result)
        atomic_write(self.base/'reports'/'entrada-manual.json',json.dumps(results,ensure_ascii=False,indent=2).encode())
        return results
