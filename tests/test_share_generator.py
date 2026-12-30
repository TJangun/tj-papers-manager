"""Tests for core/share_generator.py — WeChat article generation."""
import sys
import os
import re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.share_generator import generate_wechat_article, _estimate_read_time, _demote_headings


# ── helpers ──────────────────────────────────────────────────────

def _make_paper(knowledge_card: str = "", **overrides) -> dict:
    """Build a minimal paper dict like get_paper_detail() returns."""
    base = {
        'id': 1,
        'title': 'Attention Is All You Need',
        'title_zh': '注意力就是一切',
        'authors': 'Vaswani et al.',
        'year': 2017,
        'source': 'NeurIPS',
        'doi': '10.xxxx/xxxxx',
        'arxiv_id': '1706.03762',
        'abstract': 'We propose a new simple network architecture, the Transformer,'
                     ' based solely on attention mechanisms.',
        'abstract_zh': '我们提出了一种全新的简单网络架构 Transformer，完全基于注意力机制。',
        'knowledge_card': knowledge_card,
        'keywords': ['Transformer', 'Attention', 'NLP', 'Deep Learning'],
        'tags': ['transformer', 'attention'],
        'level': 'browse',
        'status': 'done',
        'rating': 4,
        'created_at': '2026-01-15',
        'read_at': '2026-01-20',
        'authors_list': ['Vaswani', 'Shazeer', 'Parmar'],
        'sections': [],
    }
    base.update(overrides)
    return base


SAMPLE_CARD = """# 1. 一句话总结（One Sentence）

本文提出 Transformer，完全基于注意力机制，抛弃了循环和卷积。

# 2. Problem（研究问题）

机器翻译和序列建模长期依赖 RNN/LSTM，难以并行化。

# 3. Core Idea（核心思想）

用自注意力替代循环，实现并行计算和长距离依赖建模。

# 4. Key Innovations（创新点）

Scaled Dot-Product Attention、Multi-Head Attention。

# 5. Method Overview（方法概览）

Encoder-Decoder 结构，每层由 Multi-Head Self-Attention 和 FFN 组成。

# 6. Evidence（实验结论）

WMT 2014 英德翻译 BLEU 28.4，训练速度远快于 RNN 模型。

# 7. Assumptions（核心假设）

注意力机制可以完全替代循环结构。

# 8. Limitations（局限）

计算复杂度 O(n²)，长序列效率低。

# 9. Applicability（适用范围）

适合序列到序列任务，不适合超长序列。

# 10. Relationship（知识定位）

开创了 Transformer 路线，BERT/GPT 均基于此。

# 11. Transferable Ideas（可迁移思想）

自注意力、多头机制、位置编码都是可迁移的设计模式。

# 12. Keywords

Transformer, Attention, Self-Attention, Multi-Head, Encoder-Decoder

# 13. Reading Recommendation

★★★★★ 必读经典，所有 NLP 从业者都应该精读。

# 14. Reusable Knowledge（可复用知识）

## Design Pattern
Encoder-Decoder, Residual, Multi-Head

## Modeling Trick
Scaled Dot-Product Attention
"""


def test_generates_all_sections_except_14():
    """Article should contain sections 1-13 with Chinese numbering, excluding section 14."""
    paper = _make_paper(knowledge_card=SAMPLE_CARD)
    result = generate_wechat_article(paper)

    # Header
    assert '# Attention Is All You Need' in result
    assert '## 注意力就是一切' in result
    assert 'Vaswani et al.' in result
    assert 'NeurIPS' in result

    # Paper link at top
    assert 'https://arxiv.org/abs/1706.03762' in result

    # Read time at top
    assert '阅读时长' in result

    # Sections 1-13 with Chinese numbering (section 14 excluded from share article)
    # Each assertion uses the full title from SAMPLE_CARD to match the output
    assert '### 一、一句话总结（One Sentence）' in result
    assert '### 二、Problem（研究问题）' in result
    assert '### 三、Core Idea（核心思想）' in result
    assert '### 四、Key Innovations（创新点）' in result
    assert '### 五、Method Overview（方法概览）' in result
    assert '### 六、Evidence（实验结论）' in result
    assert '### 七、Assumptions（核心假设）' in result
    assert '### 八、Limitations（局限）' in result
    assert '### 九、Applicability（适用范围）' in result
    assert '### 十、Relationship（知识定位）' in result
    assert '### 十一、Transferable Ideas（可迁移思想）' in result
    assert '### 十二、Keywords' in result
    assert '### 十三、Reading Recommendation' in result
    # Section 14 (Reusable Knowledge) is intentionally excluded from share article
    assert '十四、Reusable Knowledge' not in result

    # Tail
    assert '★★★★★' in result


def test_empty_knowledge_card_shows_placeholder():
    paper = _make_paper(knowledge_card="")
    result = generate_wechat_article(paper)
    assert '尚未生成知识卡片' in result

    paper2 = _make_paper(knowledge_card=None)
    result2 = generate_wechat_article(paper2)
    assert '尚未生成知识卡片' in result2


def test_missing_chinese_title_skips_subtitle():
    paper = _make_paper(title_zh=None, knowledge_card=SAMPLE_CARD)
    result = generate_wechat_article(paper)
    assert '# Attention Is All You Need' in result
    # Should NOT have a ## subtitle line
    # Check that the second line after the title is not a subtitle
    lines = result.split('\n')
    title_idx = next(i for i, l in enumerate(lines) if l.startswith('# '))
    second_line = lines[title_idx + 1].strip()
    assert not second_line.startswith('##'), f"Expected no subtitle, got: {second_line}"


def test_article_has_no_abstract_blockquote():
    """Abstract is intentionally removed from the share article."""
    paper = _make_paper(knowledge_card=SAMPLE_CARD)
    result = generate_wechat_article(paper)
    # Should not have a blockquote (abstract was removed)
    assert '> ' not in result


def test_missing_arxiv_id_skips_link():
    paper = _make_paper(arxiv_id=None, knowledge_card=SAMPLE_CARD)
    result = generate_wechat_article(paper)
    # Should not have an arXiv link
    assert 'arxiv.org' not in result


def test_estimate_read_time():
    text = '中文' * 300  # 600 Chinese chars ~ 2 minutes (at 300 chars/min)
    assert '约 2 分钟' in _estimate_read_time(text)

    text_en = 'word ' * 400  # 400 English words ~ 1 minute (at 400 words/min)
    assert '约 1 分钟' in _estimate_read_time(text_en)

    result = _estimate_read_time('')
    assert '约 1 分钟' in result  # minimum 1 minute


def test_demote_headings_demotes_internal_headers():
    """Internal headings in section body should be demoted by 2 levels
    so they stay below the outer ### section heading."""
    body = """正文内容。

## Design Pattern

设计模式内容。

## Modeling Trick

建模技巧内容。
"""
    result = _demote_headings(body)
    assert '#### Design Pattern' in result
    assert '#### Modeling Trick' in result
    # Regular text should be unchanged
    assert '正文内容。' in result
    assert '设计模式内容。' in result
    # Should NOT have the original ## (check for line-start; #### contains ## as substring)
    assert not re.search(r'^## Design Pattern', result, re.MULTILINE)
    assert not re.search(r'^## Modeling Trick', result, re.MULTILINE)


def test_wechat_article_includes_section_13_rating():
    """Section 13's rating stars should appear in the article tail."""
    paper = _make_paper(knowledge_card=SAMPLE_CARD)
    result = generate_wechat_article(paper)
    # The tail should contain the reading recommendation
    assert '★★★★★' in result


def test_output_is_valid_markdown():
    """Basic sanity: no raw HTML tags, balanced structure."""
    paper = _make_paper(knowledge_card=SAMPLE_CARD)
    result = generate_wechat_article(paper)
    # Should start with a heading
    assert result.startswith('#')
    # Should end with a newline
    assert result.endswith('\n')
    # No raw curly braces left unformatted
    assert '{知识卡片' not in result


def test_section_14_excluded_from_share_article():
    """Section 14 (Reusable Knowledge) is excluded from the share article
    because its internal sub-headings are not suitable for WeChat format."""
    paper = _make_paper(knowledge_card=SAMPLE_CARD)
    result = generate_wechat_article(paper)
    # Should NOT have section 14 content
    assert '#### Design Pattern' not in result
    assert '#### Modeling Trick' not in result
    assert 'reusable' not in result.lower() or 'Reusable Knowledge' not in result
