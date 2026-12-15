import argparse, time, logging, os, json
from datetime import date
from pathlib import Path
from dotenv import load_dotenv
from scraper.db import Database
from scraper.pipeline import Pipeline
from scraper.sources.inm import INMSource
from scraper.sources.bancomoc import BMSource
from scraper.sources.generic import GenericSource
from scraper.sources.at import ATSource
from scraper.sources.wordpress import WordPressSource
from scraper.sources.mozlex import MozlexSource
from scraper.http import Client
from scraper.report import build_report
from scraper.utils import ensure_dirs, safe_year

load_dotenv()
BASE = Path(os.getenv("BASE_DIR", "./data")).resolve()
YEAR = safe_year(os.getenv("APP_YEAR"), date.today().year)
ADAPTERS = {"inm": INMSource, "bancomoc": BMSource, "at": ATSource, "mozlex": MozlexSource}

def load_config():
    return json.loads((Path(__file__).parent/"config"/"sources.json").read_text(encoding="utf-8"))

def active_sources(client=None, only=None, include_manual=False):
    cfg=load_config()
    client=client or Client()
    out=[]
    only=set([o.strip() for o in (only or []) if o.strip()])
    for x in cfg.get("sources", []):
        if only and x.get('id') not in only:
            continue
        if not x.get("enabled") and not (only and x.get('id') in only):
            continue
        kind=x.get("kind")
        if kind in ADAPTERS:
            adapter=ADAPTERS[kind](client)
            adapter.url=x["url"]
            out.append(adapter)
        elif kind == 'wordpress':
            out.append(WordPressSource(client,name=x['name'],url=x['url'],config=x))
        elif kind == 'generic':
            out.append(GenericSource(client, name=x.get('name') or x.get('id'), url=x['url'], config=x))
        elif kind == 'manual' and include_manual and only and x.get('id') in only:
            # manual sources are not auto-scraped; only listed/diagnosed explicitly
            pass
    return out

ensure_dirs(BASE)
logging.basicConfig(level=os.getenv('LOG_LEVEL','INFO').upper(), format="%(asctime)s %(levelname)s %(message)s", handlers=[logging.FileHandler(BASE/"logs"/"app.log", encoding="utf-8"), logging.StreamHandler()])
log=logging.getLogger("legislacao")

def make_pipeline():
    db=Database(BASE/"database"/"legislacao.sqlite3")
    return Pipeline(db, BASE)

def years_for_scan(args_year):
    now=date.today()
    y=safe_year(args_year, now.year)
    # For current-year monitoring around the turn of year, include previous year briefly.
    if y < 2025: raise ValueError("A recolha começa em 2025")
    if y == now.year and now.month <= 1:
        return [y for y in [now.year-1,now.year] if y>=2025]
    return [y]

def main():
    p=argparse.ArgumentParser(description="Recolha e monitoria de legislacao mocambicana")
    sub=p.add_subparsers(dest="cmd", required=True)
    s=sub.add_parser("scan"); s.add_argument("--all-years",action="store_true"); s.add_argument("--year",type=int,default=YEAR); s.add_argument("--years",help="Lista separada por virgulas, ex: 2025,2026"); s.add_argument("--pages",type=int,default=30); s.add_argument("--series",choices=["I","II","III"]); s.add_argument("--source",help="ID(s) de fonte separados por virgula (de config/sources.json)")
    d=sub.add_parser("download"); d.add_argument("--limit",type=int,default=500); d.add_argument("--retry-errors",action="store_true"); d.add_argument("--source")
    e=sub.add_parser("extract"); e.add_argument("--limit",type=int,default=500)
    sub.add_parser("report"); sub.add_parser("sources")
    o=sub.add_parser("organize"); o.add_argument("--apply", action="store_true", help="Mover ficheiros para pastas da serie detectada")
    pr=sub.add_parser("probe"); pr.add_argument("--output",default="portais.json"); pr.add_argument("--source", help="ID(s) de fonte separados por virgula")
    g=sub.add_parser("diagnose"); g.add_argument("url")
    i=sub.add_parser("import-pdf"); i.add_argument("folder"); i.add_argument("--year",type=int,default=None)
    a=sub.add_parser("add-source"); a.add_argument("--name",required=True); a.add_argument("--url",required=True); a.add_argument("--kind",default="generic")
    m=sub.add_parser("monitor"); m.add_argument("--interval",type=int,default=3600); m.add_argument("--pages",type=int,default=8); m.add_argument("--once",action="store_true"); m.add_argument("--source",help="ID(s) de fonte separados por virgula")
    sub.add_parser("setup-ocr",help="Instalar modelo OCR português para verificar cabeçalhos")
    verify=sub.add_parser("verify",help="Verificar existência, SHA-256 e validade dos PDFs"); verify.add_argument("--repair",action="store_true")
    run=sub.add_parser("run",help="Descobrir, descarregar, extrair e gerar catálogo")
    run.add_argument("--source"); run.add_argument("--pages",type=int,default=5)
    run.add_argument("--limit",type=int,default=100); run.add_argument("--year",type=int,default=YEAR)
    run.add_argument("--all-years",action="store_true"); run.add_argument("--retry-errors",action="store_true")
    d.add_argument("--defer-ocr",action="store_true",help="Descarregar primeiro; OCR posterior com organize")
    run.add_argument("--defer-ocr",action="store_true")
    o.add_argument("--incomplete-only",action="store_true",help="Rever somente PDFs sem mês ou série")
    o.add_argument("--ocr-workers",type=int,default=1,choices=range(1,5),help="Processos de leitura de cabeçalhos (1 a 4)")
    args=p.parse_args(); pipe=make_pipeline()
    if hasattr(args,'pages') and args.pages < 1: p.error('--pages deve ser positivo')
    if hasattr(args,'limit') and args.limit < 1: p.error('--limit deve ser positivo')
    if getattr(args,'source',None):
        args.source=','.join(x.strip() for x in args.source.split(',') if x.strip())
        configured={x['id'] for x in load_config()['sources']}
        unknown=set(args.source.split(','))-configured
        if unknown: p.error('Fontes desconhecidas: '+','.join(sorted(unknown)))

    if getattr(args,"year",None) and args.year < pipe.min_year: p.error(f"O ano mínimo é {pipe.min_year}")

    if args.cmd=="scan":
        if args.all_years:
            years=[None]
        elif args.years:
            try: years=[int(x) for x in args.years.split(',') if x.strip()]
            except ValueError: p.error('--years deve conter anos separados por vírgulas')
            if any(y<pipe.min_year for y in years): p.error(f'O ano mínimo é {pipe.min_year}')
        else:
            years=years_for_scan(args.year)
        only=[x.strip() for x in (args.source or '').split(',') if x.strip()]
        for src in active_sources(pipe.client, only=only):
            total=0
            for y in years:
                try:
                    total += pipe.scan(src,y,args.pages,args.series)
                except Exception:
                    log.exception("Falha em %s ano=%s",src.name,y)
            log.info("%s: %s registos (%s)",src.name,total,",".join(map(str,years)))
    elif args.cmd=="import-pdf":
        log.info("Importados: %s",pipe.import_pdfs(args.folder,args.year))
    elif args.cmd=="diagnose":
        c=Client()
        if not c.can_fetch(args.url):
            print("ROBOTS: bloqueado para este User-Agent:", args.url)
            print("Dica: verifique robots.txt e termos do site; ajuste REQUEST_DELAY/USER_AGENT no .env se tiver permissão.")
            raise SystemExit(2)
        r=c.get(args.url); out=BASE/"debug"/"pagina.html"; out.write_bytes(r.content)
        print("HTTP",r.status_code,r.headers.get("Content-Type"),len(r.content),"bytes ->",out)
        for line in r.text.splitlines():
            ll=line.strip()
            if not ll: continue
            low=ll.lower()
            if "baixar" in low or ".pdf" in low or "boletim" in low or "legisla" in low:
                print(ll[:300])
    elif args.cmd=="probe":
        from scraper.diagnostics import probe_sources
        only=[x.strip() for x in (args.source or '').split(',') if x.strip()]
        sources=[x for x in load_config()['sources'] if not only or x['id'] in only]
        path=BASE/'reports'/Path(args.output).name
        results=probe_sources(sources, pipe.client, path)
        for result in results:
            print(json.dumps(result,ensure_ascii=False))
        print('Diagnóstico:',path)
    elif args.cmd=="download":
        only=[x.strip() for x in (args.source or '').split(',') if x.strip()]
        urls=[x['url'] for x in load_config()['sources'] if x['id'] in only] if only else None
        log.info("Downloads: %s",pipe.download_pending(args.limit,args.retry_errors,urls,args.defer_ocr))
    elif args.cmd=="run":
        only=[x.strip() for x in (args.source or '').split(',') if x.strip()]
        for src in active_sources(pipe.client,only):
            try:
                pipe.scan(src,None if args.all_years else args.year,args.pages)
            except Exception:
                log.exception('Falha na fonte %s',src.name)
        urls=[x['url'] for x in load_config()['sources'] if x['id'] in only] if only else None
        log.info('Downloads: %s',pipe.download_pending(args.limit,args.retry_errors,urls,args.defer_ocr))
        log.info('Extraídos: %s',pipe.extract_pending(args.limit))
        build_report(pipe.db,BASE)
    elif args.cmd=="extract":
        log.info("PDFs processados: %s",pipe.extract_pending(args.limit))
    elif args.cmd=="report":
        print(build_report(pipe.db,BASE))
    elif args.cmd=="sources":
        cfg=load_config()
        for x in cfg.get('sources',[]):
            print(f"{x.get('id')} | {x.get('name')} | {x.get('url')} | kind={x.get('kind')} enabled={x.get('enabled')} authority={x.get('authority')}")
    elif args.cmd=="organize":
        os.environ["OCR_WORKERS"]=str(args.ocr_workers)
        ids=None
        if args.incomplete_only:
            with pipe.db.connect() as c:
                ids=[r[0] for r in c.execute("""
                    SELECT id FROM publications WHERE local_path IS NOT NULL
                    AND (publication_date IS NULL OR series IS NULL OR series NOT IN ('I','II','III'))
                """)]
        changes=pipe.organize(args.apply,publication_ids=ids)
        for change in changes: print(json.dumps(change,ensure_ascii=False))
        print(f'registos={len(changes)} apply={args.apply}')
    elif args.cmd=="setup-ocr":
        from scraper.ocr import install_model
        print(install_model(BASE/"models"/"tessdata",pipe.client))
    elif args.cmd=="verify":
        issues=pipe.verify(args.repair)
        for issue in issues: print(json.dumps(issue,ensure_ascii=False))
        print(f'problemas={len(issues)} repair={args.repair}')
        if issues and not args.repair: raise SystemExit(1)
    elif args.cmd=="add-source":
        pipe.db.add_source(args.name,args.url,args.kind); print("Fonte registada. Configure um adaptador antes de activar a recolha.")
    elif args.cmd=="monitor":
        log.info("Monitor activo; intervalo=%ss once=%s",args.interval, bool(args.once))
        only=[x.strip() for x in (args.source or '').split(',') if x.strip()]
        while True:
            now=date.today()
            years=[now.year]
            if now.month<=1: years=[y for y in [now.year-1,now.year] if y>=pipe.min_year]
            for src in active_sources(pipe.client, only=only):
                for y in years:
                    try:
                        pipe.scan(src,y,args.pages)
                    except Exception:
                        log.exception("Falha em %s ano=%s",src.name,y)
            try:
                pipe.download_pending(100); pipe.extract_pending(100); build_report(pipe.db,BASE)
            except Exception:
                log.exception("Falha no ciclo de monitoria")
            if args.once: break
            time.sleep(max(60,args.interval))
if __name__=="__main__":
    main()
