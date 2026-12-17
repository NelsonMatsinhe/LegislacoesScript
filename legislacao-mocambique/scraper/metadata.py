"""Verifica a data impressa no cabeçalho, com OCR limitado às primeiras páginas."""
import os
import re
import unicodedata
from datetime import date
from pathlib import Path
import pymupdf as fitz
from .utils import norm, safe_year

MONTHS = 'janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro'.split()
DATE = re.compile(r'\b(\d{1,2})\s+de\s+('+'|'.join(MONTHS)+r')\s+(?:de\s+)?((?:19|20)\d{2})\b')
ISSUE_DATE = re.compile(r'\b(\d{1,2})\s+(?:de\s+)?('+'|'.join(MONTHS)+r'|mai)\s+(?:de\s+)?((?:19|20)\d{2})\b')
NUMERIC_DATE = re.compile(r'\b(\d{1,2})[./-](\d{1,2})[./-]((?:19|20)\d{2})\b')
SERIES = re.compile(r'\b(I{1,3})\s+SERIE\b|\bSERIE\s+(I{1,3})\b')
INSTRUMENT = re.compile(r'^\s*(?:lei|decreto(?: lei| presidencial)?|diploma ministerial|resolucao|circular|aviso|despacho|directiva)\s*(?:n[.º°o\s]*|numero\s*)?\d+(?:\s*/\s*[a-z]+)*\s*/\s*((?:19|20)\d{2})\b', re.I)


def header_metadata(text, *, bulletin=False):
    """Não usa datas de revogações ou diplomas citados no corpo."""
    cleaned = norm(text)
    upper = text.upper().replace('É', 'E')
    upper = re.sub(r'[_­—–-]+', ' ', upper)
    # O OCR confunde os algarismos romanos com 'l' na linha do boletim.
    upper = re.sub(r'\b[IL1|]{1,3}(?=\s+SERIE\s+N[UÚ]MERO\s+\d+\b)',
                   lambda m: 'I' * len(m[0]), upper)
    series = SERIES.search(upper)
    number = re.search(r'\b(?:N[UÚ]MERO|N[.º°O\s]+)\s*[:.]?\s*(\d+)', upper)
    is_br = bulletin or bool(re.search(r'BOLETIM\s+DA\s+REPUBLICA', cleaned, re.I)) or bool(series and number)
    result = {}
    if series and is_br:
        result['series'] = series[1] or series[2]
    if number and is_br:
        result['bulletin_number'] = number[1]
    # Excluir referências: só aceitar linhas que representam uma data de emissão.
    lines=[]
    # Em excertos, a primeira linha pode conter apenas a data e a página.
    # As referências dentro do artigo seguinte não são datas da edição.
    first = text.strip().splitlines()[0] if text.strip() else ''
    # A linha superior com dia da semana identifica a emissão. Não misturar
    # com datas de despachos que já aparecem nas colunas inferiores da capa.
    first_plain = norm(first)
    if is_br and re.match(r'^(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)\b', first_plain):
        stamps = list(ISSUE_DATE.finditer(first_plain))
        if len(stamps) == 1:
            match = stamps[0]
            month = 'maio' if match[2] == 'mai' else match[2]
            try:
                issued = date(int(match[3]), MONTHS.index(month)+1, int(match[1]))
            except ValueError:
                pass
            else:
                result.update(year=issued.year, publication_date=issued.isoformat(), year_evidence=match.group())
                return result
    stamp = re.fullmatch(r'(.+?)\s{2,}(\d{1,6})', first.strip())
    if stamp and DATE.fullmatch(norm(stamp[1])) and re.search(r'(?im)^\s*artigo\s+\d+', text):
        text = stamp[1]
    for line in text.splitlines():
        plain=norm(line)
        if re.search(r'\b(?:revoga|aprovad[oa]|alterad[oa]|artigo|lei|decreto|diploma|aviso|resolucao)\b',plain):
            continue
        lines.append(line)
    text='\n'.join(lines)
    cleaned=norm(text)
    dates = []
    for match in DATE.finditer(cleaned):
        try:
            dates.append((date(int(match[3]), MONTHS.index(match[2])+1, int(match[1])), match.group()))
        except ValueError:
            pass
    for match in NUMERIC_DATE.finditer(text):
        try:
            dates.append((date(int(match[3]), int(match[2]), int(match[1])), match.group()))
        except ValueError:
            pass
    if dates:
        distinct_dates = {d for d, _ in dates}
        if len(distinct_dates) == 1:
            d, evidence = dates[0]
            result.update(year=d.year, publication_date=d.isoformat(), year_evidence=evidence)
        else:
            result['year_evidence'] = 'Datas contraditórias no cabeçalho: ' + ', '.join(e for _,e in dates)
    return result


def _ocr_header(page, tessdata, fraction=.27, dpi=240):
    # Só a faixa superior: não deixar citações do corpo alterar o ano do boletim.
    clip = fitz.Rect(0, 0, page.rect.width, page.rect.height * fraction)
    pix = page.get_pixmap(clip=clip, dpi=dpi)
    data=pix.pdfocr_tobytes(language='por',tessdata=str(tessdata))
    with fitz.open(stream=data,filetype='pdf') as cropped:
        return cropped[0].get_text('text',sort=True)


def pdf_metadata(source, ocr=None):
    if isinstance(source, (bytes,bytearray)) and b'%PDF-' not in source[:1024]:
        raise ValueError('Resposta não é PDF')
    use_ocr = ocr if ocr is not None else os.getenv('PDF_HEADER_OCR','1').lower() not in {'0','false','no'}
    tessdata = Path(os.getenv('TESSDATA_PREFIX',str(Path(__file__).resolve().parent.parent/'data/models/tessdata')))
    result = {'year':None, 'publication_date':None, 'year_verified':0, 'year_basis':'unverified', 'year_evidence':''}
    with (fitz.open(stream=source, filetype='pdf') if isinstance(source,(bytes,bytearray)) else fitz.open(source)) as doc:
        if not doc.is_pdf:
            raise ValueError('Ficheiro não é PDF')
        if not doc.page_count or doc.is_encrypted:
            raise ValueError('PDF vazio ou protegido')
        for i in range(min(2,len(doc))):
            page = doc[i]
            clip = fitz.Rect(0,0,page.rect.width,page.rect.height*.27)
            header = page.get_text('text',clip=clip,sort=True)
            native = header_metadata(header)
            if i and not native.get('series'):
                native={}
            # OCR lê inclusive datas que estão numa imagem por cima da camada de texto.
            detected = native
            if use_ocr and not native.get('year') and (tessdata/'por.traineddata').is_file():
                try:
                    ocr_text = _ocr_header(page,tessdata)
                    detected = header_metadata(ocr_text)
                    if i and not detected.get('series'): detected={}
                    basis = 'ocr_header'
                except Exception as exc:
                    result['year_evidence'] = 'Falha OCR: '+str(exc)[:200]
                    detected, basis = native, 'text_header'
            else:
                basis = 'text_header'
            if detected.get('year'):
                result.update(detected,year_verified=1,year_basis=basis,year_evidence=f'página {i+1}: '+detected['year_evidence'])
                return result
            result.update({k:v for k,v in detected.items() if k in ('series','bulletin_number')})
        # Para diplomas avulsos aceita somente a identificação do próprio acto no topo.
        # Nunca usa a data de criação do ficheiro, a pasta de upload ou anos soltos.
        page=doc[0]
        top=page.get_text('text',clip=fitz.Rect(0,0,page.rect.width,page.rect.height*.5),sort=True)
        if use_ocr and len(norm(top)) < 80 and (tessdata/'por.traineddata').is_file():
            try: top=_ocr_header(page,tessdata,fraction=.5)
            except Exception: pass
        for line in top.splitlines():
            if re.search(r'\b(?:revoga|aprovad[oa]|alterad[oa]|nos termos|ao abrigo)\b',norm(line)):
                break
            match=INSTRUMENT.search(unicodedata.normalize('NFKD',line).encode('ascii','ignore').decode())
            # O OCR pode perder o número (0/O, I/1); um ano único após a barra no título continua inequívoco.
            if not match and len(re.findall(r'(?:19|20)\d{2}',line))==1:
                plain=unicodedata.normalize('NFKD',line).encode('ascii','ignore').decode()
                match=re.search(r'^\s*(?:lei|decreto|diploma|resolucao|circular|aviso|despacho|directiva)\b.{0,160}/\s*((?:19|20)\d{2})\s*(?:,|$)',plain,re.I)
            if match and len(line.strip()) < 240:
                result.update(year=safe_year(match[1]),year_verified=1,year_basis='instrument_header',year_evidence='página 1: '+line.strip()[:300])
                break
    return result


def classification_metadata(source, ocr=True, previous=None):
    """Complementa os dados confirmados usando a primeira página e cabeçalhos do Boletim."""
    result = {k: v for k, v in (previous or {}).items() if k != 'classification_warning'}
    if result.get('series') == 'SEM_SERIE':
        result.pop('series')
    tessdata = Path(os.getenv('TESSDATA_PREFIX', str(Path(__file__).resolve().parent.parent/'data/models/tessdata')))
    use_ocr = ocr and (tessdata/'por.traineddata').is_file()

    def collect(header, index, basis):
        parsed = header_metadata(header)
        normalized = unicodedata.normalize('NFKD', header).encode('ascii', 'ignore').decode().upper()
        match = SERIES.search(normalized)
        if match and (index == 0 or parsed.get('bulletin_number') or parsed.get('series')):
            parsed['series'] = match[1] or match[2]
        conflict = any(result.get(k) and parsed.get(k) and result[k] != parsed[k]
                       for k in ('series', 'bulletin_number'))
        if conflict:
            return
        for field in ('series', 'bulletin_number'):
            if parsed.get(field):
                result.setdefault(field, parsed[field])
        # Em páginas seguintes exige identificação da mesma edição ou cabeçalho completo.
        if not result.get('publication_date') and parsed.get('publication_date') and (
            index == 0 or (parsed.get('series') and parsed.get('bulletin_number'))
        ):
            result.update(year=parsed['year'], publication_date=parsed['publication_date'],
                          year_verified=1, year_basis=basis,
                          year_evidence=f"página {index+1}: {parsed['year_evidence']}")

    def complete():
        return result.get('series') and result.get('publication_date') and result.get('bulletin_number')

    with (fitz.open(stream=source, filetype='pdf') if isinstance(source, bytes) else fitz.open(source)) as doc:
        if not doc.is_pdf or not doc.page_count or doc.is_encrypted:
            raise ValueError('PDF inválido ou protegido')
        for index in range(min(3, len(doc))):
            page = doc[index]
            clip = fitz.Rect(0, 0, page.rect.width, page.rect.height * .27)
            collect(page.get_text('text', clip=clip, sort=True), index, 'text_header')
            if complete():
                break
        if use_ocr and not complete():
            for index in range(min(2, len(doc)) if previous is None else 1):
                try:
                    collect(_ocr_header(doc[index], tessdata, fraction=.19, dpi=300), index, 'ocr_header')
                except Exception as exc:
                    result['classification_warning'] = str(exc)[:300]
                if complete():
                    break
            if result.get('publication_date') and not complete():
                try:
                    line = _ocr_header(doc[0], tessdata, fraction=.11, dpi=300)
                    candidate = header_metadata(line)
                    if candidate.get('publication_date') == result['publication_date'] and candidate.get('bulletin_number'):
                        collect(line, 0, 'ocr_header')
                except Exception as exc:
                    result['classification_warning'] = str(exc)[:300]
    result.setdefault('series', 'SEM_SERIE')
    return result


def cache_classification(task):
    """Processo independente: não altera PDFs nem o catálogo."""
    source,cache,ocr,previous=task
    from .utils import atomic_write
    import json
    result=classification_metadata(source,ocr=ocr,previous=previous)
    atomic_write(cache,json.dumps(result,ensure_ascii=False).encode())
    return cache
