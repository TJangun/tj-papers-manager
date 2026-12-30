"""DeepSeek 视觉逐页精翻：渲染、API、校验重试、插图、持久化与后台任务。

设计要点
--------
* 一页一请求，图片按原尺寸送入 DeepSeek 视觉模型；默认关闭思考以降低
  输出 token 成本。
* 模型只负责输出有序的 ``[原文...]`` / ``[中文翻译]`` 标签块；后端负责解析、
  配对校验、结构校验、重试，并把 PDF 中裁出的原图按 ``Figure N`` 图注锚点
  挂回对应 ``figure_caption`` block。
* 每页结果、错误和 usage 持久化在 ``translation_pages``；一次翻译任务的状态
  在 ``translation_jobs``。支持取消、服务重启后的中断回滚、继续未完成页、
  重试失败页和整篇重译。
"""
import base64
import datetime
import json
import logging
import os
import re
import shutil
import threading
import time
import unicodedata
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx

import core.db as db
from core.config import get_llm_config

logger = logging.getLogger(__name__)

DEFAULT_MAX_ATTEMPTS = 2
RETRY_BACKOFF_SECONDS = 1.0
TRANSLATION_TIMEOUT = httpx.Timeout(180.0, connect=20.0)

ACTIVE_JOB_STATUSES = ('pending', 'running', 'cancelling')
TERMINAL_JOB_STATUSES = ('done', 'partial', 'error', 'cancelled', 'interrupted')

ORIGINAL_TAG_TYPES = {
    '原文段落': 'paragraph',
    '原文公式': 'formula',
    '原文图注': 'figure_caption',
    '原文表格': 'table',
}
ALL_TAGS = tuple(ORIGINAL_TAG_TYPES) + ('中文翻译',)
TAG_LINE_RE = re.compile(
    r'^[ \t]*(?:\*\*)?\[(' + '|'.join(ALL_TAGS) + r')\](?:\*\*)?[ \t]*(.*)$'
)
CAPTION_RE = re.compile(r'^(Figure|Fig\.?|Table)\s+(\d+)\s*[:.]')
FIGURE_CAPTION_RE = re.compile(
    r'^\s*(?:\*\*)?(?:Figure|Fig\.?)\s+(\d+)\s*[:.]', re.IGNORECASE
)
SEPARATOR_CELL_RE = re.compile(r'^:?-{3,}:?$')
FORMULA_TRANSLATION_PREFIX_RE = re.compile(
    r'^(?:公式|式)\s*(?:[（(][^）)]{1,16}[）)]|\d+)?\s*[：:,，]'
)
MIN_REFERENCE_COVERAGE = 0.78
MIN_SEAM_COVERAGE = 0.85

PAGE_TRANSLATION_PROMPT = '''你是一名专业的学术论文翻译助手。下面是一页英文论文的页面图片。请把这页内容逐段精翻成中文，严格按以下要求输出：
- 按页面从上到下、从左到右的真实阅读顺序逐块输出。双栏版面先读完左栏再读右栏，不要把两栏交错合并；同一个段落跨栏时合并成一段。
- 每个正文段落先给出英文原文，再给出中文翻译，保持一一对应，不合并、不拆分、不遗漏、不续写。标题、章节标题、摘要也照此处理。页眉页脚、页码、侧边 arXiv 水印不输出。
- 特别注意：公式上方、下方紧邻的解释性段落（例如 where…、In this way…、with the control function… 等）都是独立正文段落，必须各自输出 [原文段落] + 完整英文原文 + [中文翻译] + 中文译文；绝不能省略它们的英文原文，也绝不能把段落的译文塞到 [原文公式] 的 [中文翻译] 下面。
- 公式用 LaTeX 保留原样和编号，不修改符号。[原文公式] 后面紧跟的 [中文翻译] 必须是一句以“公式 (编号)：”开头的简短说明（不超过 80 字），也可以直接保留公式；绝不能包含公式之后的正文段落。
- 图、表保留编号和原始 caption，再给中文翻译；表格必须用合法的 Markdown 表格输出原文和译文。
- 每个标签必须独占一行；[中文翻译] 必须另起一行，译文不得与标签同行。
输出使用以下标签：
[原文段落]
英文原文
[中文翻译]
中文译文
公式用 [原文公式]，图表标题用 [原文图注]，表格用 [原文表格]，各自后面跟 [中文翻译]。只输出本页译文内容，不要解释。'''

CROSS_PAGE_PROMPT = '''你是专业学术论文翻译助手。下面给出同一篇英文论文相邻两页的页面图片（前页、后页）。这两页交界处有一个段落被跨页截断：前页最末的段落与后页开头属于同一个逻辑段落。
请只输出这一个跨页段落：先给出完整英文原文（从前页该段开头连续到后页该段结束，补全跨页断词），再给出完整中文翻译。严格按以下格式，只输出这一条，不要输出其他段落、不要解释：
[原文段落]
完整英文原文
[中文翻译]
完整中文译文'''


def _build_cross_page_prompt(prev_fragment: Optional[str],
                             curr_fragment: Optional[str]) -> str:
    """Give the model both raw fragments so it cannot trim the paragraph start."""
    if not prev_fragment or not curr_fragment:
        return CROSS_PAGE_PROMPT
    return CROSS_PAGE_PROMPT + (
        '\n\n已定位到的跨页段落两部分原文如下（请保留前页部分的每一句话，从第一个词完整保留到末尾，不得截掉开头；然后补全跨页断词并接上后页部分）：\n'
        f'【前页末段原文开始】\n{prev_fragment}\n【前页末段原文结束】\n'
        f'【后页开头原文开始】\n{curr_fragment}\n【后页开头原文结束】'
    )


class TranslationValidationError(ValueError):
    """模型返回了标签不配对、空内容或非法表格等不可入库的输出。"""


class PageTranslationError(RuntimeError):
    """一页翻译经过重试后仍失败。usage 仍会被记录用于成本核算。"""

    def __init__(self, message: str, *, attempts: int = 0,
                 usage: Optional[dict] = None, elapsed_ms: int = 0,
                 fatal: bool = False):
        super().__init__(message)
        self.attempts = attempts
        self.usage = usage or _blank_usage()
        self.elapsed_ms = elapsed_ms
        self.fatal = fatal


class _RequestError(Exception):
    def __init__(self, message: str, *, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal


def _blank_usage() -> dict:
    return {
        'prompt_tokens': 0,
        'completion_tokens': 0,
        'reasoning_tokens': 0,
        'api_calls': 0,
    }


def _normalize_usage(raw: Optional[dict]) -> dict:
    raw = raw or {}
    details = raw.get('completion_tokens_details') or {}
    return {
        'prompt_tokens': int(raw.get('prompt_tokens') or 0),
        'completion_tokens': int(raw.get('completion_tokens') or 0),
        'reasoning_tokens': int(details.get('reasoning_tokens') or 0),
        'api_calls': 1,
    }


def _add_usage(acc: dict, usage: Optional[dict]) -> None:
    if not usage:
        return
    # api_calls 由 translate_page_image 每次请求尝试单独计数（失败的网络请求没有
    # usage 也要记一次调用）；这里只累加 token，避免同一个请求被算两次。
    for key in ('prompt_tokens', 'completion_tokens', 'reasoning_tokens'):
        acc[key] = acc.get(key, 0) + int(usage.get(key) or 0)


def _merge_usage_totals(total: dict, extra: Optional[dict]) -> None:
    """Merge one completed API operation's usage (including api_calls) into totals."""
    if not extra:
        return
    for key in ('prompt_tokens', 'completion_tokens', 'reasoning_tokens', 'api_calls'):
        total[key] = int(total.get(key) or 0) + int(extra.get(key) or 0)


# ──────────────────────────── 标签解析 / 校验 ────────────────────────────

def _strip_code_fence(text: str) -> str:
    s = (text or '').replace('\r\n', '\n').replace('\r', '\n').strip('\n').strip()
    if s.startswith('```'):
        s = re.sub(r'^```[^\n]*\n?', '', s, count=1)
        s = re.sub(r'\n?```[ \t]*$', '', s, count=1)
    return s.strip('\n')


def _is_structural_block(content: str) -> bool:
    """Markdown 表格 / 展示公式 / 代码块需要保留内部换行。"""
    s = content.strip()
    if any(line.strip().startswith('|') for line in s.splitlines()):
        return True
    if s.startswith('\\[') or s.startswith('$$') or s.startswith('```'):
        return True
    if '\\begin{' in s or '\\end{' in s:
        return True
    return False


def normalize_block_text(block_type: str, content: str) -> str:
    """规范化入库文本：正文单换行转段落；表格/公式保持原样。"""
    s = content.strip('\n').strip()
    if not s:
        return ''
    if block_type in ('table', 'formula'):
        return s
    if _is_structural_block(s):
        return s
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    if block_type == 'figure_caption':
        # 图注通常是同一句话的软换行，拼回一段，避免误拆成多段。
        return ' '.join(lines)
    return '\n\n'.join(lines)


def split_markdown_row(row: str) -> List[str]:
    """按表格分隔符 ``|`` 切行；保护 ``\\|`` 以及数学公式里的 ``|U|``。

    模型在表格单元格里常写 ``\\( |U| \\)``，其中绝对值竖线不是列分隔符；
    UI 规范化后数学会变成 ``$$...$$``，这里两种定界形式都识别。
    """
    s = row.strip()
    if s.startswith('|'):
        s = s[1:]
    if s.endswith('|') and not s.endswith('\\|'):
        s = s[:-1]
    cells: List[str] = []
    buf: List[str] = []
    i = 0
    math_mode: Optional[str] = None
    while i < len(s):
        if math_mode is None:
            if s[i] == '\\' and i + 1 < len(s):
                if s[i + 1] == '(':
                    math_mode = 'paren'
                    buf.append('\\(')
                    i += 2
                    continue
                # 转义字符（包括 \| 与 \\）原样保留，不当作列分隔符。
                buf.append(s[i:i + 2])
                i += 2
                continue
            if s.startswith('$$', i):
                math_mode = 'double_dollar'
                buf.append('$$')
                i += 2
                continue
            if s[i] == '$':
                math_mode = 'dollar'
                buf.append('$')
                i += 1
                continue
            if s[i] == '|':
                cells.append(''.join(buf).strip())
                buf = []
                i += 1
                continue
            buf.append(s[i])
            i += 1
            continue
        # 数学模式内：只寻找闭合定界符，中间的 | 属于公式（如 |U|）。
        if math_mode == 'paren' and s.startswith('\\)', i):
            buf.append('\\)')
            i += 2
            math_mode = None
        elif math_mode == 'double_dollar' and s.startswith('$$', i):
            buf.append('$$')
            i += 2
            math_mode = None
        elif math_mode == 'dollar' and s[i] == '$':
            buf.append('$')
            i += 1
            math_mode = None
        else:
            buf.append(s[i])
            i += 1
    cells.append(''.join(buf).strip())
    return cells


def validate_markdown_table(text: str, label: str) -> None:
    """校验 ``[原文表格]`` / 翻译表格是合法、列数一致的 Markdown 表格。"""
    rows = [line.strip() for line in text.splitlines() if line.strip().startswith('|')]
    if len(rows) < 3:
        raise TranslationValidationError(f'{label} 不是完整的 Markdown 表格')
    parsed = [split_markdown_row(r) for r in rows]
    width = len(parsed[0])
    if width < 2:
        raise TranslationValidationError(f'{label} 列数不足')
    if not all(SEPARATOR_CELL_RE.match(cell) for cell in parsed[1]):
        raise TranslationValidationError(f'{label} 缺少合法的 Markdown 表头分隔行')
    for idx, cells in enumerate(parsed):
        if len(cells) != width:
            raise TranslationValidationError(
                f'{label} 第 {idx + 1} 行列数 {len(cells)} 与表头 {width} 不一致'
            )
    if not any(any(c for c in cells) for cells in parsed[2:]):
        raise TranslationValidationError(f'{label} 没有数据行')


def parse_translated_page(raw_text: str, finish_reason: Optional[str] = None) -> List[dict]:
    """把标签输出解析成有序、规范化的 ``blocks``，任何结构错误都抛异常。"""
    if finish_reason is not None and finish_reason != 'stop':
        raise TranslationValidationError(f'输出未正常结束（finish_reason={finish_reason}）')
    text = _strip_code_fence(raw_text or '')
    if not text.strip():
        raise TranslationValidationError('模型返回为空')

    events: List[Tuple[str, str]] = []
    preamble: List[str] = []
    current_tag: Optional[str] = None
    buf: List[str] = []
    for line in text.split('\n'):
        m = TAG_LINE_RE.match(line)
        if m:
            if current_tag is not None:
                events.append((current_tag, '\n'.join(buf).strip()))
            current_tag = m.group(1)
            rest = m.group(2).strip()
            buf = [rest] if rest else []
        elif current_tag is None:
            if line.strip():
                preamble.append(line.strip())
        else:
            buf.append(line)
    if current_tag is not None:
        events.append((current_tag, '\n'.join(buf).strip()))
    if preamble:
        sample = ' '.join(preamble)[:80]
        raise TranslationValidationError(f'标签前存在非译文内容：{sample!r}')
    if not events:
        raise TranslationValidationError('没有找到任何翻译标签')

    blocks: List[dict] = []
    i = 0
    while i < len(events):
        tag, original = events[i]
        if tag == '中文翻译':
            raise TranslationValidationError('出现没有对应原文的 [中文翻译]')
        if not original.strip():
            raise TranslationValidationError(f'[{tag}] 原文为空')
        if i + 1 >= len(events) or events[i + 1][0] != '中文翻译':
            raise TranslationValidationError(f'[{tag}] 后缺少配对的 [中文翻译]')
        translation = events[i + 1][1]
        if not translation.strip():
            raise TranslationValidationError(f'[{tag}] 的 [中文翻译] 译文为空')
        block_type = ORIGINAL_TAG_TYPES[tag]
        blocks.append({
            'type': block_type,
            'original': normalize_block_text(block_type, original),
            'translation': normalize_block_text(block_type, translation),
        })
        i += 2
    validate_blocks(blocks)
    return blocks


def validate_blocks(blocks: List[dict]) -> None:
    if not blocks:
        raise TranslationValidationError('没有可用的翻译块')
    for idx, block in enumerate(blocks, 1):
        btype = block.get('type')
        original = block.get('original') or ''
        translation = block.get('translation') or ''
        if btype not in ORIGINAL_TAG_TYPES.values():
            raise TranslationValidationError(f'第 {idx} 块类型非法：{btype!r}')
        if not original.strip() or not translation.strip():
            raise TranslationValidationError(f'第 {idx} 块原文或译文为空')
        if btype == 'table':
            validate_markdown_table(original, f'第 {idx} 块原文表')
            validate_markdown_table(translation, f'第 {idx} 块译文表')
        if btype == 'formula':
            cjk = len(re.findall(r'[\u4e00-\u9fff]', translation))
            if cjk > 0:
                stripped = translation.strip()
                if not FORMULA_TRANSLATION_PREFIX_RE.match(stripped):
                    raise TranslationValidationError(
                        f'第 {idx} 块公式的译文不是公式说明，疑似把后续正文误当成公式译文'
                    )
                if cjk > 45 or len(stripped) > 140:
                    raise TranslationValidationError(
                        f'第 {idx} 块公式说明过长，疑似混入后续正文段落'
                    )


def _coverage_tokens(text: str) -> List[str]:
    """Lowercase alpha words for a rough English-prose coverage check."""
    s = unicodedata.normalize('NFKC', text or '')
    s = re.sub(r'\\[A-Za-z]+\*?', ' ', s)
    s = re.sub(r'-\s+', '', s.lower())
    return re.findall(r'[a-z]{2,}', s)


def reference_english_coverage(reference_text: Optional[str], blocks: List[dict]) -> float:
    """Fraction of the PDF text layer's English words present in parsed originals.

    页面图片模型处理公式时可能跳过或改写变量 token，所以正常页也不会是 100%。
    但整段漏掉英文原文（把正文译文塞进公式块）会显著掉到 ~60%。图内标签按提示
    省略会带来少量缺口，因此阈值保守设为 0.78。
    """
    if not reference_text or not blocks:
        return 1.0
    source = Counter(_coverage_tokens(reference_text))
    total = sum(source.values())
    if total < 30:
        return 1.0
    produced = Counter(_coverage_tokens(
        '\n'.join((b.get('original') or '') for b in blocks)
    ))
    got = sum(min(count, produced[word]) for word, count in source.items())
    return got / float(total)


# ──────────────────────────── DeepSeek 视觉 API ────────────────────────────

def _get_vision_config() -> dict:
    cfg = get_llm_config() or {}
    if cfg.get('provider') != 'deepseek':
        raise PageTranslationError(
            'AI 逐页精翻仅支持 DeepSeek 配置，请先在设置页把 LLM 供应商切换为 DeepSeek',
            fatal=True,
        )
    api_key = (cfg.get('api_key') or '').strip()
    if not api_key:
        raise PageTranslationError('尚未配置 DeepSeek API Key，请先在设置页填写', fatal=True)
    base_url = (cfg.get('base_url') or 'https://api.deepseek.com/v1').rstrip('/')
    try:
        max_tokens = int(cfg.get('max_tokens') or 8192)
    except (TypeError, ValueError):
        max_tokens = 8192
    return {
        'api_key': api_key,
        'base_url': base_url,
        'model': cfg.get('model') or 'deepseek-flash',
        # 知识卡片/聊天可以把输出上限配得较小；单页精翻至少预留 8192。
        'max_tokens': max(8192, max_tokens),
    }


def _request_vision(image_png: bytes, cfg: dict, prompt: str) -> dict:
    return _request_vision_multi([image_png], cfg, prompt)


def _request_vision_multi(image_pngs: List[bytes], cfg: dict, prompt: str) -> dict:
    content: List[dict] = [{'type': 'text', 'text': prompt}]
    for image_png in image_pngs:
        b64 = base64.b64encode(image_png).decode('ascii')
        content.append({
            'type': 'image_url',
            'image_url': {
                'url': f'data:image/png;base64,{b64}',
                'detail': 'original',
            },
        })
    body = {
        'model': cfg['model'],
        'messages': [{'role': 'user', 'content': content}],
        'max_tokens': cfg['max_tokens'],
        # 精翻不需要长思维链：关闭思考更快、更便宜，宽表格式也更稳定。
        'thinking': {'type': 'disabled'},
    }
    try:
        resp = httpx.post(
            cfg['base_url'] + '/chat/completions',
            headers={
                'Authorization': 'Bearer ' + cfg['api_key'],
                'Content-Type': 'application/json',
            },
            json=body,
            timeout=TRANSLATION_TIMEOUT,
        )
    except httpx.TimeoutException as exc:
        raise _RequestError(f'DeepSeek 请求超时：{type(exc).__name__}') from exc
    except httpx.RequestError as exc:
        raise _RequestError(f'DeepSeek 网络错误：{type(exc).__name__}: {exc}') from exc

    try:
        data = resp.json()
    except ValueError:
        data = None
    if resp.status_code != 200 or not isinstance(data, dict) or 'choices' not in data:
        err = data.get('error') if isinstance(data, dict) else None
        if isinstance(err, dict):
            msg = err.get('message') or json.dumps(err, ensure_ascii=False)
        else:
            msg = str(err or (resp.text or '')[:500])
        retryable_status = resp.status_code in (408, 409, 425, 429, 500, 502, 503, 504)
        raise _RequestError(
            f'DeepSeek HTTP {resp.status_code}: {msg}',
            fatal=not retryable_status,
        )
    if not data.get('choices'):
        raise _RequestError('DeepSeek 返回中没有 choices')
    choice = data['choices'][0] or {}
    message = choice.get('message') or {}
    return {
        'content': message.get('content') or '',
        'finish_reason': choice.get('finish_reason'),
        'usage': _normalize_usage(data.get('usage')),
    }


def translate_page_image(image_png: bytes, page_no: Optional[int] = None, *,
                         max_attempts: int = DEFAULT_MAX_ATTEMPTS,
                         prompt: str = PAGE_TRANSLATION_PROMPT,
                         reference_text: Optional[str] = None) -> dict:
    """调用 DeepSeek 翻译一张页面 PNG；结构非法/网络错误自动重试。

    返回 ``{'blocks', 'usage', 'attempts', 'elapsed_ms'}``。失败抛
    :class:`PageTranslationError`，仍带 usage/attempts 供 worker 记账。
    """
    try:
        cfg = _get_vision_config()
    except PageTranslationError:
        raise
    max_attempts = max(1, int(max_attempts))
    acc = _blank_usage()
    started = time.perf_counter()
    last_error = '未知错误'

    for attempt in range(1, max_attempts + 1):
        acc['api_calls'] += 1
        try:
            data = _request_vision(image_png, cfg, prompt)
        except _RequestError as exc:
            last_error = str(exc)
            if exc.fatal:
                raise PageTranslationError(
                    last_error, attempts=attempt, usage=acc,
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                    fatal=True,
                ) from exc
            logger.warning('Vision translation attempt %s/%s failed for page %s: %s',
                           attempt, max_attempts, page_no, last_error)
        else:
            _add_usage(acc, data.get('usage'))
            try:
                blocks = parse_translated_page(data.get('content') or '',
                                                data.get('finish_reason'))
                if reference_text:
                    coverage = reference_english_coverage(reference_text, blocks)
                    if coverage < MIN_REFERENCE_COVERAGE:
                        raise TranslationValidationError(
                            f'英文原文覆盖不足（{coverage:.0%}），疑似遗漏或多段错位'
                        )
                return {
                    'blocks': blocks,
                    'usage': acc,
                    'attempts': attempt,
                    'elapsed_ms': int((time.perf_counter() - started) * 1000),
                }
            except TranslationValidationError as exc:
                last_error = str(exc)
                logger.warning('Vision translation attempt %s/%s invalid for page %s: %s',
                               attempt, max_attempts, page_no, last_error)
        if attempt < max_attempts:
            time.sleep(RETRY_BACKOFF_SECONDS * attempt)

    raise PageTranslationError(
        f'重试 {max_attempts} 次后仍失败：{last_error}',
        attempts=max_attempts, usage=acc,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        fatal=False,
    )


def needs_cross_page_repair(prev_last: Optional[dict],
                            current_first: Optional[dict]) -> bool:
    """保守判断相邻两页的首尾段落是否属于同一个被分页截断的段落。

    典型信号：前页末段是较长的正文、没有句末标点；后页首段以小写字母（或
    续接标点）开头。标题/完整句子/已有 cross_page 标记的块都不会误合并。
    """
    if not prev_last or not current_first:
        return False
    if prev_last.get('type') != 'paragraph' or current_first.get('type') != 'paragraph':
        return False
    if prev_last.get('cross_page'):
        return False
    original_prev = (prev_last.get('original') or '').strip()
    original_curr = (current_first.get('original') or '').strip()
    if len(original_prev) < 120 or not original_curr:
        return False
    tail = re.sub(r'[\s*_`]+$', '', original_prev)
    if not tail:
        return False
    # 去掉句末标点后再看是否有收尾引号/括号。
    tail_no_close = tail.rstrip('"\')]}”’】')
    if tail_no_close and tail_no_close[-1] in '.?!;:。！？；：':
        return False
    # 后页以小写字母续接（p51 的 p5 首段 "product of them ..."、p478 p12
    # 的 "than 2% ..."），或以续接标点开头，才是跨页折行段落。
    return bool(re.match(r'^[a-z]', original_curr) or original_curr[0] in ',;:)]')


def repair_cross_page_boundary(pdf_path: str, prev_page_no: int, page_no: int, *,
                               prev_fragment: Optional[str] = None,
                               curr_fragment: Optional[str] = None,
                               max_attempts: int = 2) -> dict:
    """把相邻两页图片一起给模型，只重译被跨页截断的那一个段落。

    返回 ``{'block', 'usage', 'attempts', 'elapsed_ms'}``；失败抛
    :class:`PageTranslationError`（带 usage）。调用方失败时可保留逐页输出。
    """
    try:
        cfg = _get_vision_config()
    except PageTranslationError:
        raise
    try:
        prev_png = render_page_png(pdf_path, prev_page_no)
        curr_png = render_page_png(pdf_path, page_no)
    except Exception as exc:
        raise PageTranslationError(f'跨页段落修复渲染失败：{exc}', fatal=False) from exc
    max_attempts = max(1, int(max_attempts))
    acc = _blank_usage()
    started = time.perf_counter()
    last_error = '未知错误'
    prompt = _build_cross_page_prompt(prev_fragment, curr_fragment)
    for attempt in range(1, max_attempts + 1):
        acc['api_calls'] += 1
        try:
            data = _request_vision_multi([prev_png, curr_png], cfg, prompt)
        except _RequestError as exc:
            last_error = str(exc)
            if exc.fatal:
                raise PageTranslationError(
                    last_error, attempts=attempt, usage=acc,
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                    fatal=False,
                ) from exc
            logger.warning('Cross-page repair attempt %s/%s failed (%s–%s): %s',
                           attempt, max_attempts, prev_page_no, page_no, last_error)
        else:
            _add_usage(acc, data.get('usage'))
            try:
                blocks = parse_translated_page(data.get('content') or '',
                                                data.get('finish_reason'))
                if len(blocks) != 1 or blocks[0].get('type') != 'paragraph':
                    raise TranslationValidationError('跨页修复必须只输出一个正文段落')
                block = blocks[0]
                if prev_fragment and curr_fragment:
                    coverage = reference_english_coverage(
                        prev_fragment + '\n' + curr_fragment, [block]
                    )
                    if coverage < MIN_SEAM_COVERAGE:
                        raise TranslationValidationError(
                            f'跨页修复输出遗漏前页或后页原文（覆盖 {coverage:.0%}）'
                        )
                block['cross_page'] = True
                block['pages'] = [prev_page_no, page_no]
                return {
                    'block': block,
                    'usage': acc,
                    'attempts': attempt,
                    'elapsed_ms': int((time.perf_counter() - started) * 1000),
                }
            except TranslationValidationError as exc:
                last_error = str(exc)
                logger.warning('Cross-page repair attempt %s/%s invalid (%s–%s): %s',
                               attempt, max_attempts, prev_page_no, page_no, last_error)
        if attempt < max_attempts:
            time.sleep(RETRY_BACKOFF_SECONDS * attempt)
    raise PageTranslationError(
        f'跨页段落修复重试 {max_attempts} 次后仍失败：{last_error}',
        attempts=max_attempts, usage=acc,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        fatal=False,
    )


# ──────────────────────────── PDF 渲染与原图提取 ────────────────────────────

def get_pdf_page_count(pdf_path: str) -> int:
    import pymupdf
    doc = pymupdf.open(pdf_path)
    try:
        return int(doc.page_count)
    finally:
        doc.close()


def render_page_png(pdf_path: str, page_no: int, zoom: float = 2.0) -> bytes:
    """2× 渲染单页为 PNG（约 1224×1584，视觉模型侧最多约 1024 image tokens）。"""
    import pymupdf
    doc = pymupdf.open(pdf_path)
    try:
        page = doc[page_no - 1]
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pix.tobytes('png')
    finally:
        doc.close()


def _figure_regions_for_reference(page) -> List[Any]:
    """Figure graphic regions (with their embedded labels) to exclude from omission checks.

    The prompt asks the model to translate captions, not the tiny tick labels,
    legends, kernel names etc. drawn inside a figure. Counting those words as
    "missing English original" caused false positives on figure-heavy pages
    (for example, a figure-heavy appendix page where a valid translation
    scored only 58.5%).
    """
    import pymupdf
    page_area = page.rect.width * page.rect.height
    graphics: List[Any] = []
    try:
        clusters = page.cluster_drawings()
    except Exception:
        clusters = []
    for rect in clusters:
        if rect.width >= 40 and rect.height >= 18:
            graphics.append(pymupdf.Rect(rect))
    seen_xrefs = set()
    for img in page.get_images(full=True):
        xref = img[0]
        if xref in seen_xrefs:
            continue
        seen_xrefs.add(xref)
        try:
            rects = page.get_image_rects(xref)
        except Exception:
            rects = []
        for rect in rects:
            if rect.width * rect.height > 0.85 * page_area:
                continue
            if rect.width >= 40 and rect.height >= 18:
                graphics.append(pymupdf.Rect(rect))
    if not graphics:
        return []
    blocks = [(pymupdf.Rect(b[0], b[1], b[2], b[3]), b[4])
              for b in page.get_text('blocks')]
    regions: List[Any] = []
    for rect, text in blocks:
        m = CAPTION_RE.match(text.strip())
        if not m or not m.group(1).lower().startswith('fig'):
            continue
        cap_rect = rect
        below = []
        for g in graphics:
            if g.y1 > cap_rect.y0 + 2:
                continue
            gap = cap_rect.y0 - g.y1
            if gap < -2 or gap > 60:
                continue
            overlap = min(g.x1, cap_rect.x1) - max(g.x0, cap_rect.x0)
            if overlap < 0.25 * min(g.width, cap_rect.width):
                continue
            below.append((gap, g))
        if not below:
            continue
        below.sort(key=lambda t: t[0])
        best_gap, base = below[0]
        base = pymupdf.Rect(base)
        for gap, g in below[1:]:
            if gap <= best_gap + 8:
                base |= g
        # Expand sideways/upwards to include tick labels and legends, but stop
        # just above the caption so the caption itself is still required.
        region = pymupdf.Rect(
            base.x0 - 12, base.y0 - 10, base.x1 + 12,
            min(base.y1 + 6, cap_rect.y0 - 1),
        ) & page.rect
        regions.append(region)
    return regions


def extract_page_reference_text(pdf_path: str, page_no: int) -> str:
    """PyMuPDF prose text for omission checks, excluding words inside figures."""
    import pymupdf
    doc = pymupdf.open(pdf_path)
    try:
        page = doc[page_no - 1]
        try:
            regions = _figure_regions_for_reference(page)
        except Exception:
            regions = []
        if not regions:
            return page.get_text() or ''
        kept = []
        for b in page.get_text('blocks'):
            rect = pymupdf.Rect(b[0], b[1], b[2], b[3])
            if any(rect.intersects(region) for region in regions):
                continue
            kept.append(b[4])
        return '\n'.join(kept)
    finally:
        doc.close()


def _paper_figure_dir(paper_id: int) -> str:
    return os.path.join(db.FIGURE_DIR, f'paper_{int(paper_id)}')


def clear_paper_assets(paper_id: int) -> None:
    shutil.rmtree(_paper_figure_dir(paper_id), ignore_errors=True)


def extract_page_figure_assets(pdf_path: str, paper_id: int, page_no: int,
                               out_dir: Optional[str] = None) -> Dict[int, str]:
    """从 PDF 真实版面裁出本页 ``Figure N`` 原图，返回 ``{N: 图片 URL}``。

    同时支持矢量图（``cluster_drawings`` 图形簇）和嵌入位图。裁图会并入
    图内文字（刻度/图例/标签），但不会包含图注或正文。失败时由调用方降级
    为仅文字翻译。
    """
    import pymupdf
    out_dir = out_dir or _paper_figure_dir(paper_id)
    os.makedirs(out_dir, exist_ok=True)
    doc = pymupdf.open(pdf_path)
    try:
        page = doc[page_no - 1]
        page_area = page.rect.width * page.rect.height
        graphics: List[Any] = []
        try:
            for rect in page.cluster_drawings():
                if rect.width >= 40 and rect.height >= 18:
                    graphics.append(pymupdf.Rect(rect))
        except Exception as exc:  # pragma: no cover - 依赖具体 PDF 的矢量结构
            logger.warning('cluster_drawings failed for paper %s p%s: %s',
                           paper_id, page_no, exc)
        seen_xrefs = set()
        for img in page.get_images(full=True):
            xref = img[0]
            if xref in seen_xrefs:
                continue
            seen_xrefs.add(xref)
            try:
                rects = page.get_image_rects(xref)
            except Exception:
                rects = []
            for rect in rects:
                # 整页扫描图/背景图不是可单独插入的 Figure。
                if rect.width * rect.height > 0.85 * page_area:
                    continue
                if rect.width >= 40 and rect.height >= 18:
                    graphics.append(pymupdf.Rect(rect))

        blocks = []
        for b in page.get_text('blocks'):
            blocks.append((pymupdf.Rect(b[0], b[1], b[2], b[3]), b[4]))
        captions = []
        for rect, text in blocks:
            m = CAPTION_RE.match(text.strip())
            if m and m.group(1).lower().startswith('fig'):
                captions.append((int(m.group(2)), rect))

        result: Dict[int, str] = {}
        for number, cap_rect in captions:
            above = []
            for g in graphics:
                if g.y1 > cap_rect.y0 + 2:
                    continue
                gap = cap_rect.y0 - g.y1
                if gap < -2 or gap > 60:
                    continue
                overlap = min(g.x1, cap_rect.x1) - max(g.x0, cap_rect.x0)
                if overlap < 0.25 * min(g.width, cap_rect.width):
                    continue
                above.append((gap, g))
            if not above:
                logger.info('No graphic found above Figure %s caption (paper %s p%s)',
                            number, paper_id, page_no)
                continue
            above.sort(key=lambda t: t[0])
            best_gap, base = above[0]
            base = pymupdf.Rect(base)
            # 同一图注上方、紧邻的多个图形部件视为一张多子图。
            for gap, g in above[1:]:
                if gap <= best_gap + 8:
                    base |= g
            band = pymupdf.Rect(base.x0 - 8, base.y0 - 14,
                                base.x1 + 8, cap_rect.y0 - 3)
            crop = pymupdf.Rect(base)
            for rect, text in blocks:
                if rect.y1 > cap_rect.y0 + 1:
                    continue
                if rect.intersects(band):
                    crop |= rect
            crop = pymupdf.Rect(crop.x0 - 3, crop.y0 - 3,
                                crop.x1 + 3, crop.y1 + 3) & page.rect
            if crop.width < 10 or crop.height < 10:
                continue
            filename = f'page{page_no}_figure{number}.png'
            path = os.path.join(out_dir, filename)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=crop, alpha=False)
            pix.save(path)
            result[number] = f'/figures/{int(paper_id)}/{filename}'
        return result
    finally:
        doc.close()


def attach_figures_to_blocks(blocks: List[dict], figures: Dict[int, str]) -> None:
    """按 ``Figure N`` 图注锚点把原图 URL 挂到 figure_caption block 上。"""
    if not figures:
        return
    for block in blocks:
        if block.get('type') != 'figure_caption':
            continue
        m = FIGURE_CAPTION_RE.match(block.get('original') or '')
        if not m:
            continue
        number = int(m.group(1))
        if number in figures:
            block['image_url'] = figures[number]


# ──────────────────────────── 状态查询 / 任务控制 ────────────────────────────

def get_translation_state(paper_id: int) -> Optional[dict]:
    """返回某篇论文的翻译任务 + 每页状态/结构化 blocks；无任务返回 None。"""
    with db.Session() as s:
        job = s.query(db.TranslationJob).filter(
            db.TranslationJob.paper_id == int(paper_id)
        ).first()
        if not job:
            return None
        data = job.to_dict()
        pages = []
        for p in sorted(job.pages, key=lambda x: x.page_number):
            pages.append({
                'id': p.id,
                'page_number': p.page_number,
                'status': p.status,
                'blocks': p.get_blocks(),
                'error_msg': p.error_msg,
                'attempts': p.attempts or 0,
                'api_calls': p.api_calls or 0,
                'prompt_tokens': p.prompt_tokens or 0,
                'completion_tokens': p.completion_tokens or 0,
                'reasoning_tokens': p.reasoning_tokens or 0,
                'elapsed_ms': p.elapsed_ms or 0,
            })
        data['pages'] = pages
        data['completed_pages'] = sum(1 for p in pages if p['status'] == 'done')
        data['failed_pages'] = sum(1 for p in pages if p['status'] == 'error')
        data['pending_pages'] = sum(1 for p in pages if p['status'] in ('pending', 'processing'))
        data['is_active'] = data['status'] in ACTIVE_JOB_STATUSES
        data['prompt_tokens'] = sum(p['prompt_tokens'] for p in pages)
        data['completion_tokens'] = sum(p['completion_tokens'] for p in pages)
        data['reasoning_tokens'] = sum(p['reasoning_tokens'] for p in pages)
        return data


def translation_job_active(paper_id: int) -> bool:
    with db.Session() as s:
        return s.query(db.TranslationJob.id).filter(
            db.TranslationJob.paper_id == int(paper_id),
            db.TranslationJob.status.in_(ACTIVE_JOB_STATUSES),
        ).first() is not None


_cancel_events: Dict[int, threading.Event] = {}
_cancel_lock = threading.Lock()


def _get_cancel_event(paper_id: int) -> threading.Event:
    with _cancel_lock:
        event = _cancel_events.get(int(paper_id))
        if event is None:
            event = threading.Event()
            _cancel_events[int(paper_id)] = event
        return event


def request_cancel_translation(paper_id: int) -> Tuple[bool, str]:
    pid = int(paper_id)
    with db.Session() as s:
        job = s.query(db.TranslationJob).filter(
            db.TranslationJob.paper_id == pid
        ).first()
        if not job or job.status not in ('pending', 'running'):
            return False, '当前没有正在进行的翻译任务'
        job.status = 'cancelling'
        job.error_msg = '正在取消，等待当前页返回后停止…'
        s.commit()
    _get_cancel_event(pid).set()
    return True, '已请求取消：当前页返回后会停止，已完成页面会保留'


def _sync_job_counts(job) -> None:
    job.completed_pages = sum(1 for p in job.pages if p.status == 'done')
    job.failed_pages = sum(1 for p in job.pages if p.status == 'error')


def _record_page_failure(paper_id: int, page_no: int, error: str,
                         attempts: int = 0, usage: Optional[dict] = None,
                         elapsed_ms: int = 0) -> None:
    with db.Session() as s:
        job = s.query(db.TranslationJob).filter(
            db.TranslationJob.paper_id == int(paper_id)
        ).first()
        if not job:
            return
        page = next((p for p in job.pages if p.page_number == page_no), None)
        if page is None:
            return
        page.attempts = (page.attempts or 0) + int(attempts or 0)
        usage = usage or {}
        page.api_calls = (page.api_calls or 0) + int(usage.get('api_calls') or 0)
        page.prompt_tokens = (page.prompt_tokens or 0) + int(usage.get('prompt_tokens') or 0)
        page.completion_tokens = (page.completion_tokens or 0) + int(usage.get('completion_tokens') or 0)
        page.reasoning_tokens = (page.reasoning_tokens or 0) + int(usage.get('reasoning_tokens') or 0)
        page.elapsed_ms = (page.elapsed_ms or 0) + int(elapsed_ms or 0)
        page.status = 'error'
        page.error_msg = (error or '未知错误')[:2000]
        page.blocks_json = None
        _sync_job_counts(job)
        s.commit()


def start_translation_job(paper_id: int, *, force_all: bool = False,
                          only_pages: Optional[Iterable[int]] = None) -> Tuple[bool, str]:
    """创建/重置持久化任务并提交到后台线程。

    * 默认：新任务翻译全部页；已有任务只继续非 done 的页。
    * ``force_all``：清空旧结果与原图缓存，全部重译。
    * ``only_pages``：只重译指定页（用于失败页/单页重试）。
    """
    pid = int(paper_id)
    paper = db.get_paper(pid)
    if not paper:
        return False, '论文不存在'
    if paper.level != 'deep_read':
        return False, '仅精读级论文支持 AI 逐页精翻'
    pdf_path = paper.pdf_path
    if not pdf_path or not os.path.exists(pdf_path):
        return False, '找不到论文 PDF，请先下载或上传 PDF'
    try:
        _get_vision_config()
    except PageTranslationError as exc:
        return False, str(exc)
    try:
        total_pages = get_pdf_page_count(pdf_path)
    except Exception as exc:
        return False, f'无法读取 PDF：{exc}'
    if total_pages <= 0:
        return False, 'PDF 没有可翻译的页面'

    only: Optional[List[int]] = None
    if only_pages is not None:
        try:
            only = sorted({int(n) for n in only_pages})
        except (TypeError, ValueError):
            return False, '页码参数非法'
        if not only:
            return False, '没有指定要翻译的页码'
        if any(n < 1 or n > total_pages for n in only):
            return False, f'页码超出范围（1–{total_pages}）'

    from core.tasks import is_running, submit
    if is_running(pid):
        return False, '该论文已有后台任务在运行，请等待完成或稍后再试'

    now = datetime.datetime.utcnow()
    with db.Session() as s:
        job = s.query(db.TranslationJob).filter(
            db.TranslationJob.paper_id == pid
        ).first()
        if job and job.status in ACTIVE_JOB_STATUSES:
            return False, '翻译任务已在运行，请等待完成或先取消'
        if job is None:
            job = db.TranslationJob(paper_id=pid, status='pending',
                                    total_pages=total_pages)
            s.add(job)
            s.flush()
        else:
            if force_all:
                job.pages.clear()
                s.flush()
            job.total_pages = total_pages
            job.status = 'pending'
            job.error_msg = None
            job.current_page = None
            job.started_at = now
            job.finished_at = None

        existing = {p.page_number: p for p in job.pages}
        for n in [k for k in existing if k > total_pages]:
            job.pages.remove(existing.pop(n))
        for n in range(1, total_pages + 1):
            if n not in existing:
                p = db.TranslationPage(page_number=n, status='pending')
                job.pages.append(p)
                existing[n] = p

        if force_all:
            targets = list(range(1, total_pages + 1))
        elif only is not None:
            targets = only
        else:
            targets = sorted(n for n, p in existing.items() if p.status != 'done')
        if not targets:
            s.rollback()
            return False, '所有页面都已翻译完成；如需重新生成请点击「重新翻译全部」'

        for n in targets:
            p = existing[n]
            p.status = 'pending'
            p.error_msg = None
            p.blocks_json = None
        job.completed_pages = sum(1 for p in job.pages if p.status == 'done')
        job.failed_pages = sum(1 for p in job.pages if p.status == 'error')
        kept_done = job.completed_pages
        s.commit()

    if force_all:
        clear_paper_assets(pid)
    _get_cancel_event(pid).clear()
    ok = submit(pid, run_translation_job)
    if not ok:
        with db.Session() as s:
            job = s.query(db.TranslationJob).filter(
                db.TranslationJob.paper_id == pid
            ).first()
            if job and job.status in ACTIVE_JOB_STATUSES:
                job.status = 'interrupted'
                job.error_msg = '后台任务繁忙，未启动，请稍后重试'
                s.commit()
        return False, '后台任务繁忙，未启动，请稍后重试'
    if only is not None:
        return True, f'已提交第 {", ".join(str(n) for n in only)} 页的重译任务'
    if force_all:
        return True, f'已开始重新翻译全部 {total_pages} 页，后台运行中…'
    if kept_done:
        return True, f'已继续翻译未完成页面（已完成 {kept_done}/{total_pages} 页保留）…'
    return True, f'已开始 AI 逐页精翻，共 {total_pages} 页，后台运行中…'


def _finalize_job(job, cancel_event: threading.Event, first_error: str) -> None:
    pages = list(job.pages)
    done = sum(1 for p in pages if p.status == 'done')
    failed = sum(1 for p in pages if p.status == 'error')
    pending = sum(1 for p in pages if p.status in ('pending', 'processing'))
    job.completed_pages = done
    job.failed_pages = failed
    job.current_page = None
    job.finished_at = datetime.datetime.utcnow()
    if pending == 0 and failed == 0 and done == job.total_pages:
        job.status = 'done'
        job.error_msg = None
    elif cancel_event.is_set():
        job.status = 'cancelled'
        job.error_msg = f'已取消，已完成 {done}/{job.total_pages} 页，已完成页面已保留，可继续翻译'
    elif done > 0:
        job.status = 'partial'
        msg = f'已完成 {done}/{job.total_pages} 页，{failed} 页失败'
        if pending:
            msg += f'，{pending} 页未翻译'
        job.error_msg = msg + (f'：{first_error}' if first_error else '，可点击继续翻译或重试失败页')
    else:
        job.status = 'error'
        msg = f'已完成 {done}/{job.total_pages} 页，{failed} 页失败'
        if pending:
            msg += f'，{pending} 页未翻译'
        job.error_msg = msg + (f'：{first_error}' if first_error else '')


def run_translation_job(paper_id: int) -> None:
    """后台 worker：串行处理所有 pending 页面，逐页落库，最后汇总任务状态。"""
    pid = int(paper_id)
    cancel_event = _get_cancel_event(pid)
    first_error = ''
    try:
        with db.Session() as s:
            job = s.query(db.TranslationJob).filter(
                db.TranslationJob.paper_id == pid
            ).first()
            if not job:
                return
            job.status = 'running'
            job.error_msg = None
            job.current_page = None
            job.finished_at = None
            if job.started_at is None:
                job.started_at = datetime.datetime.utcnow()
            s.commit()
            page_numbers = [p.page_number for p in sorted(job.pages, key=lambda x: x.page_number)
                            if p.status == 'pending']
            paper = s.query(db.Paper).get(pid)
            pdf_path = paper.pdf_path if paper else None
        if not pdf_path or not os.path.exists(pdf_path):
            raise RuntimeError('找不到论文 PDF')

        for page_no in page_numbers:
            if cancel_event.is_set():
                break
            with db.Session() as s:
                job = s.query(db.TranslationJob).filter(
                    db.TranslationJob.paper_id == pid
                ).first()
                page = next((p for p in job.pages if p.page_number == page_no), None)
                if page is None or page.status != 'pending':
                    continue
                page.status = 'processing'
                page.error_msg = None
                job.current_page = page_no
                s.commit()
            try:
                image_png = render_page_png(pdf_path, page_no)
                reference_text = None
                try:
                    reference_text = extract_page_reference_text(pdf_path, page_no)
                except Exception as ref_exc:
                    logger.warning('Reference text extraction failed for paper %s p%s: %s',
                                   pid, page_no, ref_exc)
                result = translate_page_image(image_png, page_no,
                                               reference_text=reference_text)
                blocks = result['blocks']
                if any(b.get('type') == 'figure_caption' and
                       FIGURE_CAPTION_RE.match(b.get('original') or '') for b in blocks):
                    try:
                        figures = extract_page_figure_assets(pdf_path, pid, page_no)
                        attach_figures_to_blocks(blocks, figures)
                    except Exception as fig_exc:
                        # 图片只是增强项：裁图失败不能丢掉已经成功的翻译。
                        logger.warning('Figure extraction failed for paper %s p%s: %s',
                                       pid, page_no, fig_exc)

                usage = dict(result['usage'])
                attempts = int(result['attempts'])
                elapsed_ms = int(result.get('elapsed_ms') or 0)
                merged_prev_blocks = None
                merged_next_blocks = None
                merged_next_page_no = None
                # 检查与上一页的接缝：如果上一页末段被分页截断、本页以小写续接，
                # 用两页图片做一次只针对该跨页段落的修复，合并后挂在上一页末尾。
                prev_blocks, next_blocks = [], []
                with db.Session() as s:
                    job_peek = s.query(db.TranslationJob).filter(
                        db.TranslationJob.paper_id == pid
                    ).first()
                    prev_row = next((p for p in job_peek.pages
                                     if p.page_number == page_no - 1), None) if job_peek else None
                    if prev_row is not None and prev_row.status == 'done':
                        prev_blocks = prev_row.get_blocks()
                    next_row = next((p for p in job_peek.pages
                                     if p.page_number == page_no + 1), None) if job_peek else None
                    if next_row is not None and next_row.status == 'done':
                        next_blocks = next_row.get_blocks()
                if prev_blocks and blocks and needs_cross_page_repair(prev_blocks[-1], blocks[0]):
                    try:
                        repaired = repair_cross_page_boundary(
                            pdf_path, page_no - 1, page_no,
                            prev_fragment=prev_blocks[-1].get('original') or '',
                            curr_fragment=blocks[0].get('original') or '',
                        )
                    except PageTranslationError as rep_exc:
                        _merge_usage_totals(usage, rep_exc.usage)
                        attempts += rep_exc.attempts
                        elapsed_ms += rep_exc.elapsed_ms
                        logger.warning('Cross-page repair failed for paper %s pages %s–%s: %s',
                                       pid, page_no - 1, page_no, rep_exc)
                    except Exception as rep_exc:  # pragma: no cover - defensive
                        logger.warning('Cross-page repair unexpected error for paper %s pages %s–%s: %s',
                                       pid, page_no - 1, page_no, rep_exc)
                    else:
                        _merge_usage_totals(usage, repaired['usage'])
                        attempts += repaired['attempts']
                        elapsed_ms += repaired['elapsed_ms']
                        prev_blocks[-1] = repaired['block']
                        merged_prev_blocks = prev_blocks
                        blocks = blocks[1:]
                        logger.info('Merged cross-page paragraph for paper %s pages %s–%s',
                                    pid, page_no - 1, page_no)
                # 单页重试时下一页可能早已 done：对称检查与下一页的接缝，避免漏掉
                # 上次失败页之后那条边界。成功后合并块挂在本页末尾并删掉下页首块。
                if blocks and next_blocks and needs_cross_page_repair(blocks[-1], next_blocks[0]):
                    try:
                        repaired = repair_cross_page_boundary(
                            pdf_path, page_no, page_no + 1,
                            prev_fragment=blocks[-1].get('original') or '',
                            curr_fragment=next_blocks[0].get('original') or '',
                        )
                    except PageTranslationError as rep_exc:
                        _merge_usage_totals(usage, rep_exc.usage)
                        attempts += rep_exc.attempts
                        elapsed_ms += rep_exc.elapsed_ms
                        logger.warning('Cross-page repair failed for paper %s pages %s–%s: %s',
                                       pid, page_no, page_no + 1, rep_exc)
                    except Exception as rep_exc:  # pragma: no cover - defensive
                        logger.warning('Cross-page repair unexpected error for paper %s pages %s–%s: %s',
                                       pid, page_no, page_no + 1, rep_exc)
                    else:
                        _merge_usage_totals(usage, repaired['usage'])
                        attempts += repaired['attempts']
                        elapsed_ms += repaired['elapsed_ms']
                        blocks[-1] = repaired['block']
                        merged_next_blocks = next_blocks[1:]
                        merged_next_page_no = page_no + 1
                        logger.info('Merged cross-page paragraph for paper %s pages %s–%s',
                                    pid, page_no, page_no + 1)
                with db.Session() as s:
                    job = s.query(db.TranslationJob).filter(
                        db.TranslationJob.paper_id == pid
                    ).first()
                    page = next(p for p in job.pages if p.page_number == page_no)
                    page.attempts = (page.attempts or 0) + int(attempts)
                    page.api_calls = (page.api_calls or 0) + int(usage.get('api_calls') or 0)
                    page.prompt_tokens = (page.prompt_tokens or 0) + int(usage.get('prompt_tokens') or 0)
                    page.completion_tokens = (page.completion_tokens or 0) + int(usage.get('completion_tokens') or 0)
                    page.reasoning_tokens = (page.reasoning_tokens or 0) + int(usage.get('reasoning_tokens') or 0)
                    page.elapsed_ms = (page.elapsed_ms or 0) + int(elapsed_ms)
                    page.blocks_json = json.dumps(blocks, ensure_ascii=False)
                    page.status = 'done'
                    page.error_msg = None
                    if merged_prev_blocks is not None:
                        prev_page = next((p for p in job.pages
                                          if p.page_number == page_no - 1), None)
                        if prev_page is not None and prev_page.status == 'done':
                            prev_page.blocks_json = json.dumps(merged_prev_blocks,
                                                               ensure_ascii=False)
                    if merged_next_blocks is not None:
                        next_page = next((p for p in job.pages
                                          if p.page_number == merged_next_page_no), None)
                        if next_page is not None and next_page.status == 'done':
                            next_page.blocks_json = json.dumps(merged_next_blocks,
                                                               ensure_ascii=False)
                    _sync_job_counts(job)
                    s.commit()
            except PageTranslationError as exc:
                msg = str(exc) or '翻译失败'
                if not first_error:
                    first_error = msg
                logger.error('Page translation failed for paper %s p%s: %s', pid, page_no, msg)
                _record_page_failure(pid, page_no, msg, exc.attempts,
                                     exc.usage, exc.elapsed_ms)
                if exc.fatal:
                    break
            except Exception as exc:
                msg = f'{type(exc).__name__}: {exc}'
                if not first_error:
                    first_error = msg
                logger.exception('Unexpected failure translating paper %s p%s', pid, page_no)
                _record_page_failure(pid, page_no, msg)
    except Exception as exc:
        first_error = first_error or f'{type(exc).__name__}: {exc}'
        logger.exception('Translation job crashed for paper %s', pid)
    finally:
        try:
            with db.Session() as s:
                job = s.query(db.TranslationJob).filter(
                    db.TranslationJob.paper_id == pid
                ).first()
                if job is not None and job.status in ACTIVE_JOB_STATUSES:
                    _finalize_job(job, cancel_event, first_error)
                    s.commit()
        except Exception:
            logger.exception('Failed to finalize translation job for paper %s', pid)
        with _cancel_lock:
            _cancel_events.pop(pid, None)
