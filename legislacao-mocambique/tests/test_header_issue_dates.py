import pytest

from scraper.metadata import header_metadata


@pytest.mark.parametrize(('stamp', 'expected'), [
    ('Quinta-feira, 6 de Março de 2025', '2025-03-06'),
    ('Sexta-feira, 14 Março de 2025', '2025-03-14'),
    ('Quarta-feira, 28 Maio de 2025', '2025-05-28'),
    ('Segunda-feira, 5 de Mai de 2025', '2025-05-05'),
])
def test_issue_stamp_is_separate_from_dates_in_cover_columns(stamp, expected):
    parsed = header_metadata(stamp + '          III SÉRIE — Número 50\n'
                             'BOLETIM DA REPÚBLICA\nDe 29 de Julho de 2024:')
    assert parsed['publication_date'] == expected


def test_relaxed_month_requires_a_bulletin_issue_stamp():
    assert not header_metadata('14 Março de 2025\nReferência bibliográfica').get('year')
    assert not header_metadata('Segunda-feira, 32 de Mai de 2025\nIII SÉRIE — Número 50').get('year')
