"""Official-only arXiv Atom metadata parsing."""
import json
from unittest.mock import MagicMock, patch

import pytest

from core.downloader import _get, fetch_arxiv_metadata_official

ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <title>Price DOES Matter!</title>
    <summary>Official English abstract.</summary>
    <published>2022-05-09T12:00:00Z</published>
    <author><name>Xiaokun Zhang</name></author>
    <author><name>Bo Xu</name></author>
    <category term="cs.IR" />
    <arxiv:doi>10.1145/example</arxiv:doi>
  </entry>
</feed>
"""


def _response(xml):
    response = MagicMock()
    response.text = xml
    response.status_code = 200
    response.headers = {}
    response.raise_for_status.return_value = None
    return response


def test_official_fetch_returns_normalized_english_metadata():
    with patch('core.downloader._get', return_value=_response(ATOM)):
        result = fetch_arxiv_metadata_official('2205.04181v2')

    assert result['arxiv_id'] == '2205.04181'
    assert result['title'] == 'Price DOES Matter!'
    assert json.loads(result['authors']) == ['Xiaokun Zhang', 'Bo Xu']
    assert result['abstract'] == 'Official English abstract.'
    assert result['year'] == 2022
    assert result['source'] == 'arXiv [cs.IR]'
    assert result['doi'] == '10.1145/example'


def test_official_fetch_rejects_response_without_title():
    xml = ATOM.replace('<title>Price DOES Matter!</title>', '<title> </title>')
    with patch('core.downloader._get', return_value=_response(xml)):
        with pytest.raises(ValueError, match='标题'):
            fetch_arxiv_metadata_official('2205.04181')


def test_official_fetch_rejects_feed_without_entry():
    with patch('core.downloader._get', return_value=_response(
        '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
    )):
        with pytest.raises(ValueError, match='未找到'):
            fetch_arxiv_metadata_official('2205.04181')


def test_official_fetch_rejects_malformed_xml():
    with patch('core.downloader._get', return_value=_response('<feed>')):
        with pytest.raises(Exception):
            fetch_arxiv_metadata_official('2205.04181')


def test_official_fetch_rate_limit_exhaustion_does_not_sleep_in_test():
    response = _response('Rate exceeded')
    with patch('core.downloader._get', return_value=response), \
         patch('core.downloader.time.sleep') as sleep:
        with pytest.raises(Exception, match='持续限流'):
            fetch_arxiv_metadata_official('2205.04181')
    assert sleep.call_count == 3


def test_official_fetch_propagates_timeout():
    with patch(
        'core.downloader._get', side_effect=TimeoutError('timeout')
    ):
        with pytest.raises(TimeoutError, match='timeout'):
            fetch_arxiv_metadata_official('2205.04181')


def test_get_does_not_retry_real_429():
    """Retrying a 429 only deepens arXiv's penalty window."""
    response = _response('Rate exceeded.')
    response.status_code = 429
    client = MagicMock()
    client.__enter__.return_value.get.return_value = response

    with patch('core.downloader.httpx.Client', return_value=client):
        result = _get('https://export.arxiv.org/api/query?id_list=2205.04181')

    assert result is response
    assert client.__enter__.return_value.get.call_count == 1


def test_official_fetch_real_429_fails_fast_without_sleeping():
    """A real HTTP 429 must surface quickly instead of blocking for minutes.

    Regression: the old path burned ~122s (three 60s-timeout attempts plus
    backoff) and then raised, which timed out the Dash callback that called it.
    """
    response = _response('Rate exceeded.')
    response.status_code = 429

    with patch('core.downloader._get', return_value=response), \
         patch('core.downloader.time.sleep') as sleep:
        with pytest.raises(Exception, match='限流'):
            fetch_arxiv_metadata_official('2205.04181')

    assert sleep.call_count == 0
