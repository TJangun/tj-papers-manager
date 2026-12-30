"""Manually uploaded PDFs: the browse pipeline minus the download."""
import base64
import importlib
from unittest.mock import patch

import pytest

from core.db import create_overview_paper_if_missing, get_paper_detail
from core.tasks import (
    browse_from_local_pdf,
    clear_progress,
    get_progress,
    upgrade_to_browse,
)


def _paper(arxiv_id='1706.06978'):
    paper_id, _ = create_overview_paper_if_missing(arxiv_id, title='Paywalled Paper')
    return paper_id


def test_browse_from_local_pdf_generates_the_card_and_marks_browse():
    paper_id = _paper()

    with patch('core.tasks._extract_all_for_browse') as extract:
        browse_from_local_pdf(paper_id)

    extract.assert_called_once_with(paper_id)
    row = get_paper_detail(paper_id)
    assert row['level'] == 'browse'
    assert row['status'] == 'done'
    assert get_progress(paper_id) == {
        'current': 2, 'total': 2, 'step': 'Browse upgrade complete',
    }
    clear_progress(paper_id)


def test_browse_from_local_pdf_records_a_failure_and_keeps_the_row():
    paper_id = _paper()

    with patch('core.tasks._extract_all_for_browse',
               side_effect=RuntimeError('LLM 挂了')):
        browse_from_local_pdf(paper_id)

    row = get_paper_detail(paper_id)
    assert row['status'] == 'error'
    assert 'LLM 挂了' in row['error_msg']
    assert row['level'] == 'overview'
    clear_progress(paper_id)


def test_upgrade_to_browse_still_downloads_before_generating_the_card():
    """Guards the refactor: the download path must keep its ordering."""
    paper_id = _paper()
    calls = []

    with patch('core.downloader.download_pdf_for_paper',
               side_effect=lambda pid: calls.append('download')), \
         patch('core.tasks._extract_all_for_browse',
               side_effect=lambda pid: calls.append('card')):
        upgrade_to_browse(paper_id)

    assert calls == ['download', 'card']
    assert get_paper_detail(paper_id)['level'] == 'browse'
    clear_progress(paper_id)


# ── Reader page: manual upload ──────────────────────────────────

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


def _ids(component):
    return {getattr(item, 'id', None) for item in _walk(component)}


@pytest.fixture
def reader():
    importlib.import_module('app')
    return importlib.import_module('pages.reader')


def _paper_dict(**overrides):
    paper = {
        'id': 7,
        'level': 'overview',
        'title': 'Paywalled Paper',
        'authors': '',
        'year': None,
        'source': '',
        'doi': '10.1145/3178876.3185994',
        'arxiv_id': None,
        'created_at': '',
        'pdf_path': None,
        'doubao_url': None,
    }
    paper.update(overrides)
    return paper


def _upload_payload(data: bytes) -> str:
    return 'data:application/pdf;base64,' + base64.b64encode(data).decode()


def test_upgrade_card_offers_an_upload_when_there_is_no_local_pdf(reader):
    ids = _ids(reader._build_upgrade_button(_paper_dict()))

    assert 'reader-pdf-upload' in ids
    assert 'reader-upload-result' in ids


def test_upgrade_card_hides_the_upload_once_a_pdf_is_on_disk(reader, tmp_path):
    pdf = tmp_path / '7.pdf'
    pdf.write_bytes(b'%PDF-1.4\n' + b'x' * 2048)

    ids = _ids(reader._build_upgrade_button(
        _paper_dict(level='browse', pdf_path=str(pdf))))

    assert 'reader-pdf-upload' not in ids


def test_upload_saves_the_pdf_and_starts_the_card_job(reader, tmp_path, monkeypatch):
    monkeypatch.setattr('core.db.PDF_DIR', str(tmp_path))
    paper_id = _paper()
    submitted = []
    monkeypatch.setattr(reader, 'submit',
                        lambda pid, fn: submitted.append((pid, fn)))

    alert, refresh = reader._apply_pdf_upload(
        paper_id, _upload_payload(b'%PDF-1.4\n' + b'x' * 2048), 'paper.pdf',
        refresh=3,
    )

    saved = tmp_path / '{}.pdf'.format(paper_id)
    assert saved.read_bytes().startswith(b'%PDF')
    assert submitted == [(paper_id, reader.browse_from_local_pdf)]
    assert refresh == 4
    assert get_paper_detail(paper_id)['pdf_path'] == str(saved)
    assert 'PDF' in ' '.join(_text_values(alert))


def test_upload_rejects_a_file_that_is_not_a_pdf_by_name(reader):
    alert, refresh = reader._apply_pdf_upload(
        7, _upload_payload(b'%PDF-1.4\n' + b'x' * 2048), 'notes.txt', refresh=1,
    )

    assert refresh is None
    assert 'PDF' in ' '.join(_text_values(alert))


def test_upload_rejects_content_that_is_not_a_pdf(reader, tmp_path, monkeypatch):
    monkeypatch.setattr('core.db.PDF_DIR', str(tmp_path))
    paper_id = _paper()

    alert, refresh = reader._apply_pdf_upload(
        paper_id, _upload_payload(b'<html>definitely not a pdf</html>' * 60),
        'paper.pdf', refresh=1,
    )

    assert refresh is None
    assert 'PDF' in ' '.join(_text_values(alert))
    assert not (tmp_path / '{}.pdf'.format(paper_id)).exists()
