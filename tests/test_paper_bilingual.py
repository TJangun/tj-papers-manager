"""Bilingual Paper persistence, search, and duplicate-safe insertion."""
import json

from core.db import (
    add_paper,
    create_overview_paper_if_missing,
    get_paper_by_arxiv_id,
    get_paper_detail,
    list_papers,
)


def test_paper_detail_exposes_chinese_title():
    paper = add_paper(
        title='Official English Title',
        title_zh='官方中文标题',
        abstract='English abstract',
        abstract_zh='中文摘要',
    )

    detail = get_paper_detail(paper.id)

    assert detail['title'] == 'Official English Title'
    assert detail['title_zh'] == '官方中文标题'


def test_search_matches_chinese_title_and_abstract():
    add_paper(
        title='Session-based Recommendation',
        title_zh='基于会话的推荐',
        abstract='Official abstract',
        abstract_zh='价格偏好影响购买决策',
    )

    assert [p['title'] for p in list_papers(search='会话')] == [
        'Session-based Recommendation'
    ]
    assert [p['title'] for p in list_papers(search='购买决策')] == [
        'Session-based Recommendation'
    ]


def test_get_paper_by_arxiv_id_returns_serializable_detail():
    paper = add_paper(title='Existing', arxiv_id='2205.04181')

    result = get_paper_by_arxiv_id('2205.04181')

    assert result['id'] == paper.id
    assert result['arxiv_id'] == '2205.04181'


def test_create_overview_paper_if_missing_is_idempotent():
    values = {
        'title': 'Price DOES Matter!',
        'title_zh': '价格确实重要',
        'authors': json.dumps(['Xiaokun Zhang'], ensure_ascii=False),
        'abstract': 'Official abstract.',
        'abstract_zh': '中文摘要。',
        'source': 'arXiv [cs.IR]',
    }

    first_id, first_created = create_overview_paper_if_missing(
        '2205.04181', **values
    )
    second_id, second_created = create_overview_paper_if_missing(
        '2205.04181', **values
    )

    assert first_created is True
    assert second_created is False
    assert second_id == first_id
    assert get_paper_detail(first_id)['level'] == 'overview'
    assert get_paper_detail(first_id)['status'] == 'idle'


def test_versioned_existing_id_blocks_canonical_duplicate():
    add_paper(title='Existing versioned row', arxiv_id='2205.04181v2')

    result = get_paper_by_arxiv_id('2205.04181')

    assert result['title'] == 'Existing versioned row'
