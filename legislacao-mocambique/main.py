import argparse, time, logging, os, json
from urllib.parse import urlsplit
from scraper.privacy import configure_logs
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
from scraper.utils import ensure_dirs

load_dotenv()
BASE = Path(os.getenv("BASE_DIR", "./data")).resolve()
YEAR = None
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
        if not x.get('enabled'):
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

log=logging.getLogger("legislacao")

def make_pipeline():
    db=Database(BASE/"database"/"legislacao.sqlite3")
    pipe=Pipeline(db, BASE)
    for x in load_config()['sources']:
        host=urlsplit(x['url']).netloc.lower()
        if x.get('policy'):
            pipe.client.policies[host]=x['policy']
    return pipe

def years_for_scan(args_year):
    if args_year is None:
        return [None]
    if args_year < 2025:
        raise ValueError("A recolha começa em 2025")
    return [args_year]

def scan_unless_interrupted(pipe,src,year,pages):
    pending=pipe.db.interrupted(src.url,pipe.min_year)
    if pending:
        log.info('Pesquisa de %s adiada para retomar o documento %s',src.name,pending[0])
        return
    pipe.scan(src,year,pages)

def main():
    p=argparse.ArgumentParser(description="Recolha e monitoria de legislacao mocambicana")
    sub=p.add_subparsers(dest="cmd", required=True)
    s=sub.add_parser("scan"); s.add_argument("--all-years",action="store_true"); s.add_argument("--year",type=int,default=YEAR); s.add_argument("--years",help="Lista separada por virgulas, ex: 2025,2026"); s.add_argument("--pages",type=int,default=30); s.add_argument("--series",choices=["I","II","III"]); s.add_argument("--source",help="ID(s) de fonte separados por virgula (de config/sources.json)")
    d=sub.add_parser("download"); d.add_argument("--limit",type=int,default=500); d.add_argument("--retry-errors",action="store_true"); d.add_argument("--source")
    e=sub.add_parser("extract"); e.add_argument("--limit",type=int,default=500)
    e.add_argument('--retry-ocr',action='store_true',help='Rever também os documentos sem texto legível')
    sub.add_parser("report"); sub.add_parser("sources")
    o=sub.add_parser("organize"); o.add_argument("--apply", action="store_true", help="Mover ficheiros para pastas da serie detectada")
    pr=sub.add_parser("probe"); pr.add_argument("--output",default="portais.json"); pr.add_argument("--source", help="ID(s) de fonte separados por virgula")
    g=sub.add_parser("diagnose"); g.add_argument("url")
    i=sub.add_parser("import-pdf"); i.add_argument("folder"); i.add_argument("--year",type=int,default=None)
    inbox=sub.add_parser('inbox',help='Organizar PDFs da pasta de entrada manual')
    inbox.add_argument('--folder',type=Path,help='Pasta alternativa de entrada')
    inbox.add_argument('--watch',action='store_true',help='Continuar a verificar a pasta')
    inbox.add_argument('--interval',type=int,default=30)
    inbox.add_argument('--retry-review',action='store_true',help='Rever novamente PDFs já recebidos')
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
    for command in (d, run, m):
        command.add_argument('--batch-size', type=int, default=5, help='Máximo de documentos por turno de cada portal')
        command.add_argument('--wait-seconds', type=int, default=0, help='Espera total por ciclo quando todas as origens estão em pausa')
        command.add_argument('--skip-paused', action='store_true', help='Ignorar origens em pausa neste ciclo, sem as reactivar')
        command.add_argument('--exclude-source', help='ID(s) de fonte a ignorar neste ciclo, separados por vírgula')
    m.add_argument('--limit',type=int,default=100)
    m.add_argument('--retry-errors',action='store_true')
    sub.add_parser('health',help='Consultar estado local sem pedidos de rede')
    resume=sub.add_parser('resume',help='Reactivar uma origem após autorização')
    resume.add_argument('--source',required=True)
    resume.add_argument('--authorized',action='store_true',required=True)
    args=p.parse_args()
    if 'TESSDATA_PREFIX' not in os.environ and (BASE/'models/tessdata/por.traineddata').is_file():
        os.environ['TESSDATA_PREFIX']=str(BASE/'models/tessdata')
    configure_logs(BASE)
    ensure_dirs(BASE)
    pipe=make_pipeline()
    if getattr(args,'batch_size',1)<1 or getattr(args,'wait_seconds',0)<0:
        p.error('--batch-size deve ser positivo e --wait-seconds não pode ser negativo')
    if hasattr(args,'pages') and args.pages < 1: p.error('--pages deve ser positivo')
    if hasattr(args,'limit') and args.limit < 1: p.error('--limit deve ser positivo')
    if getattr(args,'source',None):
        args.source=','.join(x.strip() for x in args.source.split(',') if x.strip())
        configured={x['id'] for x in load_config()['sources']}
        unknown=set(args.source.split(','))-configured
        if unknown: p.error('Fontes desconhecidas: '+','.join(sorted(unknown)))
    excluded=set()
    if getattr(args,'exclude_source',None):
        args.exclude_source=','.join(x.strip() for x in args.exclude_source.split(',') if x.strip())
        configured={x['id'] for x in load_config()['sources']}
        unknown=set(args.exclude_source.split(','))-configured
        if unknown: p.error('Fontes excluídas desconhecidas: '+','.join(sorted(unknown)))
        excluded=set(args.exclude_source.split(','))

    if getattr(args,"year",None) is not None and args.year < pipe.min_year: p.error(f"O ano mínimo é {pipe.min_year}")

    if args.cmd in ('run','monitor','scan','download','probe'):
        only=[x.strip() for x in (args.source or '').split(',') if x.strip() and x.strip() not in excluded]
        enabled=[x for x in load_config()['sources'] if x.get('enabled') and x['kind']!='manual'
                 and (not only or x['id'] in only) and x['id'] not in excluded]
        if args.source and not only: p.error('Todas as fontes seleccionadas foram excluídas')
        only=[x['id'] for x in enabled]
        if not enabled: p.error('Nenhuma fonte automática activa seleccionada')
        urls=[x['url'] for x in enabled]
        priorities={}
        for x in enabled:
            try: priority=int(x.get('priority',100))
            except (TypeError,ValueError): priority=100
            priorities[urlsplit(x['url']).netloc.lower()]=priority
    if args.cmd in ('health','resume'):
        selected=[x for x in load_config()['sources'] if args.cmd=='health' or x['id']==args.source]
        if not selected: p.error('Indique uma única fonte')
        for x in selected:
            host=urlsplit(x['url']).netloc.lower()
            if args.cmd=='resume':
                print(host, 'reactivado' if pipe.client.control.resume(host) else 'sem suspensão manual')
            else:
                state=pipe.client.control.status(host)
                state['retomar_ids']=pipe.db.interrupted(x['url'],pipe.min_year)
                if not x.get('enabled'): state['state']='DISABLED'
                print(json.dumps(dict(id=x['id'],**state),ensure_ascii=False))
        return

    if args.cmd=="scan":
        if args.all_years:
            years=[None]
        elif args.years:
            try: years=[int(x) for x in args.years.split(',') if x.strip()]
            except ValueError: p.error('--years deve conter anos separados por vírgulas')
            if any(y<pipe.min_year for y in years): p.error(f'O ano mínimo é {pipe.min_year}')
        else:
            years=years_for_scan(args.year)
        for src in active_sources(pipe.client, only=only):
            total=0
            completed=False
            for y in years:
                try:
                    total += pipe.scan(src,y,args.pages,args.series)
                    completed=True
                except Exception:
                    log.exception("Falha em %s ano=%s",src.name,y)
            if not completed: continue
            log.info("%s: %s registos (%s)",src.name,total,",".join(map(str,years)))
    elif args.cmd=='inbox':
        from scraper.inbox import Inbox
        try:
            while True:
                results=Inbox(pipe).collect(args.folder,args.retry_review)
                for result in results: print(json.dumps(result,ensure_ascii=False),flush=True)
                build_report(pipe.db,BASE)
                if not args.watch: break
                time.sleep(max(10,args.interval))
        except KeyboardInterrupt:
            print('Entrada manual interrompida. Progresso guardado.')
        finally:
            pipe.client.close()
    elif args.cmd=="import-pdf":
        log.info("Importados: %s",pipe.import_pdfs(args.folder,args.year))
    elif args.cmd=="diagnose":
        c=pipe.client
        r=c.get(args.url)
        print("HTTP",r.status_code,r.headers.get("Content-Type"),len(r.content),"bytes")
    elif args.cmd=="probe":
        from scraper.diagnostics import probe_sources
        sources=enabled
        path=BASE/'reports'/Path(args.output).name
        results=probe_sources(sources, pipe.client, path)
        for result in results:
            print(json.dumps(result,ensure_ascii=False))
        print('Diagnóstico:',path)
    elif args.cmd=="download":
        log.info("Downloads: %s",pipe.download_pending(args.limit,args.retry_errors,urls,args.defer_ocr,
                                                       args.batch_size,args.wait_seconds,args.skip_paused,
                                                       priorities=priorities))
    elif args.cmd=="run":
        for src in active_sources(pipe.client,only):
            try:
                scan_unless_interrupted(pipe,src,None if args.all_years else args.year,args.pages)
            except Exception:
                log.exception('Falha na fonte %s',src.name)
        log.info('Downloads: %s',pipe.download_pending(args.limit,args.retry_errors,urls,args.defer_ocr,
                                                       args.batch_size,args.wait_seconds,args.skip_paused,
                                                       priorities=priorities))
        log.info('Extraídos: %s',pipe.extract_pending(args.limit))
        build_report(pipe.db,BASE)
    elif args.cmd=="extract":
        log.info("PDFs processados: %s",pipe.extract_pending(args.limit,args.retry_ocr))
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
        while True:
            years=[None]
            for src in active_sources(pipe.client, only=only):
                for y in years:
                    try:
                        scan_unless_interrupted(pipe,src,y,args.pages)
                    except Exception:
                        log.exception("Falha em %s ano=%s",src.name,y)
            try:
                pipe.download_pending(args.limit,args.retry_errors,urls,
                                      batch_size=args.batch_size,wait_seconds=args.wait_seconds,
                                      skip_paused=args.skip_paused,priorities=priorities)
                pipe.extract_pending(args.limit)
                build_report(pipe.db,BASE)
            except Exception:
                log.exception("Falha no ciclo de monitoria")
            pipe.client.close()
            if args.once: break
            time.sleep(max(60,args.interval))
if __name__=="__main__":
    main()
