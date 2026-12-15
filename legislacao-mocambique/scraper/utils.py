import re, hashlib, unicodedata
from pathlib import Path

def ensure_dirs(base):
    for p in ["database","raw","text","reports","logs","debug"]: (Path(base)/p).mkdir(parents=True,exist_ok=True)

def norm(s):
    s=unicodedata.normalize("NFKD",s or "").encode("ascii","ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+"," ",s).strip()

def slug(s): return re.sub(r"[^A-Za-z0-9._-]+","_",s or "documento")[:150].strip("._") or "documento"

def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()

def sha256_file(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    return h.hexdigest()

def safe_year(v, default=None):
    try:
        y=int(v)
        if 1900 <= y <= 2100: return y
    except Exception:
        pass
    return default

BR_SERIES_RE = re.compile(r'\b(I{1,3})\s*S[ÉE]RIE\b', re.I)
BR_MARK_RE = re.compile(r'BOLETIM\s+DA\s+REP[UÚ]BLICA|IMPRENSA\s+NACIONAL', re.I)

def detect_series_from_text(text, fallback=None):
    t = text or ''
    # Strong signal: "I SÉRIE" near top of a BR document
    t = re.sub(r'\bS[ÉE]RIE\s+(I{1,3})\b', r'\1 SERIE', t, flags=re.I)
    head = t[:8000]
    m = BR_SERIES_RE.search(head)
    if m and (BR_MARK_RE.search(head) or 'BOLETIM' in head.upper() or 'REPUBLICA' in head.upper().replace('Ú','U')):
        return m.group(1).upper()
    # Fallback: any match but only when BR markers exist
    m = BR_SERIES_RE.search(t)
    if m and BR_MARK_RE.search(t[:12000]):
        return m.group(1).upper()
    return fallback

def detect_series_from_pdf(source, fallback=None, max_pages=2):
    try:
        import pymupdf as fitz
    except Exception:
        import fitz
    doc = None
    try:
        if isinstance(source, (bytes, bytearray)):
            doc = fitz.open(stream=source, filetype='pdf')
        else:
            doc = fitz.open(str(source))
        text = '\n'.join(p.get_text('text') for p in doc[:max_pages])
        return detect_series_from_text(text, fallback=fallback)
    except Exception:
        return fallback
    finally:
        try:
            if doc: doc.close()
        except Exception:
            pass

def classify_instruments(text):
    import re
    patterns=[("Lei",r"(?<![-\w])(?<!Decreto )Lei\s+n[.ºo°]*\s*(\d+)\s*/\s*((?:19|20)\d{2})"),("Aviso",r"\bAviso\s+n[.ºo°]*\s*(\d+(?:\s*/\s*[A-Z]+)?)\s*/\s*((?:19|20)\d{2})"),("Decreto-Lei",r"\bDecreto[- ]Lei\s+n[.ºo°]*\s*(\d+)\s*/\s*((?:19|20)\d{2})"),("Decreto",r"\bDecreto\s+n[.ºo°]*\s*(\d+)\s*/\s*((?:19|20)\d{2})"),("Resolução",r"\bResolu[cç][aã]o\s+n[.ºo°]*\s*(\d+)\s*/\s*((?:19|20)\d{2})"),("Diploma Ministerial",r"\bDiploma\s+Ministerial\s+n[.ºo°]*\s*(\d+)\s*/\s*((?:19|20)\d{2})"),("Despacho",r"\bDespacho\s+n[.ºo°]*\s*(\d+)\s*/\s*((?:19|20)\d{2})"),("Circular",r"\bCircular\s+n[.ºo°]*\s*(\d+(?:\s*/\s*[A-Z]+)?)\s*/\s*((?:19|20)\d{2})")]
    found=[]; seen=set()
    for kind,pat in patterns:
        for m in re.finditer(pat,text or "",re.I):
            num=re.sub(r'\s+','',m.group(1).strip())
            key=(kind,num,m.group(2))
            if key not in seen: seen.add(key); found.append({"kind":kind,"number":num,"year":m.group(2),"matched":m.group(0)})
    return found


def pdf_metadata(source, ocr=None):
    from .metadata import pdf_metadata as inspect_pdf
    return inspect_pdf(source, ocr=ocr)


def series_folder(series):
    value = (series or '').strip().upper()
    return 'series-'+value.lower() if value in {'I','II','III'} else 'SEM_SERIE'


MONTH_NAMES=('janeiro','fevereiro','março','abril','maio','junho','julho','agosto','setembro','outubro','novembro','dezembro')


def archive_path(base, item, digest, area='raw'):
    from datetime import date
    year=safe_year(item.get('year'))
    month='SEM_MES'; date_label='data-desconhecida'
    try:
        published=date.fromisoformat(item.get('publication_date') or '')
        if published.year==year:
            month=f'{published.month:02d} '+MONTH_NAMES[published.month-1]
            date_label=published.strftime('%d-%m-%Y')
    except (ValueError,TypeError): pass
    series=series_folder(item.get('series'))
    number=str(item.get('bulletin_number') or '').strip()
    if series!='SEM_SERIE' and number.isdigit():
        name=f"br-series-{str(item['series']).strip().lower()}-{date_label}-n.º-{number}"
    else:
        title='-'.join(norm(item.get('title') or 'documento').split())[:100]
        name=f"documento-{date_label}-{title}"
    # O prefixo é legível; o hash diferencia suplementos, excertos e versões.
    name+='--'+digest[:12]
    return Path(base)/area/str(year or 'SEM_ANO')/month/series/(name+('.pdf' if area=='raw' else '.txt'))


def atomic_write(path, data):
    import os
    import tempfile
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.part', delete=False) as f:
            tmp = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp and tmp.exists():
            tmp.unlink()


def archive_operation(function):
    """Impede duas reorganizações simultâneas do mesmo arquivo (Linux)."""
    from functools import wraps
    @wraps(function)
    def wrapped(self,*args,**kwargs):
        import fcntl
        lock=self.base/'database'/'organize.lock'
        lock.parent.mkdir(parents=True,exist_ok=True)
        with lock.open('a') as handle:
            try: fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise RuntimeError('Outra reorganização deste arquivo está em curso; aguarde a conclusão.') from None
            try: return function(self,*args,**kwargs)
            finally: fcntl.flock(handle,fcntl.LOCK_UN)
    return wrapped
