"""DOI quick add: same result shape as the arXiv quick add, real metadata."""
import json
from unittest.mock import patch

from core.db import add_paper, get_paper_by_doi
from core.quick_add import confirm_doi_add

CROSSREF = {
    'title': 'Modeling Task Relationships in Multi-task Learning with MMoE',
    'authors': json.dumps(['Jiaqi Ma', 'Zhe Zhao']),
    'year': 2018,
    'venue': 'Proceedings of the 24th ACM SIGKDD',
    'abstract': '',
    'pdf_url': None,
}


def test_creates_an_overview_row_from_crossref_metadata():
    with patch('core.quick_add.fetch_crossref_metadata', return_value=CROSSREF):
        result = confirm_doi_add('https://doi.org/10.1145/3219819.3220007')

    assert result['status'] == 'created'
    row = get_paper_by_doi('10.1145/3219819.3220007')
    assert row['id'] == result['paper_id']
    assert row['doi'] == '10.1145/3219819.3220007'
    assert row['title'] == CROSSREF['title']
    assert row['authors'] == 'Jiaqi Ma, Zhe Zhao'
    assert row['year'] == 2018
    assert row['source'] == 'Proceedings of the 24th ACM SIGKDD'
    assert row['level'] == 'overview'
    assert row['status'] == 'idle'


def test_stores_no_abstract_when_crossref_has_none():
    with patch('core.quick_add.fetch_crossref_metadata', return_value=CROSSREF):
        confirm_doi_add('10.1145/3219819.3220007')

    assert get_paper_by_doi('10.1145/3219819.3220007')['abstract'] is None


def test_reports_an_existing_doi_as_duplicate_without_calling_crossref():
    add_paper(doi='10.1145/3219819.3220007', title='Already here',
              level='overview', status='idle')

    with patch('core.quick_add.fetch_crossref_metadata') as fetch:
        result = confirm_doi_add('https://doi.org/10.1145/3219819.3220007')

    assert result['status'] == 'duplicate'
    fetch.assert_not_called()
    assert get_paper_by_doi('10.1145/3219819.3220007')['title'] == 'Already here'


def test_reports_a_crossref_failure_without_creating_a_row():
    with patch('core.quick_add.fetch_crossref_metadata',
               side_effect=RuntimeError('Crossref 503')):
        result = confirm_doi_add('10.1145/3219819.3220007')

    assert result['status'] == 'error'
    assert '503' in result['message']
    assert get_paper_by_doi('10.1145/3219819.3220007') is None


def test_rejects_input_that_is_not_a_doi():
    with patch('core.quick_add.fetch_crossref_metadata') as fetch:
        result = confirm_doi_add('hep-th/9901001')

    assert result['status'] == 'invalid'
    fetch.assert_not_called()


def test_never_writes_a_chinese_title_into_the_english_column():
    chinese = dict(CROSSREF, title='多任务学习中的任务关系建模')

    with patch('core.quick_add.fetch_crossref_metadata', return_value=chinese):
        result = confirm_doi_add('10.1145/3219819.3220007')

    assert result['status'] == 'error'
    assert get_paper_by_doi('10.1145/3219819.3220007') is None
