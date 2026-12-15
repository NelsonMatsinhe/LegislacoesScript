import sqlite3, json
from pathlib import Path

SCHEMA="""
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS scan_progress(source_id INTEGER, scope TEXT, year INTEGER, page INTEGER, PRIMARY KEY(source_id,scope));
CREATE TABLE IF NOT EXISTS download_turns(host TEXT PRIMARY KEY, turn INTEGER NOT NULL, batch INTEGER NOT NULL, retry_id INTEGER);
CREATE TABLE IF NOT EXISTS sources(id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, enabled INTEGER DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS publications(id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL, external_id TEXT, title TEXT, series TEXT, bulletin_number TEXT, publication_date TEXT, year INTEGER, detail_url TEXT, pdf_url TEXT, description TEXT, status TEXT DEFAULT 'discovered', local_path TEXT, sha256 TEXT, text_path TEXT, last_seen TEXT DEFAULT CURRENT_TIMESTAMP, created_at TEXT DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(source_id) REFERENCES sources(id), UNIQUE(source_id,external_id));
CREATE INDEX IF NOT EXISTS idx_pub_year_series ON publications(year,series);
CREATE INDEX IF NOT EXISTS idx_pub_hash ON publications(sha256);
CREATE INDEX IF NOT EXISTS idx_pub_pdf_url ON publications(pdf_url);
CREATE INDEX IF NOT EXISTS idx_pub_status ON publications(status);
CREATE TABLE IF NOT EXISTS origins(id INTEGER PRIMARY KEY, publication_id INTEGER NOT NULL, source_url TEXT NOT NULL, first_seen TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(publication_id,source_url), FOREIGN KEY(publication_id) REFERENCES publications(id));
CREATE TABLE IF NOT EXISTS instruments(id INTEGER PRIMARY KEY, publication_id INTEGER NOT NULL, kind TEXT, number TEXT, year INTEGER, matched_text TEXT, identity_key TEXT, review_status TEXT DEFAULT 'needs_review', FOREIGN KEY(publication_id) REFERENCES publications(id));
CREATE INDEX IF NOT EXISTS idx_instrument_key ON instruments(identity_key);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, publication_id INTEGER, event_type TEXT, details TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_events_publication ON events(publication_id,event_type,id);
"""
class ManagedConnection(sqlite3.Connection):
 def __exit__(self,*args):
  try: return super().__exit__(*args)
  finally: self.close()

class Database:
 def __init__(self,path):
  self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
  with self.connect() as c:
   c.executescript(SCHEMA)
   if 'page' not in {r[1] for r in c.execute('PRAGMA table_info(instruments)')}:
    c.execute('ALTER TABLE instruments ADD COLUMN page INTEGER')
   existing={r[1] for r in c.execute('PRAGMA table_info(publications)')}
   for name,kind in {'interrupted':'INTEGER DEFAULT 0','year_verified':'INTEGER DEFAULT 0','year_basis':'TEXT','year_evidence':'TEXT','listed_year':'INTEGER'}.items():
    if name not in existing: c.execute(f'ALTER TABLE publications ADD COLUMN {name} {kind}')
   if 'interrupted' not in existing:
    # Aproveitar os pontos de retoma da versão que gravava apenas no fim do lote.
    c.execute("""UPDATE publications SET interrupted=1 WHERE local_path IS NULL
     AND status='discovered' AND id IN (SELECT retry_id FROM download_turns WHERE retry_id IS NOT NULL)""")
    for row in c.execute("""SELECT p.id,e.details FROM download_turns t JOIN publications p ON p.id=t.retry_id
      JOIN events e ON e.id=(SELECT MAX(id) FROM events WHERE publication_id=p.id AND event_type='status')
      WHERE p.status='download_error' AND p.local_path IS NULL""").fetchall():
     try:
      error=json.loads(row['details']).get('error','')
     except (ValueError,TypeError,AttributeError):
      continue
     if str(error).startswith(('401 ','403 ','SecurityChallenge')):
      c.execute('UPDATE publications SET interrupted=2 WHERE id=?',(row['id'],))
   if 'listed_year' not in existing:
    c.execute('UPDATE publications SET listed_year=year WHERE listed_year IS NULL AND year_verified=0')
 def connect(self):
  c=sqlite3.connect(self.path, timeout=30, factory=ManagedConnection); c.row_factory=sqlite3.Row; c.execute("PRAGMA foreign_keys=ON"); return c
 def add_source(self,name,url,kind):
  with self.connect() as c: c.execute("INSERT INTO sources(name,url,kind) VALUES(?,?,?) ON CONFLICT(url) DO UPDATE SET name=excluded.name,kind=excluded.kind",(name,url,kind))
 def list_sources(self):
  with self.connect() as c: return [dict(x) for x in c.execute("SELECT * FROM sources ORDER BY id")]
 def source_id(self,url,name,kind):
  self.add_source(name,url,kind)
  with self.connect() as c: return c.execute("SELECT id FROM sources WHERE url=?",(url,)).fetchone()[0]
 def upsert_publication(self,source_id,item):
  ext=str(item.get('external_id') or item.get('detail_url') or item.get('pdf_url') or '').strip()
  if not ext: raise ValueError('publication sem external_id/detail_url/pdf_url')
  with self.connect() as c:
   row=c.execute("SELECT id FROM publications WHERE source_id=? AND external_id=?",(source_id,ext)).fetchone()
   if row:
    pid=row['id']; c.execute("UPDATE publications SET title=COALESCE(?,title),series=CASE WHEN local_path IS NULL THEN COALESCE(?,series) ELSE series END,bulletin_number=CASE WHEN local_path IS NULL THEN COALESCE(?,bulletin_number) ELSE bulletin_number END,publication_date=CASE WHEN local_path IS NULL THEN COALESCE(?,publication_date) ELSE publication_date END,year=CASE WHEN local_path IS NULL AND year_verified=0 THEN COALESCE(?,year) ELSE year END,detail_url=COALESCE(?,detail_url),pdf_url=COALESCE(?,pdf_url),description=COALESCE(NULLIF(?,''),description),last_seen=CURRENT_TIMESTAMP WHERE id=?",(item.get('title'),item.get('series'),item.get('bulletin_number'),item.get('publication_date'),item.get('year'),item.get('detail_url'),item.get('pdf_url'),item.get('description'),pid))
   else:
    cur=c.execute("INSERT INTO publications(source_id,external_id,title,series,bulletin_number,publication_date,year,detail_url,pdf_url,description) VALUES(?,?,?,?,?,?,?,?,?,?)",(source_id,ext,item.get('title'),item.get('series'),item.get('bulletin_number'),item.get('publication_date'),item.get('year'),item.get('detail_url'),item.get('pdf_url'),item.get('description'))); pid=cur.lastrowid
   c.execute('UPDATE publications SET listed_year=COALESCE(listed_year,?) WHERE id=?',(item.get('year'),pid))
   origin=item.get('detail_url') or item.get('pdf_url') or ext
   c.execute("INSERT OR IGNORE INTO origins(publication_id,source_url) VALUES(?,?)",(pid,origin))
   return pid
 def update_metadata(self,pid,metadata):
  fields=[k for k in ('title','series','year','bulletin_number','publication_date','year_verified','year_basis','year_evidence') if k in metadata]
  if fields:
   with self.connect() as c:
    c.execute('UPDATE publications SET '+','.join(k+'=?' for k in fields)+' WHERE id=?', [metadata[k] for k in fields]+[pid])
 def migrate_holds(self,control):
  from urllib.parse import urlsplit
  with self.connect() as c:
   for row in c.execute('SELECT id,pdf_url FROM publications WHERE interrupted=2').fetchall():
    host=urlsplit(row['pdf_url']).netloc.lower()
    control.event(host,'ACCESS_RESTRICTED','legacy_access_denied',hold=True)
    c.execute('UPDATE publications SET interrupted=1 WHERE id=?',(row['id'],))
 def checkpoint(self,pid):
  with self.connect() as c:
   c.execute("UPDATE publications SET interrupted=1 WHERE id=? AND local_path IS NULL",(pid,))
 def interrupted(self,url,min_year):
  with self.connect() as c:
   return [r[0] for r in c.execute("""SELECT p.id FROM publications p JOIN sources s ON s.id=p.source_id
    WHERE s.url=? AND p.interrupted=1 AND p.local_path IS NULL AND p.pdf_url IS NOT NULL
    AND (p.year IS NULL OR p.year>=?) ORDER BY p.id""",(url,min_year))]
 def scan_position(self,sid,scope):
  with self.connect() as c:
   row=c.execute('SELECT year,page FROM scan_progress WHERE source_id=? AND scope=?',(sid,scope)).fetchone()
   return tuple(row) if row else None
 def save_position(self,sid,scope,year=None,page=None):
  with self.connect() as c:
   if year is None:
    c.execute('DELETE FROM scan_progress WHERE source_id=? AND scope=?',(sid,scope))
   else:
    c.execute('INSERT OR REPLACE INTO scan_progress VALUES(?,?,?,?)',(sid,scope,year,page))
 def pending_downloads(self,limit,retry_errors=False,source_ids=None,min_year=2025):
  filters="p.pdf_url IS NOT NULL AND p.local_path IS NULL"
  filters += " AND (p.year>=? OR p.year IS NULL)"
  params=[min_year]
  filters += " AND p.status IN ('discovered','download_error','robots_blocked')" if retry_errors else " AND (p.status='discovered' OR (p.interrupted=1 AND p.status IN ('download_error','robots_blocked')))"
  if retry_errors:
   filters += " AND (p.interrupted=1 OR p.status='discovered' OR (SELECT COUNT(*) FROM events e WHERE e.publication_id=p.id AND e.event_type='status' AND e.id>(SELECT COALESCE(MAX(d.id),0) FROM events d WHERE d.publication_id=p.id AND d.event_type='download'))<3)"
  if source_ids:
   filters += " AND p.source_id IN (SELECT id FROM sources WHERE url IN ("+','.join('?' for _ in source_ids)+"))"
   params.extend(source_ids)
  params.append(limit)
  with self.connect() as c:
   return [dict(x) for x in c.execute("SELECT p.* FROM publications p WHERE "+filters+" ORDER BY p.interrupted DESC,CASE WHEN p.series IN ('II','III') THEN 0 ELSE 1 END,p.year DESC,p.id LIMIT ?",params)]
 def publication_with_local_by_pdf_url(self,pdf_url):
  with self.connect() as c:
   row=c.execute("SELECT id,local_path,sha256 FROM publications WHERE pdf_url=? AND local_path IS NOT NULL ORDER BY id LIMIT 1",(pdf_url,)).fetchone()
   return dict(row) if row else None
 def publication_with_local_by_sha(self,sha256,pid=None):
  with self.connect() as c:
   if pid is None:
    row=c.execute("SELECT id,local_path FROM publications WHERE sha256=? AND local_path IS NOT NULL ORDER BY id LIMIT 1",(sha256,)).fetchone()
   else:
    row=c.execute("SELECT id,local_path FROM publications WHERE sha256=? AND id<>? AND local_path IS NOT NULL ORDER BY id LIMIT 1",(sha256,pid)).fetchone()
   return dict(row) if row else None
 def set_download(self,pid,path,digest,*,status='downloaded',duplicate_of=None):
  with self.connect() as c:
   c.execute("UPDATE publications SET interrupted=0,local_path=?,sha256=?,status=? WHERE id=?",(str(path),digest,status,pid))
   c.execute("INSERT INTO events(publication_id,event_type,details) VALUES(?,?,?)",(pid,'download',json.dumps({'path':str(path),'sha256':digest,'duplicate_of':duplicate_of}, ensure_ascii=False)))
 def mark_status(self,pid,status,details=None):
  with self.connect() as c:
   c.execute("UPDATE publications SET interrupted=0,status=? WHERE id=?",(status,pid))
   c.execute("INSERT INTO events(publication_id,event_type,details) VALUES(?,?,?)",(pid,'status',json.dumps(details or {'status':status}, ensure_ascii=False)))
 def set_series(self,pid,series):
  with self.connect() as c:
   c.execute("UPDATE publications SET series=? WHERE id=?",(series,pid))
 def pending_extract(self,limit,retry_ocr=False):
  condition = "(text_path IS NULL OR status='needs_ocr')" if retry_ocr else "text_path IS NULL"
  with self.connect() as c:
   return [dict(x) for x in c.execute("SELECT * FROM publications WHERE local_path IS NOT NULL AND "+condition+" AND status<>'out_of_scope' ORDER BY year DESC,id LIMIT ?",(limit,))]
 def set_text(self,pid,path,text,instruments):
  with self.connect() as c:
   c.execute("UPDATE publications SET text_path=?,status=CASE WHEN status IN ('duplicate_binary','duplicate_content','needs_year_review','out_of_scope') THEN status WHEN ? THEN 'needs_ocr' ELSE 'processed' END WHERE id=?",(str(path),text.startswith('[PDF sem'),pid))
   c.execute('DELETE FROM instruments WHERE publication_id=?',(pid,))
   for x in instruments:
    key=f"{x['kind'].lower()}:{str(x['number']).strip()}/{x['year']}"
    prior=c.execute("SELECT 1 FROM instruments WHERE identity_key=? AND publication_id<>? LIMIT 1",(key,pid)).fetchone()
    review='possible_duplicate' if prior else 'needs_review'
    c.execute("INSERT INTO instruments(publication_id,kind,number,year,matched_text,identity_key,review_status,page) VALUES(?,?,?,?,?,?,?,?)",(pid,x['kind'],str(x['number']),int(x['year']),x['matched'],key,review,x.get('page')))
   c.execute("INSERT INTO events(publication_id,event_type,details) VALUES(?,?,?)",(pid,'extract',json.dumps({'characters':len(text),'instruments':len(instruments)}, ensure_ascii=False)))
 def known(self,sid):
  with self.connect() as c: return {x[0] for x in c.execute("SELECT external_id FROM publications WHERE source_id=? AND pdf_url IS NOT NULL",(sid,))}
 def stats(self):
  with self.connect() as c:
   return {k:c.execute(q).fetchone()[0] for k,q in {'publications':'SELECT COUNT(*) FROM publications','downloaded':'SELECT COUNT(*) FROM publications WHERE local_path IS NOT NULL','processed':'SELECT COUNT(*) FROM publications WHERE text_path IS NOT NULL','duplicates':'SELECT COUNT(*) FROM publications WHERE status IN ("duplicate_binary","duplicate_content")','instruments':'SELECT COUNT(*) FROM instruments','sources':'SELECT COUNT(*) FROM sources'}.items()}
 def duplicate_candidates(self):
  with self.connect() as c: return [dict(x) for x in c.execute("SELECT i.identity_key, COUNT(DISTINCT i.publication_id) AS publications, GROUP_CONCAT(DISTINCT p.title) AS titles FROM instruments i JOIN publications p ON p.id=i.publication_id GROUP BY i.identity_key HAVING COUNT(DISTINCT i.publication_id)>1 ORDER BY publications DESC")]
 def recent(self,n=20):
  with self.connect() as c: return [dict(x) for x in c.execute("SELECT title,series,bulletin_number,publication_date,status,detail_url,pdf_url,local_path,year FROM publications ORDER BY COALESCE(year,0) DESC,id DESC LIMIT ?",(n,))]
 def years_present(self):
  with self.connect() as c: return [r[0] for r in c.execute("SELECT DISTINCT year FROM publications WHERE year IS NOT NULL ORDER BY year DESC")]
