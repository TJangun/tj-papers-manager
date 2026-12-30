"""把 LaTeX 的 `\\(…\\)` / `\\[…\\]` 定界符改写成 `dcc.Markdown` 真正能渲染的 `$` 形式。

为什么需要这一层
----------------
`dcc.Markdown(mathjax=True)` 并不会对整段文本做 MathJax 排版。它会先用
remark-math 解析源码，只把解析出的 **math 节点** 渲染成 `<span>\\( … \\)</span>`，
再让 Dash 对这些 span 单独调用 `MathJax.typeset()`；而且 Dash 还把
`MathJax.config.startup.typeset` 设为 `false`，所以 MathJax 永远不会回头重扫页面。

而 remark-math 只认 `$`：它的行内 tokenizer 用 `value.indexOf('$')` 定位，
块级 tokenizer 要 `$$` 围栏。于是大模型最常输出的 `\\( … \\)` / `\\[ … \\]`
在 remark-math 眼里不是数学；markdown 随后把反斜杠当转义吃掉，读者看到的是
`(X \\rightarrow C)` 这样的原始 LaTeX。

`normalize_math_delimiters()` 在文本进入 `dcc.Markdown` 之前做这层改写，
并跳过围栏代码块与行内代码，避免误伤正则、命令行、以及"如何写 LaTeX"这类
字面示例。
"""

import re
from typing import Iterator, Match, Tuple

# 围栏代码块起始行：最多三个空格缩进 + 至少三个 ` 或 ~
_FENCE_RE = re.compile(r'^ {0,3}(?P<fence>`{3,}|~{3,})')

# 行内代码：`...` / ``...``（闭合的反引号数量必须与开启一致）
_INLINE_CODE_RE = re.compile(r'(?P<ticks>`+)(?P<body>.*?)(?P=ticks)', re.S)

# (?<!\\) 用来放过 `\\[`（转义反斜杠 + 方括号）这种写法。
_INLINE_MATH_RE = re.compile(r'(?<!\\)\\\((?P<body>.*?)(?<!\\)\\\)', re.S)
_DISPLAY_MATH_RE = re.compile(r'(?<!\\)\\\[(?P<body>.*?)(?<!\\)\\\]', re.S)


def normalize_math_delimiters(text: str) -> str:
    """把反斜杠定界符的 LaTeX 改写成 `$` / `$$`，代码块与行内代码原样保留。

    没有需要改写的定界符时原样返回（这个函数在每次聊天轮询时都会被调用）。
    """
    if not text or ('\\(' not in text and '\\[' not in text):
        return text

    out = []
    for is_code, chunk in _iter_regions(text):
        out.append(chunk if is_code else _normalize_prose(chunk))
    return ''.join(out)


def _iter_regions(text: str) -> Iterator[Tuple[bool, str]]:
    """按顺序切出 (是否代码块, 片段)；所有片段拼回去等于原文。

    行内代码不在这里处理，留给 `_normalize_prose`，因为块级围栏需要
    整行状态，而行内代码可能出现在围栏之外的任意位置。
    """
    fence = None            # (字符, 长度)
    region_start = 0
    pos = 0
    while True:
        nl = text.find('\n', pos)
        line_end = len(text) if nl == -1 else nl
        line = text[pos:line_end]

        if fence is None:
            m = _FENCE_RE.match(line)
            if m:
                if pos > region_start:
                    yield False, text[region_start:pos]
                f = m.group('fence')
                fence = (f[0], len(f))
                region_start = pos
        else:
            stripped = line.strip()
            if stripped and set(stripped) == {fence[0]} and len(stripped) >= fence[1]:
                fence = None
                yield True, text[region_start:line_end]
                # 保留闭合围栏行末尾的换行，让下一段从换行处接上
                region_start = line_end

        if nl == -1:
            break
        pos = nl + 1

    if region_start < len(text):
        yield fence is not None, text[region_start:]


def _normalize_prose(chunk: str) -> str:
    """改写普通文本里的数学定界符，跳过行内代码。"""
    if '\\(' not in chunk and '\\[' not in chunk:
        return chunk

    out = []
    pos = 0
    for m in _INLINE_CODE_RE.finditer(chunk):
        out.append(_convert_math(chunk[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(_convert_math(chunk[pos:]))
    return ''.join(out)


def _convert_math(text: str) -> str:
    if '\\(' in text:
        text = _INLINE_MATH_RE.sub(_inline_math, text)
    if '\\[' in text:
        text = _DISPLAY_MATH_RE.sub(lambda m: _display_math(m, text), text)
    return text


def _inline_math(match: Match) -> str:
    body = _one_line(match.group('body'))
    if not body:
        return match.group(0)
    # 用 $$…$$ 而不是 $…$：两者在 Dash 里都是 inlineMath 节点、都按行内渲染，
    # 但 remark-math 对单个 $ 有两条例外规则（开启符后不能是空格、闭合符后不能是
    # 数字），`\\(x\\)2` 这类会被静默丢弃。
    return '$$' + body + '$$'


def _display_math(match: Match, text: str) -> str:
    body = match.group('body')
    inner = body.strip('\n \t')
    if not inner:
        return match.group(0)

    line_start = text.rfind('\n', 0, match.start()) + 1
    if text[line_start:match.start()].strip():
        # \\[…\\] 出现在行中间：压成一行交给行内 tokenizer。否则插入的 `$$`
        # 会落在行首、被块级 tokenizer 当成开启围栏，而闭合行后面还跟着正文
        # （`$$ 正文`）不构成合法闭合围栏，整段后面的文字都会被吞进公式。
        return '$$' + _one_line(body) + '$$'

    # 独占一行的 \\[…\\] 是行间公式：交给块级 tokenizer 渲染成 display 模式。
    out = '$$\n' + inner + '\n$$'
    if match.end() < len(text) and text[match.end()] != '\n':
        # 闭合围栏必须独占一行，否则会被当成公式内容继续往后吞。
        out += '\n'
    return out


def _one_line(text: str) -> str:
    """折叠所有空白（含换行），保证公式落在单行内。"""
    return ' '.join(text.split())
