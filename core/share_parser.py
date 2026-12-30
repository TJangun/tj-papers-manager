"""Parse papers.cool share text into bilingual quick-add fields."""
import re

from core.arxiv import normalize_arxiv_id

CJK_RE = re.compile(r'[㐀-䶿一-鿿]')
ARXIV_URL_RE = re.compile(
    r'https?://(?:www\.)?(?:papers\.cool/arxiv|arxiv\.org/abs)/'
    r'(?P<arxiv_id>\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})'
    r'(?:v\d+)?(?:\?[^\s]*)?',
    re.IGNORECASE,
)
AUTHORS_RE = re.compile(
    r'^\s*Authors\s*:\s*(.*?)(?=^\s*Summary\s*:|\Z)',
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)
SUMMARY_RE = re.compile(
    r'^\s*Summary\s*:\s*(.*)\Z',
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)


def contains_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text or ''))


def _normalize_block(value: str) -> str:
    lines = [line.strip() for line in (value or '').splitlines()]
    normalized = '\n'.join(lines).strip()
    return re.sub(r'\n{3,}', '\n\n', normalized)


def parse_share_text(raw: str) -> dict:
    original = raw or ''
    normalized = original.replace('\r\n', '\n').replace('\r', '\n').strip()
    nonempty_lines = [line.strip() for line in normalized.splitlines()
                      if line.strip()]
    share_title = nonempty_lines[0] if nonempty_lines else ''

    url_match = ARXIV_URL_RE.search(normalized)
    share_url = url_match.group(0) if url_match else ''
    arxiv_id = normalize_arxiv_id(
        url_match.group('arxiv_id') if url_match else ''
    )

    authors_match = AUTHORS_RE.search(normalized)
    authors_blob = ' '.join(authors_match.group(1).split()) \
        if authors_match else ''
    share_authors = [author.strip() for author in authors_blob.split(',')
                     if author.strip()]

    summary_match = SUMMARY_RE.search(normalized)
    share_summary = _normalize_block(
        summary_match.group(1) if summary_match else ''
    )

    errors = {}
    if not arxiv_id:
        errors['arxiv_id'] = '未识别到有效的 arXiv 链接'

    return {
        'ok': not errors,
        'errors': errors,
        'raw_text': original,
        'share_title': share_title,
        'share_url': share_url,
        'arxiv_id': arxiv_id,
        'share_authors': share_authors,
        'share_summary': share_summary,
        'title_zh': share_title if contains_cjk(share_title) else '',
        'abstract_zh': share_summary if contains_cjk(share_summary) else '',
    }
