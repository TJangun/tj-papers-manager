"""Backfill official English metadata for papers holding Chinese in ``title``.

Repair path for the 79 papers written by the old direct-write flow, which put
the Chinese share title/abstract into the English columns and left ``title_zh``
NULL.
"""
import json
from unittest.mock import patch

from core.backfill import (
    backfill_all,
    find_papers_needing_english_metadata,
    needs_backfill,
)
from core.db import add_paper, get_paper_detail

META = {
    'arxiv_id': '2205.04181',
    'title': 'Price DOES Matter! Modeling Price and Interest Preferences',
    'authors': json.dumps(['Xiaokun Zhang', 'Bo Xu']),
    'year': 2022,
    'source': 'arXiv [cs.IR]',
    'abstract': 'Official English abstract.',
    'doi': '10.1145/3477495.3532043',
}


# ── predicate ────────────────────────────────────────────────────────────

def test_needs_backfill_detects_chinese_title():
    assert needs_backfill('价格确实重要', '2205.04181', 2022) is True


def test_needs_backfill_detects_placeholder_title():
    assert needs_backfill('[待补全] 2205.04181', '2205.04181', 2022) is True


def test_needs_backfill_ignores_healthy_english_paper():
    assert needs_backfill('Price DOES Matter!', '2205.04181', 2022) is False


def test_needs_backfill_detects_missing_year():
    """Official English title but no year is still incomplete metadata."""
    assert needs_backfill('Price DOES Matter!', '2205.04181', None) is True


def test_needs_backfill_requires_arxiv_id():
    assert needs_backfill('价格确实重要', '') is False
    assert needs_backfill('价格确实重要', None) is False


# ── candidate selection ──────────────────────────────────────────────────

def test_finds_only_damaged_papers():
    add_paper(title='价格确实重要', arxiv_id='2205.04181')
    add_paper(title='Price DOES Matter!', title_zh='价格确实重要',
              arxiv_id='2205.04182', year=2022)
    add_paper(title='中文标题但没有 arXiv ID')

    rows = find_papers_needing_english_metadata()

    assert [row['arxiv_id'] for row in rows] == ['2205.04181']


def test_finds_english_paper_missing_only_year():
    add_paper(title='PRECISE: Reducing the Bias of LLM Evaluations',
              arxiv_id='2601.18777')
    add_paper(title='Already Complete', arxiv_id='2601.18778', year=2026)

    rows = find_papers_needing_english_metadata()

    assert [row['arxiv_id'] for row in rows] == ['2601.18777']


# ── repair ───────────────────────────────────────────────────────────────

def test_backfill_moves_chinese_to_title_zh_and_fills_english():
    paper = add_paper(title='价格确实重要', arxiv_id='2205.04181',
                      source='arXiv')

    with patch('core.backfill.fetch_arxiv_metadata_official',
               return_value=META):
        summary = backfill_all(apply=True)

    detail = get_paper_detail(paper.id)
    assert summary['updated'] == 1
    assert summary['failed'] == 0
    assert detail['title'] == (
        'Price DOES Matter! Modeling Price and Interest Preferences'
    )
    assert detail['title_zh'] == '价格确实重要'
    assert detail['abstract'] == 'Official English abstract.'
    assert detail['year'] == 2022
    assert detail['authors_list'] == ['Xiaokun Zhang', 'Bo Xu']
    assert detail['doi'] == '10.1145/3477495.3532043'
    assert detail['source'] == 'arXiv [cs.IR]'


def test_backfill_fills_year_for_english_paper_without_parking_title_zh():
    paper = add_paper(title='PRECISE: Reducing the Bias of LLM Evaluations',
                      arxiv_id='2205.04181')

    with patch('core.backfill.fetch_arxiv_metadata_official',
               return_value=META):
        summary = backfill_all(apply=True)

    detail = get_paper_detail(paper.id)
    assert summary['updated'] == 1
    assert detail['year'] == 2022
    assert detail['title_zh'] is None  # nothing Chinese to park


def test_backfill_does_not_overwrite_existing_chinese_title():
    paper = add_paper(title='价格确实重要', title_zh='用户修正过的中文标题',
                      arxiv_id='2205.04181')

    with patch('core.backfill.fetch_arxiv_metadata_official',
               return_value=META):
        backfill_all(apply=True)

    assert get_paper_detail(paper.id)['title_zh'] == '用户修正过的中文标题'


def test_backfill_dry_run_neither_fetches_nor_writes():
    paper = add_paper(title='价格确实重要', arxiv_id='2205.04181')

    with patch('core.backfill.fetch_arxiv_metadata_official') as fetch:
        summary = backfill_all(apply=False)

    detail = get_paper_detail(paper.id)
    assert summary['dry_run'] is True
    assert summary['total'] == 1
    assert detail['title'] == '价格确实重要'
    assert detail['title_zh'] is None
    fetch.assert_not_called()


def test_backfill_keeps_chinese_title_when_fetch_fails():
    paper = add_paper(title='价格确实重要', arxiv_id='2205.04181')

    with patch('core.backfill.fetch_arxiv_metadata_official',
               side_effect=RuntimeError('arXiv 持续限流')):
        summary = backfill_all(apply=True)

    detail = get_paper_detail(paper.id)
    assert summary['failed'] == 1
    assert summary['updated'] == 0
    assert detail['title'] == '价格确实重要'
    assert '限流' in summary['results'][0]['error']


def test_backfill_reports_placeholder_english_title_that_stays_placeholder():
    """If the fetch yields nothing usable the paper must still be listed."""
    paper = add_paper(title='[待补全] 2205.04181', arxiv_id='2205.04181')

    with patch('core.backfill.fetch_arxiv_metadata_official',
               return_value=META):
        summary = backfill_all(apply=True)

    assert summary['updated'] == 1
    assert get_paper_detail(paper.id)['title'] == (
        'Price DOES Matter! Modeling Price and Interest Preferences'
    )


def test_backfill_limit_caps_the_batch():
    add_paper(title='第一篇中文', arxiv_id='2205.04181')
    add_paper(title='第二篇中文', arxiv_id='2205.04182')

    with patch('core.backfill.fetch_arxiv_metadata_official',
               return_value=META):
        summary = backfill_all(apply=True, limit=1)

    assert summary['total'] == 1
    assert summary['updated'] == 1
