"""Official arXiv metadata read from the arxiv.org/abs landing page.

The export.arxiv.org Atom API is aggressively rate limited (HTTP 429, and
sometimes multi-minute stalls), so the official metadata path prefers the
arxiv.org abstract landing page, whose ``citation_*`` meta tags carry the
full official record.
"""
import json
from unittest.mock import MagicMock, patch

import pytest

from core.downloader import fetch_arxiv_metadata_official

ABS_HTML = """<!DOCTYPE html>
<html><head>
<meta name="citation_title" content="Price DOES Matter! Modeling Price and Interest Preferences">
<meta name="citation_author" content="Zhang, Xiaokun">
<meta name="citation_author" content="Xu, Bo">
<meta name="citation_date" content="2022/05/09">
<meta name="citation_online_date" content="2022/05/09">
<meta name="citation_doi" content="10.1145/3477495.3532043">
<meta name="citation_abstract" content="Session-based recommendation aims to predict items.">
<meta name="citation_pdf_url" content="https://arxiv.org/pdf/2205.04181">
<meta name="citation_arxiv_id" content="2205.04181">
</head><body>
<td class="tablecell subjects">Information Retrieval (cs.IR) ; Artificial Intelligence (cs.AI)</td>
</body></html>
"""

# Older layouts omit citation_abstract and only expose the abstract blockquote.
ABS_HTML_NO_META_ABSTRACT = """<!DOCTYPE html>
<html><head>
<meta name="citation_title" content="Attention Is All You Need">
<meta name="citation_author" content="Vaswani, Ashish">
<meta name="citation_date" content="2017/06/12">
</head><body>
<td class="tablecell subjects">Computation and Language (cs.CL)</td>
<blockquote class="abstract mathjax">
  <span class="descriptor">Abstract:</span> The dominant sequence transduction models
  are based on complex recurrent or convolutional neural networks.
</blockquote>
</body></html>
"""

# Some pages emit the attributes in the opposite order.
ABS_HTML_REVERSED_ATTRS = """<!DOCTYPE html>
<html><head>
<meta content="Price DOES Matter!" name="citation_title">
<meta content="Zhang, Xiaokun" name="citation_author">
<meta content="2022/05/09" name="citation_date">
</head><body></body></html>
"""

ATOM_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>Price DOES Matter!</title>
    <summary>Official English abstract.</summary>
    <published>2022-05-09T12:00:00Z</published>
    <author><name>Xiaokun Zhang</name></author>
    <category term="cs.IR" />
  </entry>
</feed>
"""


def _response(text, status_code=200):
    response = MagicMock()
    response.text = text
    response.status_code = status_code
    response.headers = {}
    response.raise_for_status.return_value = None
    return response


def test_abs_page_returns_complete_official_english_metadata():
    with patch('core.downloader._get', return_value=_response(ABS_HTML)):
        result = fetch_arxiv_metadata_official('2205.04181v2')

    assert result['arxiv_id'] == '2205.04181'
    assert result['title'] == (
        'Price DOES Matter! Modeling Price and Interest Preferences'
    )
    assert json.loads(result['authors']) == ['Xiaokun Zhang', 'Bo Xu']
    assert result['abstract'] == 'Session-based recommendation aims to predict items.'
    assert result['year'] == 2022
    assert result['doi'] == '10.1145/3477495.3532043'
    assert result['source'] == 'arXiv [cs.IR, cs.AI]'


def test_abs_page_normalizes_authors_from_last_comma_first():
    with patch('core.downloader._get', return_value=_response(ABS_HTML)):
        result = fetch_arxiv_metadata_official('2205.04181')

    assert json.loads(result['authors']) == ['Xiaokun Zhang', 'Bo Xu']


def test_abs_page_falls_back_to_abstract_blockquote():
    with patch(
        'core.downloader._get', return_value=_response(ABS_HTML_NO_META_ABSTRACT)
    ):
        result = fetch_arxiv_metadata_official('1706.03762')

    assert result['title'] == 'Attention Is All You Need'
    assert result['year'] == 2017
    assert result['abstract'].startswith('The dominant sequence transduction models')
    # The trailing "Abstract:" descriptor must not leak into the stored text.
    assert 'Abstract:' not in result['abstract']
    assert result['source'] == 'arXiv [cs.CL]'


def test_abs_page_accepts_reversed_meta_attribute_order():
    with patch(
        'core.downloader._get', return_value=_response(ABS_HTML_REVERSED_ATTRS)
    ):
        result = fetch_arxiv_metadata_official('2205.04181')

    assert result['title'] == 'Price DOES Matter!'
    assert json.loads(result['authors']) == ['Xiaokun Zhang']
    assert result['year'] == 2022


def test_abs_page_metadata_never_contains_cjk():
    """The invariant this whole fix exists for: English columns stay English."""
    from core.share_parser import contains_cjk

    with patch('core.downloader._get', return_value=_response(ABS_HTML)):
        result = fetch_arxiv_metadata_official('2205.04181')

    assert not contains_cjk(result['title'])
    assert not contains_cjk(result['abstract'])


def test_official_fetch_prefers_abs_page_over_export_api():
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if 'arxiv.org/abs/' in url:
            return _response(ABS_HTML)
        return _response(ATOM_XML)

    with patch('core.downloader._get', side_effect=fake_get):
        result = fetch_arxiv_metadata_official('2205.04181')

    assert calls[0] == 'https://arxiv.org/abs/2205.04181'
    assert not any('export.arxiv.org' in url for url in calls)
    assert result['title'] == (
        'Price DOES Matter! Modeling Price and Interest Preferences'
    )


def test_official_fetch_falls_back_to_export_api_when_abs_page_fails():
    def fake_get(url, **kwargs):
        if 'arxiv.org/abs/' in url:
            raise ValueError('abs page unavailable')
        return _response(ATOM_XML)

    with patch('core.downloader._get', side_effect=fake_get):
        result = fetch_arxiv_metadata_official('2205.04181')

    assert result['title'] == 'Price DOES Matter!'
    assert result['source'] == 'arXiv [cs.IR]'


def test_official_fetch_never_calls_third_party_fallbacks():
    """Requirement: third-party metadata must never masquerade as official."""
    with patch('core.downloader._get', return_value=_response(ABS_HTML)), \
         patch('core.downloader._fetch_arxiv_metadata_s2') as s2, \
         patch('core.downloader._fetch_arxiv_metadata_openalex') as openalex:
        fetch_arxiv_metadata_official('2205.04181')

    s2.assert_not_called()
    openalex.assert_not_called()


def test_abs_page_without_title_raises_and_does_not_fabricate():
    with patch('core.downloader._get', return_value=_response('<html></html>')):
        with pytest.raises(Exception):
            fetch_arxiv_metadata_official('2205.04181')
