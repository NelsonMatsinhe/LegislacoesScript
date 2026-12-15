"""Protecção dos registos e dos artefactos de execução."""
import logging
import os
import re
from logging.handlers import RotatingFileHandler
from urllib.parse import urlsplit


def redact(value):
    def domain(m):
        try:
            return urlsplit(m[0]).hostname or '[URL]'
        except ValueError:
            return '[URL]'
    text = re.sub(r'https?://[^\s]+', domain, str(value), flags=re.I)
    text = re.sub(r'(?i)\b(?:[\w.-]*(?:token|password|passwd|secret|cookie|authorization|api[_-]?key|sessionid|senha)|bearer)\b[\'"]?\s*[:= ]\s*.*', '[reservado]', text)
    text = re.sub(r'\S+@\S+', '[email]', text)
    text = re.sub(r'/(?:home|Users)/[^/\s]+(?:/\S*)?', '[ficheiro]', text)
    return text


class SafeFormatter(logging.Formatter):
    def format(self, record):
        return redact(super().format(record))


def configure_logs(base):
    os.umask(0o077)
    folder = base/'logs'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    file = RotatingFileHandler(folder/'recolha.log', maxBytes=5*1024**2,
                               backupCount=5, encoding='utf-8')
    fmt = SafeFormatter('%(asctime)s %(levelname)s %(name)s %(message)s')
    console = logging.StreamHandler()
    for handler in (file, console):
        handler.setFormatter(fmt)
    logging.basicConfig(level=os.getenv('LOG_LEVEL','INFO').upper(),
                        handlers=[file, console], force=True)
    logging.getLogger('urllib3').setLevel(logging.WARNING)
