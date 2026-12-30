"""Tests for core/share_generator.py::parse_knowledge_card — splitting the
knowledge-card Markdown into numbered sections.
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.share_generator import parse_knowledge_card


SAMPLE_MD = """# 1. 一句话总结

这篇论文解决了一个问题。

## 2. Problem

作者想解决什么问题。

### 3. Core Idea

核心思想内容。
"""


def test_empty_returns_empty():
    assert parse_knowledge_card("") == []
    assert parse_knowledge_card(None) == []


def test_splits_on_hashtag_levels():
    """Should split regardless of # / ## / ### prefix, keyed by 'N.' number."""
    sections = parse_knowledge_card(SAMPLE_MD)
    assert len(sections) == 3
    assert [s['num'] for s in sections] == ['1', '2', '3']
    assert sections[0]['title'] == '一句话总结'
    assert '这篇论文解决了一个问题' in sections[0]['body']
    assert '作者想解决什么问题' in sections[1]['body']


def test_does_not_split_on_non_numbered_subheadings():
    """## Design Pattern under #14 should NOT become its own top-level section."""
    md = """# 14. Reusable Knowledge

正文。

## Design Pattern

设计模式内容。

## Modeling Trick

建模技巧内容。
"""
    sections = parse_knowledge_card(md)
    assert len(sections) == 1
    assert sections[0]['num'] == '14'
    # 子标题内容保留在同一节内
    assert '## Design Pattern' in sections[0]['body']
    assert '设计模式内容' in sections[0]['body']
    assert '建模技巧内容' in sections[0]['body']


def test_unparsable_md_falls_back_to_single_section():
    parse = parse_knowledge_card
    md = "没有编号标题的纯文本。\n\n第二行。"
    sections = parse(md)
    assert len(sections) == 1
    assert sections[0] == {'num': '', 'title': '', 'body': md}


def test_real_world_h2_format():
    """id=44's card uses '## N.' headings — the format that previously failed."""
    parse = parse_knowledge_card
    md = """## 1. 一句话总结（One Sentence）

总结内容。

## 2. Problem（研究问题）

问题内容。

## 14. Reusable Knowledge（可复用知识）

可复用正文。

## Design Pattern（设计模式）

模式内容。
"""
    sections = parse(md)
    nums = [s['num'] for s in sections]
    assert nums == ['1', '2', '14'], f"expected [1,2,14], got {nums}"
    assert sections[2]['title'] == 'Reusable Knowledge（可复用知识）'
    assert '## Design Pattern' in sections[2]['body']
