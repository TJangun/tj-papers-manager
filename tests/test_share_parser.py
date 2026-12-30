"""Parsing papers.cool/arXiv share text without network access."""
import pytest

from core.arxiv import normalize_arxiv_id
from core.share_parser import contains_cjk, parse_share_text


CHINESE_SHARE = """价格确实重要：建模会话推荐中的价格和兴趣偏好

https://papers.cool/arxiv/2205.04181v2?source=share

Authors: Xiaokun Zhang, Bo Xu, Liang Yang

Summary: 基于会话的推荐根据匿名用户的短行为序列预测其购买偏好。

本文同时建模价格偏好与兴趣偏好。
"""


def test_parse_chinese_share_maps_only_chinese_fields():
    result = parse_share_text(CHINESE_SHARE)

    assert result['ok'] is True
    assert result['arxiv_id'] == '2205.04181'
    assert result['share_url'].startswith('https://papers.cool/arxiv/')
    assert result['share_authors'] == ['Xiaokun Zhang', 'Bo Xu', 'Liang Yang']
    assert result['title_zh'].startswith('价格确实重要')
    assert '同时建模' in result['abstract_zh']


def test_pure_english_share_does_not_fill_chinese_fields():
    result = parse_share_text("""Price DOES Matter!
https://arxiv.org/abs/2205.04181
Authors: Xiaokun Zhang, Bo Xu
Summary: Session-based recommendation predicts user choices.
""")

    assert result['ok'] is True
    assert result['title_zh'] == ''
    assert result['abstract_zh'] == ''


@pytest.mark.parametrize(
    'title,summary,expected_title,expected_abstract',
    [
        ('中文标题', 'English summary.', True, False),
        ('English title', '中文摘要。', False, True),
        ('English 中文', 'Mixed 中英文 summary.', True, True),
    ],
)
def test_title_and_summary_language_are_detected_independently(
        title, summary, expected_title, expected_abstract):
    result = parse_share_text(
        f'{title}\r\n\r\nhttps://papers.cool/arxiv/2205.04181\r\n'
        f'\r\nSummary: {summary}'
    )
    assert bool(result['title_zh']) is expected_title
    assert bool(result['abstract_zh']) is expected_abstract


def test_missing_arxiv_url_returns_field_error_and_preserves_input():
    raw = '只有中文标题\n\nSummary: 只有中文摘要'
    result = parse_share_text(raw)

    assert result['ok'] is False
    assert result['raw_text'] == raw
    assert result['errors']['arxiv_id'] == '未识别到有效的 arXiv 链接'


def test_normalize_arxiv_id_accepts_new_and_legacy_ids():
    assert normalize_arxiv_id('2205.04181v3') == '2205.04181'
    assert normalize_arxiv_id('hep-th/9901001v2') == 'hep-th/9901001'
    assert normalize_arxiv_id('not-an-id') == ''


def test_contains_cjk_uses_explicit_cjk_ranges():
    assert contains_cjk('中文') is True
    assert contains_cjk('English only') is False


def test_field_labels_tolerate_paste_whitespace():
    result = parse_share_text(
        '中文标题\nhttps://papers.cool/arxiv/2205.04181\n'
        '  Authors : A, B\n  Summary : 中文摘要'
    )
    assert result['share_authors'] == ['A', 'B']
    assert result['abstract_zh'] == '中文摘要'
