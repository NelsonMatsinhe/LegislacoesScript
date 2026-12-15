"""API pública usada pelo portal AT; datas modifiedAt não datam o diploma."""
from urllib.parse import urljoin, urlencode
from .generic import _guess_year, _guess_series

URL = 'https://www.at.gov.mz/legislacao'


def parse_documents(nodes, base=URL):
    result = []
    for node in nodes:
        for doc in node.get('documents', []):
            title = doc.get('title') or doc.get('name') or ''
            href = doc.get('downloadUrl') or doc.get('url')
            if not href and doc.get('path'):
                href = '/api/webdav?' + urlencode({'path': doc['path']})
            if not href:
                continue
            url = urljoin(base, href)
            result.append(dict(external_id='at:' + str(doc.get('id') or url), title=title,
                               pdf_url=url, detail_url=base, year=_guess_year(title),
                               series=_guess_series(title), description='Autoridade Tributária / ' + node.get('rawId', '')))
        result.extend(parse_documents(node.get('children', []), base))
    return result


class ATSource:
    name, url, kind = 'Autoridade Tributaria', URL, 'at'

    def __init__(self, client):
        self.client = client

    def discover(self, year=None, pages=1, series=None, known=frozenset()):
        data = self.client.get(urljoin(self.url, '/api/documents'), params={'root': 'LEGISLAÇÃO'}).json()
        if not isinstance(data, list):
            raise ValueError('AT: resposta inesperada da API de documentos')
        return [x for x in parse_documents(data, self.url)
                if (not year or not x['year'] or x['year'] == year)
                and (not series or not x['series'] or x['series'] == series)
                and x['external_id'] not in known]
