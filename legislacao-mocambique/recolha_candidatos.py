"""Importa URLs públicas descobertas na investigação para a fila existente."""
import argparse
import json
from urllib.parse import urlsplit
from pathlib import Path
from main import make_pipeline, BASE
from scraper.privacy import configure_logs
from scraper.report import build_report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('--extract', action='store_true')
    args = parser.parse_args()
    rows = json.loads(args.manifest.read_text())
    configure_logs(BASE)
    pipe = make_pipeline()
    sources = set()
    try:
        for row in rows:
            url = row['url']
            parts = urlsplit(url)
            if parts.scheme != 'https' or not parts.hostname or parts.username:
                raise ValueError('URL inválido')
            source = f'https://{parts.netloc}/'
            with pipe.db.connect() as conn:
                existing = conn.execute('SELECT source_id FROM publications WHERE pdf_url=? LIMIT 1', (url,)).fetchone()
                if existing:
                    source = conn.execute('SELECT url FROM sources WHERE id=?', (existing[0],)).fetchone()[0]
            sid = pipe.db.source_id(source, parts.hostname, 'generic') if not existing else existing[0]
            if not existing:
                pipe.db.upsert_publication(sid, dict(external_id='pdf:'+url, title=row.get('title'),
                    pdf_url=url, detail_url=url, description=row.get('origin'), year=None))
            sources.add(source)
        print('Registos recolhidos', pipe.download_pending(args.limit, source_ids=sorted(sources), batch_size=2, skip_paused=True), flush=True)
        if args.extract:
            print('Extraídos', pipe.extract_pending(args.limit), flush=True)
        print('Relatório', build_report(pipe.db, BASE), flush=True)
    finally:
        pipe.client.close()


if __name__ == '__main__':
    main()
