"""Tests for core/latex.py::normalize_math_delimiters.

`dcc.Markdown(mathjax=True)` only builds math nodes for `$` / `$$` (remark-math
triggers on `$` alone), so the `\\(…\\)` / `\\[…\\]` that LLMs emit must be
rewritten before rendering or the reader sees raw LaTeX.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.latex import _iter_regions, normalize_math_delimiters


def test_inline_backslash_math_becomes_dollar_math():
    assert normalize_math_delimiters(r'点击事件依赖 \(X \rightarrow C\)。') == \
        '点击事件依赖 $$X \\rightarrow C$$。'


def test_inline_math_inside_bold_and_lists():
    src = r'- 第 II 节：**\(C=\{(u,i)\in D\}\)** 是点击空间'
    assert normalize_math_delimiters(src) == \
        '- 第 II 节：**$$C=\\{(u,i)\\in D\\}$$** 是点击空间'


def test_display_math_on_its_own_line_becomes_a_fence_block():
    src = '公式如下：\n\n\\[\n|L_{ideal}-L_{naive}|\\neq 0\n\\]\n\n结束'
    out = normalize_math_delimiters(src)
    assert out == '公式如下：\n\n$$\n|L_{ideal}-L_{naive}|\\neq 0\n$$\n\n结束'


def test_display_math_on_a_single_line_becomes_a_fence_block():
    src = '\\[E = mc^2\\]\n后文'
    assert normalize_math_delimiters(src) == '$$\nE = mc^2\n$$\n后文'


def test_display_math_mid_line_is_kept_on_one_line():
    src = '其中 \\[P(y=1|x)\\] 表示后验。'
    assert normalize_math_delimiters(src) == '其中 $$P(y=1|x)$$ 表示后验。'


def test_display_math_followed_by_text_gets_a_line_break():
    # 闭合围栏必须独占一行，否则会被当成公式内容继续往后吞。
    src = '\\[a=b\\] 后面还有文字'
    assert normalize_math_delimiters(src) == '$$\na=b\n$$\n 后面还有文字'


def test_inner_whitespace_is_trimmed_but_kept_on_one_line():
    assert normalize_math_delimiters(r'\( x + y \)') == '$$x + y$$'
    assert normalize_math_delimiters('$$\n  a = b\n$$') == '$$\n  a = b\n$$'
    assert normalize_math_delimiters('\\(a\n b\\)') == '$$a b$$'


def test_fenced_code_block_is_untouched():
    src = '示例：\n\n```python\nre.sub(r"\\[", "$$", s)\n```\n\n结束'
    assert normalize_math_delimiters(src) == src


def test_tilde_fence_is_untouched():
    src = '~~~\n\\(x\\)\n~~~\n'
    assert normalize_math_delimiters(src) == src


def test_unterminated_fence_is_untouched():
    src = '```\n\\(x\\)\n'
    assert normalize_math_delimiters(src) == src


def test_inline_code_span_is_untouched():
    src = r'写成 `\(x\)` 就是行内代码'
    assert normalize_math_delimiters(src) == src


def test_double_inline_code_span_is_untouched():
    src = '写成 ``\\(x\\)`` 还是代码'
    assert normalize_math_delimiters(src) == src


def test_escaped_backslash_before_bracket_is_untouched():
    src = r'正则写法 \\[0-9\\] 表示字符组'
    assert normalize_math_delimiters(src) == src


def test_text_without_delimiters_is_returned_unchanged():
    src = '没有任何公式，只有 $$已经渲染过的$$ 和 $行内$。'
    assert normalize_math_delimiters(src) is src
    assert normalize_math_delimiters('') == ''


def test_unclosed_delimiter_is_left_alone():
    # 流式输出到一半时会出现半个定界符，不能把它吃掉。
    assert normalize_math_delimiters(r'公式 \(x + y') == r'公式 \(x + y'


def test_searchable_variables_keep_their_subscripts():
    src = r'\(\hat v\) 几乎不受约束，而 \(\hat c \cdot \hat v\) 是乘积。'
    assert normalize_math_delimiters(src) == \
        '$$\\hat v$$ 几乎不受约束，而 $$\\hat c \\cdot \\hat v$$ 是乘积。'


def test_real_chat_reply_shape():
    src = (
        '见第 II-B 节：\n\n'
        r'\['
        '\n'
        r'L_{ESMM}=L_{CTR}+L_{CTCVR},\quad L_{CTCVR}=\mathbb{E}_{(u,i)\in D}'
        '\n'
        r'\]'
        '\n\n'
        r'即 \(\hat c \times \hat v\) 的乘积形式。'
    )
    out = normalize_math_delimiters(src)
    assert '$$\nL_{ESMM}=L_{CTR}+L_{CTCVR},\\quad L_{CTCVR}=\\mathbb{E}_{(u,i)\\in D}\n$$' in out
    assert '$$\\hat c \\times \\hat v$$' in out
    assert '\\[' not in out and '\\]' not in out
    assert '\\(' not in out and '\\)' not in out


def test_regions_tile_the_original_text():
    # _iter_regions 靠下标切片，切错会静默丢字符 —— 拼回去必须等于原文。
    samples = [
        '普通文本\n\n```python\ncode\n```\n尾巴',
        '```\nonly code\n```',
        '没有代码块',
        '前\n~~~\na\n~~~\n后\n',
        '尾部换行\n',
        '```\n未闭合\n',
        '',
    ]
    for src in samples:
        assert ''.join(chunk for _, chunk in _iter_regions(src)) == src
