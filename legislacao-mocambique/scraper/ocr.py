"""Instalação verificável do modelo oficial, sem executável Tesseract externo."""
from pathlib import Path
from .utils import atomic_write,sha256_bytes

MODEL_URL='https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/por.traineddata'
MODEL_SHA256='c4932b937207a9514b7514d518b931a99938c02a28a5a5a553f8599ed58b7deb'


def install_model(folder,client):
    path=Path(folder)/'por.traineddata'
    if path.is_file() and sha256_bytes(path.read_bytes())==MODEL_SHA256:
        return path
    data,_=client.download(MODEL_URL,max_bytes=5*1024*1024)
    if sha256_bytes(data)!=MODEL_SHA256:
        raise ValueError('Modelo OCR não corresponde ao SHA-256 esperado')
    atomic_write(path,data)
    return path

def extract_pages(path):
    """Lê páginas digitalizadas sem modificar o original. Guarda a primeira ocorrência."""
    import os
    import pymupdf as fitz
    from .utils import classify_instruments
    folder = Path(os.getenv('TESSDATA_PREFIX',str(Path(__file__).resolve().parents[1]/'data/models/tessdata')))
    enabled = os.getenv('PDF_TEXT_OCR','1')=='1' and (folder/'por.traineddata').is_file()
    pages, found, missing = [], {}, []
    with fitz.open(path) as doc:
        for number,page in enumerate(doc,1):
            text = page.get_text()
            if len(text.strip())<30 and page.get_images():
                if enabled:
                    try:
                        dpi = min(200,int(72*(12000000/max(1,page.rect.get_area()))**.5))
                        if dpi>=72:
                            layer=page.get_textpage_ocr(language='por',dpi=dpi,full=True,tessdata=str(folder))
                            candidate=page.get_text(textpage=layer)
                            if len(candidate.strip())>len(text.strip()):
                                text=candidate
                    except (RuntimeError,ValueError):
                        pass
                if len(text.strip())<30:
                    missing.append(str(number))
            pages.append(text)
            for entry in classify_instruments(text):
                key=(entry['kind'],entry['number'],entry['year'])
                found.setdefault(key,dict(entry,page=number))
    joined='\n'.join(pages)
    if missing or not joined.strip():
        joined='[PDF sem texto suficiente nas páginas '+(', '.join(missing) or 'todas')+']\n'+joined
    return joined,list(found.values())
