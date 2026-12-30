"""DOI metadata and PDF sources: Crossref and Unpaywall."""
import json
import logging
import os
from unittest.mock import MagicMock, patch

import pytest

from core.downloader import (
    _headers,
    download_pdf_for_paper,
    fetch_crossref_metadata,
    fetch_unpaywall_pdf_url,
    save_pdf_bytes,
)


def _json_response(payload, status_code=200):
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    response.text = json.dumps(payload)
    response.raise_for_status.return_value = None
    return response


# ── Crossref ────────────────────────────────────────────────────

def test_crossref_joins_the_subtitle_into_the_title():
    # ACM deposits the real title in `subtitle`, so DRN arrives as just "DRN".
    payload = {'message': {
        'title': ['DRN'],
        'subtitle': ['A Deep Reinforcement Learning Framework for News Recommendation'],
        'author': [{'given': 'Guanjie', 'family': 'Zheng'}],
        'container-title': ['Proceedings of the 2018 World Wide Web Conference'],
        'issued': {'date-parts': [[2018]]},
    }}

    with patch('core.downloader._get', return_value=_json_response(payload)):
        meta = fetch_crossref_metadata('10.1145/3178876.3185994')

    assert meta['title'] == (
        'DRN: A Deep Reinforcement Learning Framework for News Recommendation'
    )
    assert meta['year'] == 2018
    assert json.loads(meta['authors']) == ['Guanjie Zheng']


def test_crossref_keeps_a_plain_title_when_there_is_no_subtitle():
    payload = {'message': {
        'title': ['Modeling Task Relationships'],
        'subtitle': [],
        'container-title': ['KDD'],
        'issued': {'date-parts': [[2018]]},
    }}

    with patch('core.downloader._get', return_value=_json_response(payload)):
        meta = fetch_crossref_metadata('10.1145/3219819.3220007')

    assert meta['title'] == 'Modeling Task Relationships'


# ── Unpaywall ───────────────────────────────────────────────────

def test_unpaywall_asks_with_the_configured_email():
    payload = {'is_oa': True,
               'best_oa_location': {'url_for_pdf': 'https://example.org/a.pdf'}}

    with patch('core.downloader.get_unpaywall_email', return_value='me@example.org'), \
         patch('core.downloader._get', return_value=_json_response(payload)) as get:
        url = fetch_unpaywall_pdf_url('10.1145/3219819.3220007')

    assert url == 'https://example.org/a.pdf'
    assert 'me@example.org' in get.call_args[0][0]


def test_unpaywall_gives_up_loudly_without_a_configured_email(caplog):
    with patch('core.downloader.get_unpaywall_email', return_value=None), \
         patch('core.downloader._get') as get, \
         caplog.at_level(logging.WARNING):
        url = fetch_unpaywall_pdf_url('10.1145/3219819.3220007')

    assert url is None
    get.assert_not_called()
    assert 'unpaywall' in caplog.text.lower()


def test_unpaywall_logs_a_rejected_email_instead_of_failing_silently(caplog):
    body = {'message': 'Please use your own email address in API calls.'}

    with patch('core.downloader.get_unpaywall_email', return_value='me@example.org'), \
         patch('core.downloader._get',
               return_value=_json_response(body, status_code=422)), \
         caplog.at_level(logging.WARNING):
        url = fetch_unpaywall_pdf_url('10.1145/3219819.3220007')

    assert url is None
    assert '422' in caplog.text
    assert 'your own email' in caplog.text


def test_default_user_agent_carries_the_contact_when_configured():
    with patch('core.downloader.get_unpaywall_email', return_value='me@example.org'):
        assert 'me@example.org' in _headers()['User-Agent']

    with patch('core.downloader.get_unpaywall_email', return_value=None):
        assert 'example.com' not in _headers()['User-Agent']


# ── Uploaded PDF bytes ──────────────────────────────────────────

def test_save_pdf_bytes_writes_the_standard_filename(tmp_path, monkeypatch):
    monkeypatch.setattr('core.db.PDF_DIR', str(tmp_path))

    dest = save_pdf_bytes(42, b'%PDF-1.4\n' + b'x' * 2048)

    assert dest == os.path.join(str(tmp_path), '42.pdf')
    with open(dest, 'rb') as fh:
        assert fh.read(5) == b'%PDF-'


def test_save_pdf_bytes_rejects_a_non_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr('core.db.PDF_DIR', str(tmp_path))

    with pytest.raises(ValueError):
        save_pdf_bytes(42, b'<html>not a pdf</html>' * 100)


def test_save_pdf_bytes_rejects_a_truncated_file(tmp_path, monkeypatch):
    monkeypatch.setattr('core.db.PDF_DIR', str(tmp_path))

    with pytest.raises(ValueError):
        save_pdf_bytes(42, b'%PDF-1.4')  # under the 1KB floor


def test_save_pdf_bytes_rejects_an_oversized_file(tmp_path, monkeypatch):
    monkeypatch.setattr('core.db.PDF_DIR', str(tmp_path))
    monkeypatch.setattr('core.downloader.MAX_UPLOAD_BYTES', 2048)

    with pytest.raises(ValueError):
        save_pdf_bytes(42, b'%PDF-' + b'x' * 4096)

    assert not os.path.exists(os.path.join(str(tmp_path), '42.pdf'))


# ── Actionable failure when a DOI has no open-access PDF ────────

def test_missing_doi_pdf_error_points_at_the_upload_option():
    from core.db import add_paper, get_paper_by_doi

    add_paper(doi='10.1145/3178876.3185994', title='DRN',
              level='overview', status='idle')
    paper_id = get_paper_by_doi('10.1145/3178876.3185994')['id']

    with patch('core.downloader.fetch_unpaywall_pdf_url', return_value=None):
        with pytest.raises(ValueError) as excinfo:
            download_pdf_for_paper(paper_id)

    message = str(excinfo.value)
    assert 'Unpaywall' in message
    assert '上传' in message
