"""Application service for bilingual paper quick add."""
import json
from typing import List, Optional, Tuple

from core.db import (
    create_overview_paper_for_doi_if_missing,
    create_overview_paper_if_missing,
    get_paper_by_arxiv_id,
    get_paper_by_doi,
)
from core.downloader import fetch_arxiv_metadata_official, fetch_crossref_metadata
from core.arxiv import normalize_arxiv_id
from core.doi import normalize_doi
from core.share_parser import contains_cjk, parse_share_text

# Marks a paper whose official English title is still unknown. `Paper.title` is
# NOT NULL and contractually English, so a placeholder is preferable to writing
# Chinese there; `core.backfill` finds these rows again.
PLACEHOLDER_PREFIX = '[待补全]'


def _optional_chinese(value: Optional[str], primary: Optional[str] = None) -> Optional[str]:
    cleaned = (value or '').strip()
    if not cleaned or not contains_cjk(cleaned):
        return None
    primary_clean = (primary or '').strip()
    if primary_clean and cleaned == primary_clean:
        return None
    return cleaned


def _split_english_and_chinese(value: Optional[str]) -> Tuple[str, str]:
    """Split share text so Chinese never lands in an English-only column."""
    cleaned = (value or '').strip()
    if contains_cjk(cleaned):
        return '', cleaned
    return cleaned, ''



def _coerce_authors(value) -> List[str]:
    if isinstance(value, list):
        authors = value
    else:
        try:
            authors = json.loads(value or '[]')
        except (TypeError, ValueError):
            authors = []
    if not isinstance(authors, list):
        return []
    cleaned: List[str] = []
    for author in authors:
        if author is None:
            continue
        name = str(author).strip()
        if name:
            cleaned.append(name)
    return cleaned


def _can_use_local_english_preview(parsed: dict) -> bool:
    return (
        not parsed.get('title_zh')
        and not parsed.get('abstract_zh')
        and bool((parsed.get('share_title') or '').strip())
        and bool((parsed.get('share_summary') or '').strip())
        and bool(parsed.get('share_authors'))
    )


def _build_local_preview(parsed: dict) -> dict:
    """Network-free preview that keeps Chinese out of the English columns.

    ``Paper.title`` / ``Paper.abstract`` are contractually official English, so
    Chinese share text is diverted to ``title_zh`` / ``abstract_zh`` and a
    placeholder title stands in until ``core.backfill`` fetches the real one.
    """
    arxiv_id = normalize_arxiv_id(parsed.get('arxiv_id') or '')
    title, title_zh_from_share = _split_english_and_chinese(parsed.get('share_title'))
    abstract, abstract_zh_from_share = _split_english_and_chinese(
        parsed.get('share_summary')
    )
    if not title:
        title = f'{PLACEHOLDER_PREFIX} {arxiv_id}'.strip()

    return {
        'share_url': parsed['share_url'],
        'arxiv_id': arxiv_id,
        'title': title,
        'title_zh': parsed.get('title_zh') or title_zh_from_share,
        'authors': _coerce_authors(parsed.get('share_authors')),
        'abstract': abstract,
        'abstract_zh': parsed.get('abstract_zh') or abstract_zh_from_share,
        'year': None,
        'source': 'arXiv',
        'doi': None,
        'metadata_source': 'local',
    }


def _build_official_preview(parsed: dict, metadata: dict) -> dict:
    return {
        'share_url': parsed['share_url'],
        'arxiv_id': normalize_arxiv_id(metadata.get('arxiv_id') or parsed['arxiv_id']),
        'title': (metadata.get('title') or '').strip(),
        'title_zh': parsed['title_zh'],
        'authors': _coerce_authors(metadata.get('authors')),
        'abstract': (metadata.get('abstract') or '').strip(),
        'abstract_zh': parsed['abstract_zh'],
        'year': metadata.get('year'),
        'source': metadata.get('source') or 'arXiv',
        'doi': metadata.get('doi'),
        'metadata_source': 'official',
    }


def prepare_quick_add(raw_text: str, allow_direct_write: bool = False,
                      force_official: bool = False) -> dict:
    parsed = parse_share_text(raw_text)
    if not parsed['ok']:
        return {
            'status': 'invalid',
            'errors': parsed['errors'],
            'parsed': parsed,
        }

    existing = get_paper_by_arxiv_id(parsed['arxiv_id'])
    if existing:
        return {'status': 'duplicate', 'paper_id': existing['id']}

    if allow_direct_write:
        if not (parsed.get('share_title') or '').strip():
            return {
                'status': 'error',
                'message': '直接写入需要有效的标题',
                'parsed': parsed,
            }
        return {'status': 'ready', 'preview': _build_local_preview(parsed)}

    if not force_official and _can_use_local_english_preview(parsed):
        return {'status': 'ready', 'preview': _build_local_preview(parsed)}

    try:
        metadata = fetch_arxiv_metadata_official(parsed['arxiv_id'])
    except Exception as exc:
        return {
            'status': 'error',
            'message': str(exc),
            'parsed': parsed,
        }

    preview = _build_official_preview(parsed, metadata)
    if not preview['arxiv_id'] or not preview['title']:
        return {
            'status': 'error',
            'message': 'arXiv 官方元数据缺少有效 ID 或标题',
            'parsed': parsed,
        }
    return {'status': 'ready', 'preview': preview}


def direct_quick_add(raw_text: str) -> dict:
    prepared = prepare_quick_add(
        raw_text, allow_direct_write=True, force_official=False
    )
    if prepared.get('status') != 'ready':
        return prepared
    preview = prepared['preview']
    return confirm_quick_add(
        preview['arxiv_id'],
        preview.get('title_zh') or preview['title'],
        preview.get('abstract_zh') or preview['abstract'],
        preview,
    )


def direct_quick_add_official(raw_text: str) -> dict:
    prepared = prepare_quick_add(
        raw_text, allow_direct_write=False, force_official=True
    )
    if prepared.get('status') != 'ready':
        return prepared
    preview = prepared['preview']
    return confirm_quick_add(
        preview['arxiv_id'],
        preview.get('title_zh') or preview['title'],
        preview.get('abstract_zh') or preview['abstract'],
        preview,
    )


def _select_confirm_metadata(arxiv_id: str,
                             preview: Optional[dict]) -> dict:
    if isinstance(preview, dict):
        metadata_source = preview.get('metadata_source')
        if metadata_source == 'local':
            title = (preview.get('title') or '').strip()
            abstract = (preview.get('abstract') or '').strip() or None
            if contains_cjk(title):
                # Last line of defence before the DB write: a local preview may
                # have been tampered with by the browser, but Chinese must never
                # reach Paper.title.
                title = f'{PLACEHOLDER_PREFIX} {arxiv_id}'.strip()
            if contains_cjk(abstract or ''):
                abstract = None
            if not title:
                raise ValueError('本地预览缺少有效标题')
            return {
                'title': title,
                'authors': _coerce_authors(preview.get('authors')),
                'year': preview.get('year'),
                'source': (preview.get('source') or 'arXiv').strip() or 'arXiv',
                'abstract': abstract,
                'doi': (preview.get('doi') or '').strip() or None,
            }
        if metadata_source == 'official':
            title = (preview.get('title') or '').strip()
            if not title:
                raise ValueError('官方预览缺少有效标题')
            return {
                'title': title,
                'authors': _coerce_authors(preview.get('authors')),
                'year': preview.get('year'),
                'source': (preview.get('source') or 'arXiv').strip() or 'arXiv',
                'abstract': (preview.get('abstract') or '').strip() or None,
                'doi': (preview.get('doi') or '').strip() or None,
            }

    metadata = fetch_arxiv_metadata_official(arxiv_id)
    return {
        'title': (metadata.get('title') or '').strip(),
        'authors': _coerce_authors(metadata.get('authors')),
        'year': metadata.get('year'),
        'source': (metadata.get('source') or 'arXiv').strip() or 'arXiv',
        'abstract': (metadata.get('abstract') or '').strip() or None,
        'doi': (metadata.get('doi') or '').strip() or None,
    }


def confirm_quick_add(arxiv_id: str,
                      title_zh: Optional[str],
                      abstract_zh: Optional[str],
                      preview: Optional[dict] = None) -> dict:
    clean_id = normalize_arxiv_id(arxiv_id)
    if not clean_id:
        return {'status': 'invalid', 'message': '预览缺少有效的 arXiv ID'}

    existing = get_paper_by_arxiv_id(clean_id)
    if existing:
        return {'status': 'duplicate', 'paper_id': existing['id']}

    try:
        metadata = _select_confirm_metadata(clean_id, preview)
        paper_id, created = create_overview_paper_if_missing(
            clean_id,
            title=metadata['title'],
            title_zh=_optional_chinese(title_zh, metadata['title']),
            authors=json.dumps(metadata['authors'], ensure_ascii=False),
            year=metadata['year'],
            source=metadata['source'],
            doi=metadata['doi'],
            abstract=metadata['abstract'],
            abstract_zh=_optional_chinese(abstract_zh, metadata['abstract']),
        )
    except Exception as exc:
        return {'status': 'error', 'message': str(exc)}

    if not created:
        return {'status': 'duplicate', 'paper_id': paper_id}
    return {'status': 'created', 'paper_id': paper_id}


def confirm_doi_add(doi: str) -> dict:
    """Add an overview paper by DOI, mirroring ``confirm_quick_add``'s contract.

    Metadata comes from Crossref. ACM deposits carry no abstract, so
    ``Paper.abstract`` is legitimately left empty for DOI-added papers.
    """
    clean = normalize_doi(doi)
    if not clean:
        return {'status': 'invalid', 'message': '无效的 DOI'}

    existing = get_paper_by_doi(clean)
    if existing:
        return {'status': 'duplicate', 'paper_id': existing['id']}

    try:
        metadata = fetch_crossref_metadata(clean)
    except Exception as exc:
        return {'status': 'error', 'message': str(exc)}

    title = (metadata.get('title') or '').strip()
    # `Paper.title` is contractually English, the same rule the arXiv path keeps.
    if not title or contains_cjk(title):
        return {'status': 'error', 'message': 'Crossref 元数据缺少可用的英文标题'}

    try:
        paper_id, created = create_overview_paper_for_doi_if_missing(
            clean,
            title=title,
            authors=json.dumps(_coerce_authors(metadata.get('authors')),
                               ensure_ascii=False),
            year=metadata.get('year'),
            source=(metadata.get('venue') or '').strip() or None,
            abstract=(metadata.get('abstract') or '').strip() or None,
        )
    except Exception as exc:
        return {'status': 'error', 'message': str(exc)}

    if not created:
        return {'status': 'duplicate', 'paper_id': paper_id}
    return {'status': 'created', 'paper_id': paper_id}
