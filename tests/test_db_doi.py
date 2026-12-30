"""DOI-keyed inserts must be as safe as the arXiv-keyed ones."""
import pytest

from core.db import (
    add_paper,
    create_overview_paper_for_doi_if_missing,
    get_paper_by_doi,
)


def test_create_overview_paper_for_doi_stores_the_bare_doi():
    paper_id, created = create_overview_paper_for_doi_if_missing(
        'https://doi.org/10.1145/3219819.3220007',
        title='Modeling Task Relationships',
        authors='["Jiaqi Ma"]',
        year=2018,
        source='KDD',
        abstract=None,
    )

    assert created is True
    row = get_paper_by_doi('10.1145/3219819.3220007')
    assert row['id'] == paper_id
    assert row['doi'] == '10.1145/3219819.3220007'
    assert row['level'] == 'overview'
    assert row['status'] == 'idle'
    assert row['title'] == 'Modeling Task Relationships'


def test_case_variants_of_one_doi_are_the_same_paper():
    first_id, created_first = create_overview_paper_for_doi_if_missing(
        '10.1145/ABCdef.123', title='First')
    second_id, created_second = create_overview_paper_for_doi_if_missing(
        '10.1145/abcdef.123', title='Second')

    assert created_first is True
    assert created_second is False
    assert second_id == first_id
    assert get_paper_by_doi('10.1145/ABCDEF.123')['title'] == 'First'


def test_get_paper_by_doi_finds_rows_written_by_the_plain_insert_path():
    add_paper(doi='10.1145/3219819.3220007', title='Stored',
              level='overview', status='idle')

    row = get_paper_by_doi('DOI:10.1145/3219819.3220007')

    assert row is not None
    assert row['title'] == 'Stored'


def test_get_paper_by_doi_ignores_non_dois():
    add_paper(title='No identifier', level='overview', status='idle')

    assert get_paper_by_doi('hep-th/9901001') is None
    assert get_paper_by_doi('') is None


def test_create_overview_paper_for_doi_rejects_a_non_doi():
    with pytest.raises(ValueError):
        create_overview_paper_for_doi_if_missing('not-a-doi', title='X')
