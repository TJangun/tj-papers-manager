"""Repair papers whose English metadata columns hold Chinese share text.

The pre-fix direct-write flow stored the Chinese share title/abstract in
``Paper.title`` / ``Paper.abstract`` and left ``title_zh`` NULL. This module
finds those rows and replaces the English columns with official arXiv metadata,
parking the Chinese in ``title_zh``.
"""
import json
import logging
from typing import Callable, List, Optional

import core.db as db
from core.downloader import fetch_arxiv_metadata_official
from core.quick_add import PLACEHOLDER_PREFIX
from core.share_parser import contains_cjk

logger = logging.getLogger(__name__)


def needs_backfill(title: Optional[str], arxiv_id: Optional[str],
                   year: Optional[int] = None) -> bool:
    """True when a paper has an arXiv ID but is missing official English data."""
    if not (arxiv_id or '').strip():
        return False
    if not year:
        return True
    cleaned = (title or '').strip()
    return contains_cjk(cleaned) or cleaned.startswith(PLACEHOLDER_PREFIX)


def find_papers_needing_english_metadata() -> List[dict]:
    """Rows whose English columns still need official metadata."""
    return [
        row for row in db.list_papers_with_arxiv_id()
        if needs_backfill(row.get('title'), row.get('arxiv_id'), row.get('year'))
    ]


def _resolve_fetch(fetch_metadata: Optional[Callable]) -> Callable:
    # Resolve at call time so callers and tests can patch the module attribute.
    return fetch_metadata or fetch_arxiv_metadata_official


def _authors_json(value) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value or [], ensure_ascii=False)


def _english_values(metadata: dict) -> dict:
    """Only non-empty, non-Chinese official fields are written back."""
    values = {}

    title = (metadata.get('title') or '').strip()
    if title and not contains_cjk(title):
        values['title'] = title

    abstract = (metadata.get('abstract') or '').strip()
    if abstract:
        values['abstract'] = abstract

    if metadata.get('year'):
        values['year'] = metadata['year']

    authors = metadata.get('authors')
    if authors:
        values['authors'] = _authors_json(authors)

    source = (metadata.get('source') or '').strip()
    if source:
        values['source'] = source

    doi = (metadata.get('doi') or '').strip()
    if doi:
        values['doi'] = doi

    return values


def backfill_paper(row: dict, fetch_metadata: Optional[Callable] = None,
                   apply: bool = False) -> dict:
    """Repair one paper. With ``apply=False`` nothing is fetched or written."""
    result = {
        'id': row.get('id'),
        'arxiv_id': row.get('arxiv_id'),
        'old_title': row.get('title'),
        'new_title': None,
        'status': 'pending',
        'error': None,
    }
    if not apply:
        return result

    # Park the Chinese title first, so it survives even if the fetch fails.
    old_title = (row.get('title') or '').strip()
    if old_title and contains_cjk(old_title) \
            and not (row.get('title_zh') or '').strip():
        db.update_paper(row['id'], title_zh=old_title)

    try:
        metadata = _resolve_fetch(fetch_metadata)(row['arxiv_id'])
    except Exception as exc:
        logger.warning(f'论文 {row.get("id")} 英文元数据补全失败: {exc}')
        result['status'] = 'failed'
        result['error'] = str(exc)
        return result

    values = _english_values(metadata)
    if 'title' not in values:
        result['status'] = 'failed'
        result['error'] = '官方元数据缺少可用的英文标题'
        return result

    db.update_paper(row['id'], **values)
    result['status'] = 'updated'
    result['new_title'] = values['title']
    return result


def backfill_all(apply: bool = False, limit: Optional[int] = None,
                 fetch_metadata: Optional[Callable] = None,
                 on_result: Optional[Callable] = None) -> dict:
    """Repair every damaged paper; returns a summary plus per-paper results."""
    rows = find_papers_needing_english_metadata()
    if limit is not None:
        rows = rows[:limit]

    results = []
    for row in rows:
        result = backfill_paper(row, fetch_metadata=fetch_metadata, apply=apply)
        results.append(result)
        if on_result is not None:
            on_result(result)

    return {
        'dry_run': not apply,
        'total': len(results),
        'updated': sum(1 for r in results if r['status'] == 'updated'),
        'failed': sum(1 for r in results if r['status'] == 'failed'),
        'pending': sum(1 for r in results if r['status'] == 'pending'),
        'results': results,
    }
