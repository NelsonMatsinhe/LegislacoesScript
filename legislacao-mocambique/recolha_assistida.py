"""Recolha de candidatos públicos identificados na pesquisa, com o controlo normal."""
from main import make_pipeline, BASE
from scraper.privacy import configure_logs
from scraper.report import build_report


def main():
    configure_logs(BASE)
    pipe = make_pipeline()
    source = 'https://arene.org.mz/'
    sid = pipe.db.source_id(source, 'ARENE', 'generic')
    names = [
        'BR-Contrato-de-concessao-para-actividades-de-fornecimento-para-acesso-a-energia-nas-zonas-fora-da-rede.pdf',
        'Adenda-do-Contrato-de-concessao-para-actividades-de-fornecimento-para-acesso-a-energia-nas-zonas-fora-da-rede.pdf',
    ]
    for name in names:
        url = source+'wp-content/uploads/2025/10/'+name
        pipe.db.upsert_publication(sid, dict(external_id='pdf:'+url, title=name[:-4],
                                          pdf_url=url, detail_url=url, year=None))
    try:
        print('Recolhidos', pipe.download_pending(10, source_ids=[source], batch_size=2, skip_paused=True))
        print('Extraídos', pipe.extract_pending(10))
        print('Relatório', build_report(pipe.db, BASE))
    finally:
        pipe.client.close()


if __name__ == '__main__':
    main()
