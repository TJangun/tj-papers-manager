from core.arxiv import extract_arxiv_ids, normalize_arxiv_id


def test_normalizes_modern_and_legacy_versioned_ids():
    assert normalize_arxiv_id('arXiv:2205.04181v3') == '2205.04181'
    assert normalize_arxiv_id('https://arxiv.org/abs/hep-th/9901001v2') == 'hep-th/9901001'
    assert normalize_arxiv_id('not-an-id') == ''


def test_extracts_ids_from_markdown_table_in_order():
    text = """| # | 论文 | arXiv ID | 首次提交 |
|---|---|---|---|
| 1 | Deep Interest Network for CTR Prediction（DIN） | `1706.06978` | 2017-06-21 |
| 2 | Neural Collaborative Filtering（NCF） | `1708.05031` | 2017-08-16 |
| 3 | DeepFM | `1703.04247` | 2017-03-13 |"""

    ids, rejected = extract_arxiv_ids(text)

    assert ids == ['1706.06978', '1708.05031', '1703.04247']
    assert rejected == []


def test_extracts_ids_from_urls_prefixes_and_version_suffixes():
    text = (
        'https://arxiv.org/abs/1706.06978v4\n'
        'http://export.arxiv.org/pdf/1708.05031\n'
        'arXiv: 1703.04247v1\n'
    )

    ids, rejected = extract_arxiv_ids(text)

    assert ids == ['1706.06978', '1708.05031', '1703.04247']
    assert rejected == []


def test_extracts_legacy_style_ids():
    ids, rejected = extract_arxiv_ids('hep-th/9901001 and math.GT/0309136v2')

    assert ids == ['hep-th/9901001', 'math.GT/0309136']
    assert rejected == []


def test_deduplicates_ids_preserving_first_appearance_order():
    text = '1708.05031, 1706.06978 / 1708.05031\narXiv:1706.06978'

    ids, _ = extract_arxiv_ids(text)

    assert ids == ['1708.05031', '1706.06978']


def test_reports_near_miss_tokens_as_rejected():
    ids, rejected = extract_arxiv_ids('1706.069 (typo) 与 1706.0697 (ok)')

    assert ids == ['1706.0697']
    assert rejected == ['1706.069']


def test_ignores_plain_decimals_and_years():
    ids, rejected = extract_arxiv_ids('精度 2024.12345，年份 2017，占比 0.1234')

    assert ids == []
    assert rejected == []


def test_returns_empty_lists_for_text_without_ids():
    assert extract_arxiv_ids('') == ([], [])
    assert extract_arxiv_ids('cs.IR 推荐系统 论文列表') == ([], [])
