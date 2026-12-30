"""Canonical DOI parsing, the counterpart to ``core.arxiv``.

The library's add dialog takes either an arXiv ID or a DOI, so both parsers must
be strict about what they accept: a legacy arXiv ID such as ``hep-th/9901001``
contains a slash and used to be mistaken for a DOI.
"""
import re
from typing import Optional

DOI_RE = re.compile(r'^10\.\d{4,9}/\S+$', re.IGNORECASE)

# "doi:10.1/x", "https://doi.org/10.1/x", "http://dx.doi.org/10.1/x"
_DOI_PREFIX_RE = re.compile(
    r'^(?:doi:\s*|https?://(?:www\.)?(?:dx\.)?doi\.org/)', re.IGNORECASE,
)

_OPEN_WRAPPERS = '([<'
_CLOSE_WRAPPERS = ')]>'
_TRAILING_JUNK = '/.,;'


def normalize_doi(raw: Optional[str]) -> str:
    """Return the bare DOI (registrant case preserved), or '' if not a DOI."""
    value = (raw or '').strip()

    # Unwrap and de-punctuate to a fixed point, because the layers nest:
    # "(doi:10.1/x)." needs the trailing dot off before the ')' can be matched.
    for _ in range(3):
        before = value
        value = _DOI_PREFIX_RE.sub('', value, count=1).strip()
        value = value.rstrip(_TRAILING_JUNK).strip()
        if len(value) >= 2 and value[0] in _OPEN_WRAPPERS \
                and value[-1] in _CLOSE_WRAPPERS:
            value = value[1:-1].strip()
        if value == before:
            break

    if not DOI_RE.match(value):
        return ''
    return value


def is_doi(raw: Optional[str]) -> bool:
    return bool(normalize_doi(raw))
