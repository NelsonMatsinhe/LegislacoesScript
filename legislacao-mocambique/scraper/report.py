from datetime import datetime
from pathlib import Path

def build_report(db,base):
 import csv,os
 from .utils import safe_year
 min_year=max(2025,safe_year(os.getenv("MIN_YEAR"),2025))
 out=Path(base)/'reports'; out.mkdir(parents=True,exist_ok=True)
 with db.connect() as c:
  rows=c.execute('SELECT p.*,s.name AS source,s.url AS source_url FROM publications p JOIN sources s ON s.id=p.source_id ORDER BY p.year,p.series,p.title').fetchall()
 if rows:
  with (out/'catalogo_completo.csv').open('w',encoding='utf-8-sig',newline='') as f:
   writer=csv.DictWriter(f,fieldnames=rows[0].keys()); writer.writeheader(); writer.writerows(dict(r) for r in rows)
 verified=[r for r in rows if r['year_verified'] and r['year'] is not None and r['year']>=min_year and r['local_path'] and Path(r['local_path']).is_relative_to(Path(base).resolve()/'raw')]
 grouped={}
 for row in verified: grouped.setdefault(row['sha256'],[]).append(dict(row))
 verified=[]
 for group in grouped.values():
  representative=min(group,key=lambda r:r['id']).copy()
  representative['source']='; '.join(sorted({r['source'] for r in group}))
  representative['source_url']='; '.join(sorted({r['source_url'] for r in group}))
  verified.append(representative)
 write_gaps(verified,out,min_year)
 with (out/f'catalogo_{min_year}_em_diante.csv').open('w',encoding='utf-8-sig',newline='') as f:
  if rows:
   writer=csv.DictWriter(f,fieldnames=rows[0].keys()); writer.writeheader();writer.writerows(verified)
 import shutil
 shutil.copyfile(out/f'catalogo_{min_year}_em_diante.csv',out/'catalogo.csv')
 stats=db.stats(); recent=[dict(r) for r in sorted(verified,key=lambda r:(r['year'],r['id']),reverse=True)[:30]]; now=datetime.now().astimezone().isoformat(timespec='seconds')
 lines=[f"# Relatorio de recolha — {now}","", "## Indicadores",""]
 lines += [f"- **PDFs únicos confirmados desde {min_year}**: {len({r['sha256'] for r in verified})}", f"- **Registos confirmados desde {min_year}**: {len(verified)}", f"- Catálogo seleccionado: `catalogo_{min_year}_em_diante.csv`", ""]
 lines += ["", "## Catálogo completo (inclui excluídos e revisão)", ""]
 for k,v in stats.items(): lines.append(f"- **{k}**: {v}")
 lines += ["", "## Publicacoes recentes", "", "| Titulo | Serie | BR | Data | Estado |", "|---|---|---:|---|---|"]
 for x in recent: lines.append(f"| {(x.get('title') or '').replace('|','/')} | {x.get('series') or ''} | {x.get('bulletin_number') or ''} | {x.get('publication_date') or ''} | {x.get('status') or ''} |")
 lines += ["", "## Possiveis duplicados juridicos (revisao humana)", ""]
 candidates=db.duplicate_candidates()
 if candidates:
  lines += ["| Chave | Publicacoes relacionadas | Titulos |", "|---|---:|---|"]
  for x in candidates: lines.append(f"| {x['identity_key']} | {x['publications']} | {(x['titles'] or '').replace('|','/')} |")
 else: lines.append("Nenhum candidato identificado ate ao momento.")
 lines += ["","> A classificacao e automatica e carece de validacao editorial/juridica. Possiveis duplicados nunca sao eliminados automaticamente."]
 out=Path(base)/'reports'; out.mkdir(parents=True,exist_ok=True); path=out/f"relatorio_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"; path.write_text('\n'.join(lines),encoding='utf-8')
 latest=out/'latest.md'; latest.write_text('\n'.join(lines),encoding='utf-8')
 return path

def write_gaps(rows,out,min_year):
    import json
    from .utils import atomic_write
    summary=[]
    for year in range(min_year,datetime.now().year+1):
        for series in ('II','III','I'):
            group=[r for r in rows if r['year']==year and r['series']==series]
            numbers={int(r['bulletin_number']) for r in group
                     if str(r['bulletin_number']).isascii() and str(r['bulletin_number']).isdigit()
                     and len(str(r['bulletin_number']))<=3 and 1<=int(r['bulletin_number'])<=366}
            top=max(numbers,default=0)
            summary.append(dict(ano=year,serie=series,pdfs=len(group),numeros_distintos=len(numbers),
                                maior_numero_local=top,nao_localizados_ate_ao_maior_numero=sorted(set(range(1,top+1))-numbers)))
    payload=dict(nota='Lacunas indicativas até ao maior número local. Suplementos e excertos não comprovam uma edição completa.',series=summary)
    atomic_write(out/'lacunas-series.json',json.dumps(payload,ensure_ascii=False,indent=2).encode())
