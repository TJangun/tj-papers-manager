"""
LLM-driven share title generation for WeChat public account articles.
"""
import logging
from typing import List

from core.share_generator import parse_knowledge_card
from core.config import LLMClient, get_llm_config
from core.prompts import SHARE_TITLE_PROMPT

logger = logging.getLogger(__name__)

# Sections to include in the prompt for title generation
TITLE_INPUT_SECTIONS = {'1', '2', '3', '4', '11'}


def _build_title_prompt(paper: dict) -> str:
    """Build the LLM prompt from paper metadata and knowledge card sections."""
    parts = []

    # Title
    parts.append(f"论文标题：{paper.get('title', '')}")
    if paper.get('title_zh'):
        parts.append(f"中文标题：{paper['title_zh']}")
    parts.append(f"作者：{paper.get('authors', '')}")
    parts.append('')

    # Knowledge card sections
    card = paper.get('knowledge_card', '')
    sections = parse_knowledge_card(card) if card else []
    for sec in sections:
        if sec['num'] in TITLE_INPUT_SECTIONS:
            parts.append(f"【{sec['title']}】")
            parts.append(sec['body'])
            parts.append('')

    return '\n'.join(parts).strip()


def generate_share_titles(paper: dict) -> List[str]:
    """Generate 5 share titles using LLM.

    Returns:
        List of 5 title strings. On failure, returns a single-element list
        with an error message.
    """
    card = paper.get('knowledge_card')
    if not card:
        return ['*请先生成知识卡片*']

    prompt_body = _build_title_prompt(paper)
    if not prompt_body:
        return ['*请先生成知识卡片*']

    # Check LLM config
    cfg = get_llm_config()
    if not cfg.get('api_key'):
        return ['*请先在设置页配置 LLM*']

    full_prompt = f"{SHARE_TITLE_PROMPT}\n\n{prompt_body}"
    try:
        client = LLMClient()
        result = client.chat(
            full_prompt,
            system="你是一个学术公众号编辑，输出简洁的标题列表。",
            max_tokens=500,
        ).strip()
        titles = [t.strip().lstrip('0123456789.、) ') for t in result.split('\n') if t.strip()]
        # Filter out empty and non-title lines
        titles = [t for t in titles if t and not t.startswith('*') and not t.startswith('「')]
        if not titles:
            return ['*生成失败，请重试*']
        return titles[:5]
    except Exception as e:
        logger.error(f"Share title generation failed: {e}")
        return ['*生成失败，请重试*']
