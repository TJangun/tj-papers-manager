"""Tests for core/title_generator.py — LLM share title generation."""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.title_generator import generate_share_titles


def _make_paper(**overrides) -> dict:
    """Build a minimal paper dict like get_paper_detail() returns."""
    base = {
        'id': 1,
        'title': 'Attention Is All You Need',
        'title_zh': '注意力就是一切',
        'authors': 'Vaswani et al.',
        'year': 2017,
        'source': 'NeurIPS',
        'arxiv_id': '1706.03762',
        'abstract': 'We propose a new simple network architecture, the Transformer,'
                     ' based solely on attention mechanisms.',
        'abstract_zh': '我们提出了一种全新的简单网络架构 Transformer，完全基于注意力机制。',
        'knowledge_card': '',
        'level': 'browse',
        'status': 'done',
        'authors_list': ['Vaswani', 'Shazeer', 'Parmar'],
        'sections': [],
    }
    base.update(overrides)
    return base


def test_empty_knowledge_card_returns_placeholder():
    paper = _make_paper(knowledge_card="")
    result = generate_share_titles(paper)
    assert isinstance(result, list)
    assert len(result) == 1
    assert '请先生成知识卡片' in result[0]

    paper2 = _make_paper(knowledge_card=None)
    result2 = generate_share_titles(paper2)
    assert '请先生成知识卡片' in result2[0]


def test_no_llm_config_returns_placeholder(monkeypatch):
    """When LLM config has no api_key, should return a friendly message."""
    monkeypatch.setattr('core.config.load_config', lambda: {
        'llm': {'provider': 'anthropic', 'api_key': '', 'model': 'claude-sonnet-4-6'}
    })
    card = "# 1. 一句话总结\n\n内容\n\n# 2. Problem\n\n问题\n\n# 3. Core Idea\n\n思想\n\n# 4. Key Innovations\n\n创新\n\n# 11. Transferable Ideas\n\n迁移"
    paper = _make_paper(knowledge_card=card)
    result = generate_share_titles(paper)
    assert isinstance(result, list)
    assert '请先在设置页配置' in result[0]
