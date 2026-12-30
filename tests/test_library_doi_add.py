"""The add dialog must route DOIs and arXiv IDs to the right resolver."""
import importlib

import pytest

from dash import no_update


@pytest.fixture
def library():
    importlib.import_module('app')
    return importlib.import_module('pages.library')


def _call_confirm(library, id_input, signal=3):
    return library.confirm_add_paper(
        n=1,
        active_tab='tab-id',
        id_input=id_input,
        title=None,
        authors_str=None,
        year=None,
        source=None,
        doi=None,
        arxiv_id=None,
        batch_ids=None,
        signal=signal,
    )


def _text(component):
    if component is None:
        return ''
    if isinstance(component, str):
        return component
    children = getattr(component, 'children', None)
    if isinstance(children, (list, tuple)):
        return ' '.join(_text(child) for child in children)
    return _text(children) if children is not None else ''


@pytest.fixture
def routed(library, monkeypatch):
    """Record which resolver each identifier was sent to."""
    calls = {'doi': [], 'arxiv': []}

    def fake_doi(doi):
        calls['doi'].append(doi)
        return {'status': 'created', 'paper_id': 11}

    def fake_arxiv(arxiv_id, title_zh, abstract_zh, preview=None):
        calls['arxiv'].append(arxiv_id)
        return {'status': 'created', 'paper_id': 22}

    monkeypatch.setattr(library, 'confirm_doi_add', fake_doi)
    monkeypatch.setattr(library, 'confirm_quick_add', fake_arxiv)
    return calls


def test_doi_input_goes_to_the_doi_resolver(library, routed):
    is_open, _alert, signal, job = _call_confirm(library, '10.1145/3219819.3220007')

    assert routed['doi'] == ['10.1145/3219819.3220007']
    assert routed['arxiv'] == []
    assert is_open is False
    assert signal == 4
    assert job is no_update


def test_a_doi_org_url_is_recognised_as_a_doi(library, routed):
    # This used to fall through to the arXiv branch and fail "Invalid arXiv ID".
    _call_confirm(library, 'https://doi.org/10.1145/3219819.3220007')

    assert routed['doi'] == ['10.1145/3219819.3220007']
    assert routed['arxiv'] == []


def test_a_legacy_arxiv_id_is_not_mistaken_for_a_doi(library, routed):
    # 'hep-th/9901001' contains a slash, which used to route it to the DOI path.
    _call_confirm(library, 'hep-th/9901001')

    assert routed['arxiv'] == ['hep-th/9901001']
    assert routed['doi'] == []


def test_an_arxiv_url_still_goes_to_the_arxiv_resolver(library, routed):
    _call_confirm(library, 'https://arxiv.org/abs/1706.06978v2')

    assert routed['arxiv'] == ['1706.06978']
    assert routed['doi'] == []


def test_unparseable_input_is_rejected_without_calling_anything(library, routed):
    is_open, alert, _signal, _job = _call_confirm(library, 'not-an-identifier')

    assert routed == {'doi': [], 'arxiv': []}
    assert is_open is True
    assert 'Invalid' in _text(alert)


def test_a_duplicate_doi_is_reported_as_already_present(library, monkeypatch):
    monkeypatch.setattr(library, 'confirm_doi_add',
                        lambda doi: {'status': 'duplicate', 'paper_id': 11})

    is_open, alert, _signal, _job = _call_confirm(library, '10.1145/3219819.3220007')

    assert is_open is True
    assert 'already exists' in _text(alert)


def test_a_crossref_failure_is_surfaced(library, monkeypatch):
    monkeypatch.setattr(library, 'confirm_doi_add',
                        lambda doi: {'status': 'error', 'message': 'Crossref 503'})

    is_open, alert, _signal, _job = _call_confirm(library, '10.1145/3219819.3220007')

    assert is_open is True
    assert 'Crossref 503' in _text(alert)
