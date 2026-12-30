"""
LLM-driven extraction: generate a structured knowledge card from a paper's
full text. Replaces the old three-phase (summary / experiment / citation)
pipeline with a single LLM call.
"""
import logging
from core.config import LLMClient, get_llm_config
from core.parser import extract_full_text

logger = logging.getLogger(__name__)

MAX_INPUT_CHARS = 100000


# 知识卡片输出预算（token）：读设置页配置，但保底至少 8192。
# 14 节卡片较长，防止配置值过小（默认 4096）导致输出被截断。
MIN_OUTPUT_TOKENS = 8192


def generate_knowledge_card(full_text: str) -> str:
    """Generate a 14-section Markdown knowledge card from paper full text."""
    if not full_text or not full_text.strip():
        return ""
    from core.prompts import KNOWLEDGE_CARD_PROMPT

    text = full_text.strip()
    if len(text) > MAX_INPUT_CHARS:
        text = text[:MAX_INPUT_CHARS]

    max_tokens = max(get_llm_config().get('max_tokens', 4096), MIN_OUTPUT_TOKENS)
    prompt = f"{KNOWLEDGE_CARD_PROMPT}\n\n[论文正文]\n{text}"
    try:
        client = LLMClient()
        return client.chat(
            prompt,
            system="You are a precise academic research assistant. "
                   "Output only the knowledge card in the required structure, "
                   "no preamble.",
            max_tokens=max_tokens,
        ).strip()
    except Exception as e:
        logger.error(f"Knowledge card generation failed: {e}")
        return f"*(Knowledge card generation failed: {e})*"


def _get_full_text_from_pdf(paper_id: int) -> str:
    """Helper: parse PDF and return full text for extraction use."""
    import os
    from core.db import get_paper

    paper = get_paper(paper_id)
    if not paper or not paper.pdf_path:
        return ""
    if not os.path.exists(paper.pdf_path):
        return ""
    return extract_full_text(paper.pdf_path)


def extract_all_for_browse(paper_id: int) -> None:
    """Main entry point for browse-level upgrade pipeline.
    Single phase: full text -> knowledge card.
    """
    from core.db import update_paper
    from core.tasks import set_progress

    full_text = _get_full_text_from_pdf(paper_id)
    set_progress(paper_id, 1, 2, 'Generating knowledge card...')
    card = generate_knowledge_card(full_text)
    update_paper(paper_id, knowledge_card=card)


def regenerate_knowledge_card_for_paper(paper_id: int) -> None:
    """Background task: regenerate the knowledge card from existing PDF."""
    from core.db import update_paper
    from core.tasks import set_progress

    update_paper(paper_id, status='processing', error_msg=None)
    set_progress(paper_id, 0, 1, 'Regenerating knowledge card...')
    try:
        full_text = _get_full_text_from_pdf(paper_id)
        card = generate_knowledge_card(full_text)
        update_paper(paper_id, knowledge_card=card, status='done')
        set_progress(paper_id, 1, 1, 'Knowledge card regenerated')
    except Exception as e:
        logger.error(f"Knowledge card regeneration failed: {e}")
        update_paper(paper_id, status='error', error_msg=str(e))
        set_progress(paper_id, 0, 0, f'Error: {e}')
