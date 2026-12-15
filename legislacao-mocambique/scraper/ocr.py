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
