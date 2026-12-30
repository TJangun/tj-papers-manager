"""Canonical arXiv identifier parsing shared by all entry points."""
import re
from typing import List, Tuple

ARXIV_ID_RE = re.compile(
    r'^(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$',
    re.IGNORECASE,
)

# Loose, ID-shaped candidates scanned out of free text. Deliberately wider than
# ARXIV_ID_RE so typos still surface as near misses instead of vanishing:
#   * modern IDs require a real YYMM prefix (month 01-12), so plain decimals
#     such as ``2024.12345`` are never mistaken for an identifier;
#   * the digit count after the dot is 3-6 (valid: 4-5);
#   * legacy archives must carry exactly 7 digits, which keeps the ``abs`` /
#     ``pdf`` segments of arxiv.org URLs from matching;
#   * a trailing ``vN`` is tolerated and stripped later.
_CANDIDATE_RE = re.compile(
    r'(?:\d{2}(?:0[1-9]|1[0-2])\.\d{3,6}|[a-z-]{2,}(?:\.[A-Za-z]{2})?/\d{7})(?:v\d+)?',
    re.IGNORECASE,
)


def normalize_arxiv_id(raw: str) -> str:
    value = (raw or '').strip()
    value = re.sub(r'^arxiv:\s*', '', value, flags=re.IGNORECASE)
    value = re.sub(
        r'^https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/', '', value,
        flags=re.IGNORECASE,
    )
    value = value.split('?', 1)[0].strip('/')
    if value.lower().endswith('.pdf'):
        value = value[:-4]
    if not ARXIV_ID_RE.match(value):
        return ''
    return re.sub(r'v\d+$', '', value, flags=re.IGNORECASE)


def extract_arxiv_ids(text: str) -> Tuple[List[str], List[str]]:
    """Scan free text for arXiv IDs, tolerating the messy ways people paste them.

    Accepts bare IDs, comma/space/newline separated lists, ``arXiv:`` prefixes,
    arxiv.org ``abs`` / ``pdf`` URLs, version suffixes, legacy archive IDs and
    surrounding prose or Markdown table markup.

    Returns ``(ids, rejected)`` where ``ids`` holds normalised, de-duplicated
    identifiers in first-appearance order, and ``rejected`` holds ID-shaped
    tokens that failed validation (near misses worth reporting back to the
    user). Text that merely accompanies an ID is neither returned nor rejected.
    """
    ids: List[str] = []
    rejected: List[str] = []
    seen_ids = set()
    seen_rejected = set()

    for match in _CANDIDATE_RE.finditer(text or ''):
        token = match.group(0)
        normalized = normalize_arxiv_id(token)
        if normalized:
            if normalized not in seen_ids:
                seen_ids.add(normalized)
                ids.append(normalized)
        elif token not in seen_rejected:
            seen_rejected.add(token)
            rejected.append(token)

    return ids, rejected
