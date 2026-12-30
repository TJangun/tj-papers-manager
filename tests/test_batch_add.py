"""Batch add by arXiv ID must reuse the single official quick-add write path."""
import json
import time
from unittest.mock import patch

import pytest

from core.batch_add import (
    MAX_BATCH_SIZE,
    get_batch_job,
    run_batch_add,
    start_batch_add,
)
from core.db import add_paper, get_paper_by_arxiv_id
from core.quick_add import confirm_quick_add


@pytest.fixture(autouse=True)
def _no_sleeps(monkeypatch):
    """Keep the batch runner instant; the delays are real-world politeness."""
    monkeypatch.setattr('core.batch_add.INTER_REQUEST_DELAY', 0)
    monkeypatch.setattr('core.batch_add.RETRY_BACKOFF', 0)


def _meta(arxiv_id, **overrides):
    meta = {
        'arxiv_id': arxiv_id,
        'title': 'Official title {}'.format(arxiv_id),
        'authors': json.dumps(['Ada Lovelace', 'Alan Turing']),
        'year': 2017,
        'source': 'arXiv [cs.IR]',
        'abstract': 'Official English abstract for {}.'.format(arxiv_id),
        'doi': None,
        'pdf_url': 'https://arxiv.org/pdf/{}.pdf'.format(arxiv_id),
    }
    meta.update(overrides)
    return meta


def _fetch_from_metadata(arxiv_id):
    return _meta(arxiv_id)


def _wait_for_job(job_id, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        snapshot = get_batch_job(job_id)
        if snapshot and snapshot['finished']:
            return snapshot
        time.sleep(0.01)
    raise AssertionError('batch job did not finish: {}'.format(get_batch_job(job_id)))


def _results_by_id(snapshot):
    return {row['arxiv_id']: row for row in snapshot['results']}


def test_batch_uses_the_same_write_payload_as_the_single_official_add():
    recorded = []

    def record(arxiv_id, **kwargs):
        recorded.append((arxiv_id, kwargs))
        return len(recorded), True

    with patch('core.quick_add.create_overview_paper_if_missing', side_effect=record), \
         patch('core.quick_add.fetch_arxiv_metadata_official', return_value=_meta('1706.06978')):
        confirm_quick_add('1706.06978', None, None)
        run_batch_add(['1706.06978'])

    assert recorded[0][0] == recorded[1][0]
    assert recorded[0][1] == recorded[1][1]


def test_batch_creates_overview_rows_with_official_english_metadata():
    with patch('core.quick_add.fetch_arxiv_metadata_official',
               side_effect=_fetch_from_metadata):
        snapshot = run_batch_add(['1706.06978', '1708.05031'])

    assert [row['status'] for row in snapshot['results']] == ['created', 'created']
    for arxiv_id in ('1706.06978', '1708.05031'):
        row = get_paper_by_arxiv_id(arxiv_id)
        assert row['level'] == 'overview'
        assert row['status'] == 'idle'
        assert row['title'] == 'Official title {}'.format(arxiv_id)
        assert row['abstract'] == 'Official English abstract for {}.'.format(arxiv_id)
        assert row['authors'] == 'Ada Lovelace, Alan Turing'
        assert row['year'] == 2017
        assert row['source'] == 'arXiv [cs.IR]'
        assert row['title_zh'] is None
        assert row['abstract_zh'] is None


def test_batch_reports_duplicates_without_counting_them_as_failures():
    add_paper(arxiv_id='1706.06978', title='Already here',
              level='overview', status='idle')

    with patch('core.quick_add.fetch_arxiv_metadata_official',
               side_effect=_fetch_from_metadata):
        snapshot = run_batch_add(['1706.06978', '1708.05031'])

    by_id = _results_by_id(snapshot)
    assert by_id['1706.06978']['status'] == 'duplicate'
    assert by_id['1708.05031']['status'] == 'created'
    assert snapshot['duplicate'] == 1
    assert snapshot['failed'] == 0
    assert get_paper_by_arxiv_id('1706.06978')['title'] == 'Already here'


def test_batch_continues_after_one_id_fails():
    def fetch(arxiv_id):
        if arxiv_id == '1706.06978':
            raise RuntimeError('arXiv 502')
        return _meta(arxiv_id)

    with patch('core.quick_add.fetch_arxiv_metadata_official', side_effect=fetch):
        snapshot = run_batch_add(['1706.06978', '1708.05031'])

    by_id = _results_by_id(snapshot)
    assert by_id['1706.06978']['status'] == 'error'
    assert '502' in by_id['1706.06978']['message']
    assert by_id['1708.05031']['status'] == 'created'
    assert snapshot['failed'] == 1
    assert get_paper_by_arxiv_id('1706.06978') is None


def test_batch_retries_an_id_once_before_giving_up():
    calls = []

    def flaky(arxiv_id):
        calls.append(arxiv_id)
        if len(calls) == 1:
            raise RuntimeError('rate limited')
        return _meta(arxiv_id)

    with patch('core.quick_add.fetch_arxiv_metadata_official', side_effect=flaky):
        snapshot = run_batch_add(['1706.06978'])

    assert calls == ['1706.06978', '1706.06978']
    assert snapshot['results'][0]['status'] == 'created'


def test_batch_progress_reaches_finished_with_counts():
    with patch('core.quick_add.fetch_arxiv_metadata_official',
               side_effect=_fetch_from_metadata):
        snapshot = run_batch_add(['1706.06978'])

    assert snapshot['total'] == 1
    assert snapshot['done'] == 1
    assert snapshot['finished'] is True
    assert snapshot['current_id'] is None
    assert snapshot['created'] == 1
    assert snapshot['failed'] == 0
    assert get_batch_job(snapshot['job_id']) == snapshot


def test_batch_normalizes_and_deduplicates_ids():
    with patch('core.quick_add.fetch_arxiv_metadata_official',
               side_effect=_fetch_from_metadata) as fetch:
        snapshot = run_batch_add(
            ['https://arxiv.org/abs/1706.06978v4', 'arXiv:1706.06978', '1706.06978']
        )

    assert snapshot['total'] == 1
    assert fetch.call_count == 1
    assert snapshot['results'][0]['arxiv_id'] == '1706.06978'


def test_start_batch_add_runs_in_the_background_and_can_be_polled():
    with patch('core.quick_add.fetch_arxiv_metadata_official',
               side_effect=_fetch_from_metadata):
        started = start_batch_add(['1706.06978', '1708.05031'])
        assert started['status'] == 'started'
        assert started['total'] == 2
        snapshot = _wait_for_job(started['job_id'])

    assert snapshot['finished'] is True
    assert snapshot['created'] == 2
    assert get_paper_by_arxiv_id('1706.06978') is not None


def test_start_batch_add_rejects_input_without_valid_ids():
    started = start_batch_add(['not-an-id', ''])

    assert started['status'] == 'error'
    assert started['total'] == 0


def test_start_batch_add_rejects_oversized_batches():
    ids = ['17{:02d}.{:05d}'.format(i % 12 + 1, i) for i in range(MAX_BATCH_SIZE + 1)]

    started = start_batch_add(ids)

    assert started['status'] == 'error'
    assert str(MAX_BATCH_SIZE) in started['message']


def test_batch_does_not_download_pdfs_or_submit_background_tasks():
    with patch('core.quick_add.fetch_arxiv_metadata_official',
               side_effect=_fetch_from_metadata), \
         patch('core.tasks.submit') as submit:
        run_batch_add(['1706.06978'])

    submit.assert_not_called()
    row = get_paper_by_arxiv_id('1706.06978')
    assert row['level'] == 'overview'
    assert not row['pdf_path']
    assert not row['knowledge_card']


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


def test_a_real_job_snapshot_renders_in_the_library_progress_card():
    """Locks the core -> page snapshot contract end to end."""
    import importlib

    importlib.import_module('app')
    library = importlib.import_module('pages.library')

    add_paper(arxiv_id='1708.05031', title='NCF', level='overview', status='idle')
    with patch('core.quick_add.fetch_arxiv_metadata_official',
               side_effect=_fetch_from_metadata):
        snapshot = run_batch_add(['1706.06978', '1708.05031'])

    card = library._build_batch_progress(snapshot)
    text = ' '.join(_text_values(card))

    assert '批量添加完成：新建 1 · 已存在 1 · 失败 0' in text
    assert '1706.06978' in text
    assert 'NCF' in text
