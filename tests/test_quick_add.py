"""Quick-add orchestration around parser, official arXiv, and database."""
import json
from unittest.mock import patch

from core.db import add_paper, get_paper_detail
from core.quick_add import (
    confirm_quick_add,
    direct_quick_add,
    direct_quick_add_official,
    prepare_quick_add,
)

RAW_ZH = """价格确实重要

https://papers.cool/arxiv/2205.04181

Authors: 分享页作者

Summary: 这是分享页中的中文摘要。
"""

RAW_EN = """Price DOES Matter!

https://arxiv.org/abs/2205.04181v2

Authors: Xiaokun Zhang, Bo Xu

Summary: Session-based recommendation predicts user choices.
"""

RAW_DIRECT = """价格确实重要

https://papers.cool/arxiv/2205.04181

Authors: Share Author

Summary: 这是分享页中的中文摘要。
"""

META = {
    'arxiv_id': '2205.04181',
    'title': 'Price DOES Matter!',
    'authors': json.dumps(['Xiaokun Zhang', 'Bo Xu']),
    'year': 2022,
    'source': 'arXiv [cs.IR]',
    'abstract': 'Official English abstract.',
    'doi': '10.1145/example',
    'pdf_url': 'https://arxiv.org/pdf/2205.04181.pdf',
}


def test_prepare_builds_bilingual_preview_from_official_metadata():
    with patch('core.quick_add.fetch_arxiv_metadata_official', return_value=META):
        result = prepare_quick_add(RAW_ZH)

    assert result['status'] == 'ready'
    preview = result['preview']
    assert preview['title'] == 'Price DOES Matter!'
    assert preview['title_zh'] == '价格确实重要'
    assert preview['authors'] == ['Xiaokun Zhang', 'Bo Xu']
    assert preview['abstract'] == 'Official English abstract.'
    assert preview['abstract_zh'] == '这是分享页中的中文摘要。'
    assert preview['metadata_source'] == 'official'


def test_prepare_uses_local_english_preview_without_official_api_when_input_is_english():
    with patch('core.quick_add.fetch_arxiv_metadata_official') as fetch:
        result = prepare_quick_add(RAW_EN)

    assert result['status'] == 'ready'
    preview = result['preview']
    assert preview['metadata_source'] == 'local'
    assert preview['title'] == 'Price DOES Matter!'
    assert preview['authors'] == ['Xiaokun Zhang', 'Bo Xu']
    assert preview['abstract'] == 'Session-based recommendation predicts user choices.'
    fetch.assert_not_called()


def test_prepare_can_build_local_preview_when_direct_write_is_enabled():
    """Chinese must land in the *_zh columns; English columns get a placeholder.

    Regression: this used to put the Chinese title/abstract straight into
    ``title``/``abstract``, which is how 79 papers ended up with Chinese in
    the official-English columns and a NULL ``title_zh``.
    """
    with patch('core.quick_add.fetch_arxiv_metadata_official') as fetch:
        result = prepare_quick_add(RAW_ZH, allow_direct_write=True)

    assert result['status'] == 'ready'
    preview = result['preview']
    assert preview['metadata_source'] == 'local'
    assert preview['title'] == '[待补全] 2205.04181'
    assert preview['title_zh'] == '价格确实重要'
    assert preview['abstract'] == ''
    assert preview['abstract_zh'] == '这是分享页中的中文摘要。'
    fetch.assert_not_called()


def test_prepare_checks_duplicate_before_calling_api():
    paper = add_paper(title='Existing', arxiv_id='2205.04181')

    with patch('core.quick_add.fetch_arxiv_metadata_official') as fetch:
        result = prepare_quick_add(RAW_ZH)

    assert result == {'status': 'duplicate', 'paper_id': paper.id}
    fetch.assert_not_called()


def test_prepare_preserves_parsed_data_when_official_api_fails():
    with patch(
        'core.quick_add.fetch_arxiv_metadata_official',
        side_effect=RuntimeError('timeout'),
    ):
        result = prepare_quick_add(RAW_ZH)

    assert result['status'] == 'error'
    assert result['parsed']['raw_text'] == RAW_ZH
    assert 'timeout' in result['message']


def test_confirm_creates_overview_with_official_english_and_chinese_fields():
    with patch('core.quick_add.fetch_arxiv_metadata_official', return_value=META):
        preview = prepare_quick_add(RAW_ZH)['preview']

        result = confirm_quick_add(preview['arxiv_id'], '用户修正中文标题', '用户修正中文摘要')
        detail = get_paper_detail(result['paper_id'])

        assert result['status'] == 'created'
        assert detail['level'] == 'overview'
        assert detail['status'] == 'idle'
        assert detail['title'] == 'Price DOES Matter!'
        assert detail['title_zh'] == '用户修正中文标题'
        assert detail['abstract'] == 'Official English abstract.'
        assert detail['abstract_zh'] == '用户修正中文摘要'
        assert detail['authors_list'] == ['Xiaokun Zhang', 'Bo Xu']


def test_confirm_discards_non_chinese_values_from_chinese_columns():
    with patch('core.quick_add.fetch_arxiv_metadata_official', return_value=META):
        preview = prepare_quick_add(RAW_ZH)['preview']

        result = confirm_quick_add(preview['arxiv_id'], 'English override', 'English summary')
        detail = get_paper_detail(result['paper_id'])

    assert detail['title_zh'] is None
    assert detail['abstract_zh'] is None


def test_confirm_ignores_tampered_browser_english_metadata():
    tampered = dict(META)
    tampered['title'] = 'Tampered browser title'
    with patch('core.quick_add.fetch_arxiv_metadata_official', return_value=META):
        preview = prepare_quick_add(RAW_ZH)['preview']
        preview['title'] = tampered['title']
        result = confirm_quick_add(
            preview['arxiv_id'], '中文标题', '中文摘要'
        )

    assert get_paper_detail(result['paper_id'])['title'] == 'Price DOES Matter!'


def test_quick_add_does_not_submit_tasks_download_or_transition_tracking():
    with patch('core.quick_add.fetch_arxiv_metadata_official', return_value=META), \
         patch('core.tasks.submit') as submit, \
         patch('core.downloader.download_pdf_for_paper') as download, \
         patch('core.db.transition_tracking_task') as transition:
        preview = prepare_quick_add(RAW_ZH)['preview']
        confirm_quick_add(preview['arxiv_id'], '中文标题', '中文摘要')

    submit.assert_not_called()
    download.assert_not_called()
    transition.assert_not_called()


def test_confirm_rechecks_duplicate_at_insert_time():
    with patch('core.quick_add.fetch_arxiv_metadata_official', return_value=META):
        preview = prepare_quick_add(RAW_ZH)['preview']
        existing = add_paper(title='Concurrent insert', arxiv_id='2205.04181')

        result = confirm_quick_add(preview['arxiv_id'], '中文标题', '中文摘要')

    assert result == {'status': 'duplicate', 'paper_id': existing.id}


def test_confirm_can_use_local_preview_without_refetching_official_api():
    local_preview = {
        'share_url': 'https://arxiv.org/abs/2205.04181v2',
        'arxiv_id': '2205.04181',
        'title': 'Price DOES Matter!',
        'title_zh': '',
        'authors': ['Xiaokun Zhang', 'Bo Xu'],
        'abstract': 'Session-based recommendation predicts user choices.',
        'abstract_zh': '',
        'year': None,
        'source': 'arXiv',
        'doi': None,
        'metadata_source': 'local',
    }
    with patch('core.quick_add.fetch_arxiv_metadata_official') as fetch:
        result = confirm_quick_add(
            local_preview['arxiv_id'],
            '中文标题',
            '中文摘要',
            local_preview,
        )
        detail = get_paper_detail(result['paper_id'])

    assert result['status'] == 'created'
    assert detail['title'] == 'Price DOES Matter!'
    assert detail['abstract'] == 'Session-based recommendation predicts user choices.'
    fetch.assert_not_called()


def test_direct_quick_add_writes_local_content_without_fetching_official_api():
    """Direct write keeps Chinese in *_zh and never pollutes English columns."""
    with patch('core.quick_add.fetch_arxiv_metadata_official') as fetch:
        result = direct_quick_add(RAW_DIRECT)
        detail = get_paper_detail(result['paper_id'])

    assert result['status'] == 'created'
    assert detail['title'] == '[待补全] 2205.04181'
    assert detail['title_zh'] == '价格确实重要'
    assert detail['abstract'] is None
    assert detail['abstract_zh'] == '这是分享页中的中文摘要。'
    fetch.assert_not_called()


def test_direct_quick_add_diverts_chinese_to_zh_columns():
    """The invariant the fix exists for: Paper.title/abstract stay official English.

    The placeholder marker is itself Chinese, so it is stripped before checking:
    the only Chinese allowed in ``title`` is the marker, never share content.
    """
    from core.share_parser import contains_cjk

    placeholder = '[待补全]'

    def without_placeholder(value):
        text = (value or '').strip()
        if text.startswith(placeholder):
            text = text[len(placeholder):]
        return text.strip()

    with patch('core.quick_add.fetch_arxiv_metadata_official'):
        result = direct_quick_add(RAW_DIRECT)
        detail = get_paper_detail(result['paper_id'])

    assert not contains_cjk(without_placeholder(detail['title']))
    assert not contains_cjk(detail['abstract'] or '')
    assert detail['title'] != '价格确实重要'
    assert detail['title_zh'] == '价格确实重要'
    assert detail['abstract_zh'] == '这是分享页中的中文摘要。'


def test_direct_quick_add_keeps_english_share_in_english_columns():
    with patch('core.quick_add.fetch_arxiv_metadata_official') as fetch:
        result = direct_quick_add(RAW_EN)
        detail = get_paper_detail(result['paper_id'])

    assert result['status'] == 'created'
    assert detail['title'] == 'Price DOES Matter!'
    assert detail['abstract'] == 'Session-based recommendation predicts user choices.'
    assert detail['title_zh'] is None
    assert detail['abstract_zh'] is None
    fetch.assert_not_called()


def test_direct_quick_add_official_fetches_and_writes_official_metadata():
    with patch('core.quick_add.fetch_arxiv_metadata_official', return_value=META) as fetch:
        result = direct_quick_add_official(RAW_ZH)
        detail = get_paper_detail(result['paper_id'])

    assert result['status'] == 'created'
    assert detail['title'] == 'Price DOES Matter!'
    assert detail['abstract'] == 'Official English abstract.'
    assert detail['title_zh'] == '价格确实重要'
    assert detail['abstract_zh'] == '这是分享页中的中文摘要。'
    fetch.assert_called_once()
