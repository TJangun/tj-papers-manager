"""
下载模块：元数据拉取 + PDF 下载
支持来源：arXiv、CrossRef (DOI)、Unpaywall (OA PDF)
"""
import os
import re
import json
import time
import logging
import xml.etree.ElementTree as ET
from html import unescape
from typing import Optional

import httpx

import core.db as db
from core.config import get_s2_api_key, get_unpaywall_email

logger = logging.getLogger(__name__)

# ──────────────────────────── HTTP 客户端 ───────────────────────


def _headers() -> dict:
    """Identify ourselves, carrying a real contact once one is configured.

    Unpaywall rejects placeholder addresses outright (HTTP 422: "Please use your
    own email address in API calls"), and Crossref's polite pool wants the same
    address, so the contact is read from config at call time.
    """
    email = get_unpaywall_email()
    contact = '; mailto:{}'.format(email) if email else ''
    return {
        'User-Agent': 'PapersManager/1.0 (personal research tool{})'.format(contact)
    }


MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 手动上传 PDF 的大小上限
MIN_PDF_BYTES = 1024


def _get(url: str, timeout: int = 60, retries: int = 3, **kwargs) -> httpx.Response:
    """GET with retries for transient 503s only.

    HTTP 429 is returned immediately. arXiv's rate-limit penalty lasts minutes,
    so retrying both wastes the caller's time and deepens the penalty — the old
    behaviour burned ~122s per quick-add click before failing.
    """
    delay = 5
    resp = None
    for attempt in range(retries):
        with httpx.Client(headers=_headers(), follow_redirects=True, timeout=timeout) as c:
            resp = c.get(url, **kwargs)
        if resp.status_code != 503:
            return resp
        retry_after = int(resp.headers.get('Retry-After', delay))
        logger.warning(f'503 临时错误，{retry_after}s 后重试 (attempt {attempt+1}/{retries}): {url}')
        time.sleep(retry_after)
        delay *= 2
    return resp


# ──────────────────────────── arXiv ─────────────────────────────

ARXIV_ATOM = 'http://www.w3.org/2005/Atom'
ARXIV_NS   = {'atom': ARXIV_ATOM,
               'arxiv': 'http://arxiv.org/schemas/atom'}

ARXIV_API_BASE  = 'https://export.arxiv.org/api/query'
ARXIV_ABS_BASE  = 'https://arxiv.org/abs'
ARXIV_PDF_BASE  = 'https://arxiv.org/pdf'
S2_API_BASE     = 'https://api.semanticscholar.org/graph/v1/paper'
OPENALEX_BASE   = 'https://api.openalex.org/works'

# arXiv endpoints are slow to fail when rate limited, so keep this tight.
ARXIV_TIMEOUT = 15


class ArxivRateLimitedError(Exception):
    """arXiv is rate limiting this client; an immediate retry makes it worse."""



def _clean_arxiv_id(raw: str) -> str:
    """去掉版本号：2303.08774v2 → 2303.08774"""
    return re.sub(r'v\d+$', '', raw.strip())


_META_TAG_RE = re.compile(r'<meta\b[^>]*>', re.IGNORECASE)
_META_ATTR_RE = re.compile(r'([\w-]+)\s*=\s*"([^"]*)"')
_ABS_SUBJECTS_RE = re.compile(
    r'<td[^>]*class="[^"]*subjects[^"]*"[^>]*>(.*?)</td>',
    re.DOTALL | re.IGNORECASE,
)
_ABS_BLOCKQUOTE_RE = re.compile(
    r'<blockquote[^>]*class="[^"]*abstract[^"]*"[^>]*>(.*?)</blockquote>',
    re.DOTALL | re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r'<[^>]+>')
_ARXIV_CATEGORY_RE = re.compile(r'\(([a-z][a-z0-9-]*\.[A-Z]{2})\)')


def _extract_citation_meta(html_text: str) -> dict:
    """Collect ``citation_*`` meta tags, tolerating either attribute order."""
    found = {}
    for tag in _META_TAG_RE.findall(html_text or ''):
        attrs = {name.lower(): value for name, value in _META_ATTR_RE.findall(tag)}
        name = (attrs.get('name') or '').strip().lower()
        if not name.startswith('citation_'):
            continue
        content = unescape(attrs.get('content') or '').strip()
        if content:
            found.setdefault(name, []).append(content)
    return found


def _strip_tags(value: str) -> str:
    return ' '.join(_HTML_TAG_RE.sub(' ', value or '').split())


def _normalize_abs_author(name: str) -> str:
    """The abs page lists authors as ``Last, First``; the Atom API as ``First Last``."""
    cleaned = ' '.join((name or '').split())
    if ',' not in cleaned:
        return cleaned
    last, _, first = cleaned.partition(',')
    last, first = last.strip(), first.strip()
    return f'{first} {last}'.strip()


def _abs_abstract(html_text: str, meta: dict) -> str:
    values = meta.get('citation_abstract') or []
    if values:
        return ' '.join(values[0].split())
    match = _ABS_BLOCKQUOTE_RE.search(html_text or '')
    if not match:
        return ''
    text = _strip_tags(match.group(1))
    if text.startswith('Abstract:'):
        text = text[len('Abstract:'):].strip()
    return text


def _fetch_arxiv_metadata_abs(arxiv_id: str) -> dict:
    """Read official metadata from the arxiv.org abstract landing page.

    arXiv publishes the same ``citation_*`` meta tags it serves citation
    managers, so every field here is officially sourced — unlike the Atom API
    this endpoint is not the one that rate limits this client.
    """
    resp = _get(f'{ARXIV_ABS_BASE}/{arxiv_id}', timeout=ARXIV_TIMEOUT)
    if resp.status_code == 429:
        raise ArxivRateLimitedError(f'arXiv abs 页面限流 (429): {arxiv_id}')
    resp.raise_for_status()

    html_text = resp.text or ''
    meta = _extract_citation_meta(html_text)

    title = ' '.join((meta.get('citation_title') or [''])[0].split())
    if not title:
        raise ValueError(f'arXiv abs 页面缺少标题: {arxiv_id}')

    authors = [
        _normalize_abs_author(name)
        for name in meta.get('citation_author') or []
    ]
    authors = [name for name in authors if name]

    doi_values = meta.get('citation_doi') or []
    doi = doi_values[0].strip() or None if doi_values else None

    year = None
    date_values = meta.get('citation_date') or []
    if date_values:
        try:
            year = int(date_values[0][:4])
        except ValueError:
            year = None

    subjects = _ABS_SUBJECTS_RE.search(html_text)
    categories = _ARXIV_CATEGORY_RE.findall(subjects.group(1)) if subjects else []
    source = f'arXiv [{", ".join(categories[:2])}]' if categories else 'arXiv'

    return {
        'arxiv_id': arxiv_id,
        'title': title,
        'authors': json.dumps(authors, ensure_ascii=False),
        'year': year,
        'source': source,
        'abstract': _abs_abstract(html_text, meta),
        'doi': doi,
        'pdf_url': f'{ARXIV_PDF_BASE}/{arxiv_id}.pdf',
    }


def _fetch_arxiv_metadata_export(arxiv_id: str) -> dict:
    """Official metadata from the export.arxiv.org Atom API (slower fallback)."""
    url = f'{ARXIV_API_BASE}?id_list={arxiv_id}'
    wait = 3
    resp = None
    for attempt in range(4):
        resp = _get(url, timeout=ARXIV_TIMEOUT)
        if resp.status_code == 429:
            raise ArxivRateLimitedError(f'arXiv API 限流 (429): {arxiv_id}')
        resp.raise_for_status()
        if 'rate exceeded' not in resp.text.lower():
            break
        if attempt < 3:
            logger.warning(
                f'arXiv rate exceeded，{wait}s 后重试 (attempt {attempt+1}/4)'
            )
            time.sleep(wait)
            wait *= 2
    else:
        raise ArxivRateLimitedError('arXiv API 持续限流，请稍后再试')

    root = ET.fromstring(resp.text)
    entry = root.find(f'{{{ARXIV_ATOM}}}entry')
    if entry is None:
        raise ValueError(f'arXiv 未找到论文: {arxiv_id}')

    title_el = entry.find(f'{{{ARXIV_ATOM}}}title')
    title = ' '.join((title_el.text or '').split()) \
        if title_el is not None else ''
    if not title:
        raise ValueError(f'arXiv 元数据缺少标题: {arxiv_id}')

    summary_el = entry.find(f'{{{ARXIV_ATOM}}}summary')
    abstract = ' '.join((summary_el.text or '').split()) \
        if summary_el is not None else ''

    authors = []
    for author_el in entry.findall(f'{{{ARXIV_ATOM}}}author'):
        name_el = author_el.find(f'{{{ARXIV_ATOM}}}name')
        if name_el is not None and name_el.text:
            authors.append(name_el.text.strip())

    pub_el = entry.find(f'{{{ARXIV_ATOM}}}published')
    year = None
    if pub_el is not None and pub_el.text:
        try:
            year = int(pub_el.text[:4])
        except ValueError:
            pass

    doi_el = entry.find('{http://arxiv.org/schemas/atom}doi')
    doi = doi_el.text.strip() if doi_el is not None and doi_el.text else None
    categories = [
        element.get('term', '')
        for element in entry.findall(f'{{{ARXIV_ATOM}}}category')
        if element.get('term', '')
    ]
    source = f'arXiv [{", ".join(categories[:2])}]' if categories else 'arXiv'

    return {
        'arxiv_id': arxiv_id,
        'title': title,
        'authors': json.dumps(authors, ensure_ascii=False),
        'year': year,
        'source': source,
        'abstract': abstract,
        'doi': doi,
        'pdf_url': f'{ARXIV_PDF_BASE}/{arxiv_id}.pdf',
    }


def fetch_arxiv_metadata_official(arxiv_id: str) -> dict:
    """Fetch official English metadata from arXiv only, with no third parties.

    The abs landing page is tried first because ``export.arxiv.org`` rate limits
    aggressively (real HTTP 429s, sometimes multi-minute stalls), while the
    landing page answers in well under a second. Both sources are arXiv's own,
    so ``Paper.title`` / ``Paper.abstract`` stay official English text.
    """
    from core.arxiv import normalize_arxiv_id

    arxiv_id = normalize_arxiv_id(arxiv_id)
    if not arxiv_id:
        raise ValueError('无效的 arXiv ID')

    errors = []
    rate_limited = None
    for fetch_fn, label in (
        (_fetch_arxiv_metadata_abs, 'arXiv abs 页面'),
        (_fetch_arxiv_metadata_export, 'arXiv Atom API'),
    ):
        try:
            return fetch_fn(arxiv_id)
        except ArxivRateLimitedError as exc:
            logger.warning(f'{label} 限流: {exc}')
            rate_limited = exc
            errors.append(exc)
        except Exception as exc:
            logger.warning(f'{label} 获取失败，尝试下一个来源: {exc}')
            errors.append(exc)

    if rate_limited is not None:
        raise ArxivRateLimitedError('arXiv API 持续限流，请稍后再试')
    if errors:
        raise errors[-1]
    raise Exception('arXiv 官方元数据获取失败，请稍后重试')


def _fetch_arxiv_metadata_s2(arxiv_id: str) -> dict:
    """从 Semantic Scholar API 拉取元数据（arXiv 不可用时的备用）。"""
    fields = 'title,authors,year,abstract,externalIds,venue,openAccessPdf'
    url = f'{S2_API_BASE}/arXiv:{arxiv_id}?fields={fields}'
    s2_key = get_s2_api_key()
    extra_headers = {'x-api-key': s2_key} if s2_key else {}
    with httpx.Client(headers={**_headers(), **extra_headers},
                      follow_redirects=True, timeout=30) as c:
        resp = c.get(url)
    resp.raise_for_status()
    data = resp.json()

    title    = data.get('title', '')
    abstract = data.get('abstract', '') or ''
    year     = data.get('year')
    venue    = data.get('venue', 'arXiv') or 'arXiv'

    authors = [a.get('name', '') for a in data.get('authors', []) if a.get('name')]

    ext_ids = data.get('externalIds', {})
    doi = ext_ids.get('DOI')

    pdf_url = f'{ARXIV_PDF_BASE}/{arxiv_id}.pdf'

    return {
        'title':    title,
        'authors':  json.dumps(authors, ensure_ascii=False),
        'year':     year,
        'venue':    venue,
        'abstract': abstract,
        'doi':      doi,
        'pdf_url':  pdf_url,
    }


def _fetch_arxiv_metadata_openalex(arxiv_id: str) -> dict:
    """从 OpenAlex API 拉取元数据（第三备用，无需注册，限速宽松）。"""
    url = f'{OPENALEX_BASE}/arxiv:{arxiv_id}'
    resp = _get(url, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    title    = data.get('title', '')
    year     = data.get('publication_year')
    venue    = (data.get('primary_location') or {}).get('source', {}) or {}
    venue    = venue.get('display_name', 'arXiv') if isinstance(venue, dict) else 'arXiv'

    authors = []
    for a in data.get('authorships', []):
        name = (a.get('author') or {}).get('display_name', '')
        if name:
            authors.append(name)

    # OpenAlex 摘要是倒排索引，需重建
    inv = data.get('abstract_inverted_index') or {}
    if inv:
        words = [''] * (max(max(v) for v in inv.values()) + 1)
        for word, positions in inv.items():
            for pos in positions:
                words[pos] = word
        abstract = ' '.join(words)
    else:
        abstract = ''

    ext_ids = data.get('ids', {})
    doi = ext_ids.get('doi', '').replace('https://doi.org/', '') or None

    return {
        'title':    title,
        'authors':  json.dumps(authors, ensure_ascii=False),
        'year':     year,
        'venue':    venue,
        'abstract': abstract,
        'doi':      doi,
        'pdf_url':  f'{ARXIV_PDF_BASE}/{arxiv_id}.pdf',
    }


def fetch_arxiv_metadata(arxiv_id: str) -> dict:
    """依次尝试 arXiv → Semantic Scholar → OpenAlex 拉取元数据。"""
    arxiv_id = _clean_arxiv_id(arxiv_id)
    for fetch_fn, name in [
        (fetch_arxiv_metadata_official, 'arXiv'),
        (_fetch_arxiv_metadata_s2,       'Semantic Scholar'),
        (_fetch_arxiv_metadata_openalex, 'OpenAlex'),
    ]:
        try:
            return fetch_fn(arxiv_id)
        except Exception as e:
            logger.warning(f'{name} 元数据拉取失败，尝试下一个: {e}')
    raise Exception('所有元数据源均失败，请稍后重试')


# ──────────────────────────── CrossRef ──────────────────────────

def fetch_crossref_metadata(doi: str) -> dict:
    """从 CrossRef API 拉取 DOI 元数据。"""
    url = f'https://api.crossref.org/works/{doi}'
    resp = _get(url)
    resp.raise_for_status()

    data = resp.json().get('message', {})

    # 标题：ACM 等出版方把真标题放在 subtitle 里（title 可能只是 "DRN"）
    titles = data.get('title', [])
    title = titles[0] if titles else doi
    subtitles = data.get('subtitle') or []
    if subtitles and (subtitles[0] or '').strip():
        title = f'{title}: {subtitles[0].strip()}'

    # 作者
    authors = []
    for a in data.get('author', []):
        given  = a.get('given', '')
        family = a.get('family', '')
        name   = f'{given} {family}'.strip() if given or family else a.get('name', '')
        if name:
            authors.append(name)

    # 年份：issued 是 Crossref 的正式出版日期；created 只是存缴日期，可能跨年
    year = None
    dp = (data.get('issued') or data.get('published-print')
          or data.get('published-online') or data.get('created'))
    if dp:
        parts = dp.get('date-parts', [[]])
        if parts and parts[0]:
            year = parts[0][0]

    # 来源
    venue_parts = []
    if data.get('container-title'):
        venue_parts.append(data['container-title'][0])
    if data.get('volume'):
        venue_parts.append(f"Vol.{data['volume']}")
    venue = ', '.join(venue_parts) or data.get('type', '')

    # 摘要（CrossRef 不总提供）
    abstract = data.get('abstract', '')
    # 去掉 JATS 标签
    abstract = re.sub(r'<[^>]+>', '', abstract).strip()

    return {
        'title':    title,
        'authors':  json.dumps(authors, ensure_ascii=False),
        'year':     year,
        'venue':    venue,
        'abstract': abstract,
        'pdf_url':  None,  # 需要 Unpaywall 再查
    }


# ──────────────────────────── Unpaywall ─────────────────────────

def fetch_unpaywall_pdf_url(doi: str) -> Optional[str]:
    """查询 Unpaywall 获取开放获取 PDF URL。

    Unpaywall 明确要求调用方使用自己的邮箱，占位地址会被 422 拒绝
    （"Please use your own email address in API calls"）。所以未配置时
    直接放弃并留下日志，而不是拿假地址去撞一次静默失败。
    """
    email = get_unpaywall_email()
    if not email:
        logger.warning(
            f'未配置 Unpaywall 邮箱，跳过 {doi} 的 PDF 查询'
            f'（到设置页填写邮箱，或在阅读页手动上传 PDF）'
        )
        return None

    url = f'https://api.unpaywall.org/v2/{doi}?email={email}'
    try:
        resp = _get(url, timeout=15)
        if resp.status_code != 200:
            logger.warning(
                f'Unpaywall 返回 {resp.status_code}（doi={doi}）：'
                f'{(resp.text or "")[:200]}'
            )
            return None
        data = resp.json()
        # best_oa_location
        best = data.get('best_oa_location')
        if best and best.get('url_for_pdf'):
            return best['url_for_pdf']
        # 遍历所有 oa_locations
        for loc in data.get('oa_locations', []):
            if loc.get('url_for_pdf'):
                return loc['url_for_pdf']
        logger.warning(f'Unpaywall 未提供 PDF 直链（doi={doi}）')
    except Exception as e:
        logger.warning(f'Unpaywall 查询失败 {doi}: {e}')
    return None


# ──────────────────────────── PDF 下载 ──────────────────────────

def download_pdf(url: str, paper_id: int) -> str:
    """下载 PDF 到本地，返回文件路径。"""
    os.makedirs(db.PDF_DIR, exist_ok=True)
    dest = os.path.join(db.PDF_DIR, f'{paper_id}.pdf')

    with httpx.Client(headers=_headers(), follow_redirects=True, timeout=120) as client:
        with client.stream('GET', url) as resp:
            resp.raise_for_status()
            content_type = resp.headers.get('content-type', '')
            if 'pdf' not in content_type and 'octet-stream' not in content_type:
                # 接收完整内容再判断
                data = resp.read()
                if not data.startswith(b'%PDF'):
                    raise ValueError(f'响应不是 PDF (content-type: {content_type})')
                with open(dest, 'wb') as f:
                    f.write(data)
            else:
                with open(dest, 'wb') as f:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        f.write(chunk)

    # 简单校验
    if os.path.getsize(dest) < MIN_PDF_BYTES:
        os.remove(dest)
        raise ValueError('下载的文件过小，可能不是有效 PDF')

    return dest


def save_pdf_bytes(paper_id: int, data: bytes) -> str:
    """保存手动上传的 PDF，文件名与下载路径一致，`/pdf/<id>` 直接可用。"""
    size = len(data or b'')
    if size > MAX_UPLOAD_BYTES:
        raise ValueError('PDF 过大（{:.1f} MB），上限 {} MB'.format(
            size / 1024 / 1024, MAX_UPLOAD_BYTES // 1024 // 1024))
    if size < MIN_PDF_BYTES:
        raise ValueError('文件过小，可能不是有效 PDF')
    if not data.startswith(b'%PDF'):
        raise ValueError('文件不是有效的 PDF（缺少 %PDF 文件头）')

    os.makedirs(db.PDF_DIR, exist_ok=True)
    dest = os.path.join(db.PDF_DIR, f'{paper_id}.pdf')
    with open(dest, 'wb') as fh:
        fh.write(data)
    return dest


# ──────────────────────────── 主流程 ────────────────────────────

def fetch_paper_metadata(paper_id: int) -> None:
    """
    Fetch metadata (title, authors, year, source, abstract) for an overview-level paper.
    Uses arXiv API for arxiv papers, CrossRef for DOI papers.
    Sets status to 'done' on success, 'error' on failure.
    """
    import json

    paper = db.get_paper(paper_id)
    if not paper:
        raise ValueError(f"Paper {paper_id} not found")

    db.update_paper(paper_id, status='processing')

    try:
        if paper.arxiv_id:
            meta = fetch_arxiv_metadata(paper.arxiv_id)
        elif paper.doi:
            meta = fetch_crossref_metadata(paper.doi)
        else:
            # No identifier to fetch from — already manually entered
            db.update_paper(paper_id, status='done')
            return

        title = meta.get('title', paper.title)
        if title and title.startswith('[待拉取]'):
            pass  # keep placeholder if fetch failed

        authors = meta.get('authors', '') or paper.authors
        year = meta.get('year') or paper.year
        source = meta.get('venue') or meta.get('source', '')
        abstract = meta.get('abstract') or paper.abstract

        db.update_paper(
            paper_id,
            title=title,
            authors=authors,
            year=year,
            source=source,
            abstract=abstract,
            status='done',
        )
    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f'Metadata fetch failed for paper {paper_id}: {e}')
        db.update_paper(paper_id, status='error', error_msg=str(e))


def download_pdf_for_paper(paper_id: int) -> str:
    """
    Download PDF for a paper and persist it.
    Returns the local file path.
    Raises exception on failure.
    """
    import os

    paper = db.get_paper(paper_id)
    if not paper:
        raise ValueError(f"Paper {paper_id} not found")

    # Determine download URL
    pdf_url = None
    if paper.arxiv_id:
        pdf_url = f'https://arxiv.org/pdf/{paper.arxiv_id}.pdf'
    elif paper.doi:
        pdf_url = fetch_unpaywall_pdf_url(paper.doi)

    if not pdf_url:
        raise ValueError(
            f'No PDF source found for paper {paper_id}：'
            f'请确认已配置 Unpaywall 邮箱（设置页），或在阅读页手动上传 PDF'
        )

    # Download
    local_path = download_pdf(pdf_url, paper_id)
    if not local_path or not os.path.exists(local_path):
        raise RuntimeError(f"PDF download failed for paper {paper_id}")

    db.update_paper(paper_id, pdf_path=local_path)
    return local_path
