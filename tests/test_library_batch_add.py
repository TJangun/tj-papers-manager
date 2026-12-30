"""Library page: batch arXiv ID import and the single-ID official fetch path."""
import importlib

import pytest

from dash import html, no_update


def _walk(component):
    if component is None:
        return []
    items = [component]
    children = getattr(component, 'children', None)
    if isinstance(children, (list, tuple)):
        for child in children:
            items.extend(_walk(child))
    elif children is not None:
        items.extend(_walk(children))
    return items


def _text_values(component):
    if component is None:
        return []
    if isinstance(component, str):
        return [component]
    values = []
    children = getattr(component, 'children', None)
    if isinstance(children, (list, tuple)):
        for child in children:
            values.extend(_text_values(child))
    elif children is not None:
        values.extend(_text_values(children))
    return values


def _hrefs(component):
    return [
        item.href for item in _walk(component)
        if isinstance(item, html.A) and getattr(item, 'href', None)
    ]


@pytest.fixture
def library():
    importlib.import_module('app')
    return importlib.import_module('pages.library')


def _call_confirm(library, active_tab, id_input=None, batch_ids=None, signal=3):
    return library.confirm_add_paper(
        n=1,
        active_tab=active_tab,
        id_input=id_input,
        title=None,
        authors_str=None,
        year=None,
        source=None,
        doi=None,
        arxiv_id=None,
        batch_ids=batch_ids,
        signal=signal,
    )


def test_library_layout_exposes_batch_arxiv_inputs(library):
    components = _walk(library.layout())
    ids = {getattr(component, 'id', None) for component in components}

    assert 'add-batch-ids-input' in ids
    assert 'lib-batch-progress' in ids
    assert 'lib-batch-job' in ids
    assert 'lib-batch-interval' in ids


def test_batch_tab_starts_a_background_job_with_parsed_ids(library, monkeypatch):
    started_with = []

    def fake_start(ids):
        started_with.append(ids)
        return {'status': 'started', 'job_id': 'job-1', 'total': len(ids),
                'message': None}

    monkeypatch.setattr(library, 'start_batch_add', fake_start)

    is_open, _alert, signal, job = _call_confirm(
        library, 'tab-batch',
        batch_ids='1706.06978, and https://arxiv.org/abs/1708.05031v2',
    )

    assert started_with == [['1706.06978', '1708.05031']]
    assert is_open is False
    assert signal == 4
    assert job == {'job_id': 'job-1', 'total': 2}


def test_batch_tab_keeps_modal_open_and_reports_near_miss(library, monkeypatch):
    def fail_if_called(ids):  # pragma: no cover - must not run
        raise AssertionError('start_batch_add should not be called')

    monkeypatch.setattr(library, 'start_batch_add', fail_if_called)

    is_open, alert, _signal, job = _call_confirm(
        library, 'tab-batch', batch_ids='1706.069 (typo)',
    )

    text = ' '.join(_text_values(alert))
    assert is_open is True
    assert '没有识别到有效的 arXiv ID' in text
    assert '1706.069' in text
    assert job is no_update


def test_batch_tab_surfaces_start_errors(library, monkeypatch):
    monkeypatch.setattr(
        library, 'start_batch_add',
        lambda ids: {'status': 'error', 'total': 0, 'job_id': None,
                     'message': '单次最多 100 个 arXiv ID，本次收到 101 个'},
    )

    is_open, alert, _signal, job = _call_confirm(
        library, 'tab-batch', batch_ids='1706.06978',
    )

    assert is_open is True
    assert '单次最多 100 个 arXiv ID' in ' '.join(_text_values(alert))
    assert job is no_update


def test_single_arxiv_add_fetches_official_metadata_instead_of_a_placeholder(
        library, monkeypatch):
    fetched = []

    def fake_confirm(arxiv_id, title_zh, abstract_zh, preview=None):
        fetched.append(arxiv_id)
        return {'status': 'created', 'paper_id': 42}

    monkeypatch.setattr(library, 'confirm_quick_add', fake_confirm)

    is_open, _alert, signal, job = _call_confirm(
        library, 'tab-id', id_input='arXiv:1706.06978v2',
    )

    assert fetched == ['1706.06978']
    assert is_open is False
    assert signal == 4
    assert job is no_update


def test_single_arxiv_add_reports_official_fetch_failure(library, monkeypatch):
    monkeypatch.setattr(
        library, 'confirm_quick_add',
        lambda *args, **kwargs: {'status': 'error', 'message': 'arXiv API 持续限流'},
    )

    is_open, alert, _signal, _job = _call_confirm(
        library, 'tab-id', id_input='1706.06978',
    )

    assert is_open is True
    assert 'arXiv API 持续限流' in ' '.join(_text_values(alert))


def test_single_arxiv_add_rejects_duplicates(library, monkeypatch):
    monkeypatch.setattr(
        library, 'confirm_quick_add',
        lambda *args, **kwargs: {'status': 'duplicate', 'paper_id': 7},
    )

    is_open, alert, _signal, _job = _call_confirm(
        library, 'tab-id', id_input='1706.06978',
    )

    assert is_open is True
    assert 'already exists' in ' '.join(_text_values(alert))


def test_batch_progress_card_summarizes_a_finished_job(library):
    snapshot = {
        'job_id': 'job-1',
        'total': 3,
        'done': 3,
        'current_id': None,
        'results': [
            {'arxiv_id': '1706.06978', 'status': 'created', 'paper_id': 7,
             'title': 'DIN', 'message': None},
            {'arxiv_id': '1708.05031', 'status': 'duplicate', 'paper_id': 8,
             'title': 'NCF', 'message': None},
            {'arxiv_id': '9999.99999', 'status': 'error', 'paper_id': None,
             'title': None, 'message': 'arXiv 404'},
        ],
        'created': 1,
        'duplicate': 1,
        'failed': 1,
        'finished': True,
    }

    card = library._build_batch_progress(snapshot)

    text = ' '.join(_text_values(card))
    assert '新建 1 · 已存在 1 · 失败 1' in text
    assert 'DIN' in text
    assert 'NCF' in text
    assert 'arXiv 404' in text
    assert '/reader/7' in _hrefs(card)
    assert '/reader/8' in _hrefs(card)


def test_batch_progress_card_shows_the_running_identifier(library):
    snapshot = {
        'job_id': 'job-1',
        'total': 3,
        'done': 1,
        'current_id': '1708.05031',
        'results': [
            {'arxiv_id': '1706.06978', 'status': 'created', 'paper_id': 7,
             'title': 'DIN', 'message': None},
        ],
        'created': 1,
        'duplicate': 0,
        'failed': 0,
        'finished': False,
    }

    card = library._build_batch_progress(snapshot)

    text = ' '.join(_text_values(card))
    assert '批量添加 1/3' in text
    assert '1708.05031' in text


def test_batch_progress_card_is_empty_without_a_job(library):
    assert library._build_batch_progress(None) is None
