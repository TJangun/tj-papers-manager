"""
WeChat public account article generation from knowledge card + paper metadata.
No LLM calls — pure template orchestration.
"""
import re
from typing import List

# Chinese numbering for 14 sections
SECTION_NUMBERS = [
    '一', '二', '三', '四', '五', '六', '七',
    '八', '九', '十', '十一', '十二', '十三', '十四',
]


def parse_knowledge_card(md: str) -> List[dict]:
    """Split knowledge-card Markdown into {num, title, body} sections.

    Compatible with LLM output at any heading level (# / ## / ###),
    matching numbered headings like 'N. title'.
    """
    if not md:
        return []
    pattern = re.compile(r'^#{1,3}\s*(\d+)\.\s*(.*)$', re.MULTILINE)
    matches = list(pattern.finditer(md))
    if not matches:
        return [{'num': '', 'title': '', 'body': md}]
    sections = []
    for i, m in enumerate(matches):
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(md)
        sections.append({
            'num': m.group(1),
            'title': m.group(2).strip(),
            'body': md[body_start:body_end].strip(),
        })
    return sections


def _estimate_read_time(text: str) -> str:
    """Estimate reading time (Chinese 300 chars/min, English 400 words/min)."""
    zh_chars = len(re.findall(r'[一-鿿]', text))
    en_words = len(re.findall(r'[a-zA-Z]+', text))
    total_minutes = max(1, round(zh_chars / 300 + en_words / 400))
    return f"约 {total_minutes} 分钟"


def _demote_headings(body: str, levels: int = 2) -> str:
    """Demote internal headings by N levels so they stay below the outer ###.

    E.g. ## Design Pattern -> #### Design Pattern (for levels=2).
    """
    return re.sub(r'^(#+)', lambda m: m.group(1) + '#' * levels, body, flags=re.MULTILINE)


def generate_wechat_article(paper: dict) -> str:
    """Generate a WeChat public account article from paper dict.

    Args:
        paper: Dict from get_paper_detail() -- must contain 'knowledge_card',
               'title', 'authors', 'year', 'source', 'abstract', 'keywords'.

    Returns:
        Complete Markdown article string ready to publish.
    """
    card = paper.get('knowledge_card')
    if not card:
        return "*尚未生成知识卡片，请先在知识卡片 tab 中生成。*"

    sections = parse_knowledge_card(card)
    if not sections:
        return "*尚未生成知识卡片，请先在知识卡片 tab 中生成。*"

    lines = []

    # ── Title ──────────────────────────────────────────────────
    lines.append(f"# {paper['title']}")
    if paper.get('title_zh'):
        lines.append(f"## {paper['title_zh']}")
    lines.append('')

    # ── Meta row ───────────────────────────────────────────────
    meta_parts = []
    meta_parts.append(paper.get('authors') or '—')
    meta_parts.append(str(paper.get('year') or '—'))
    meta_parts.append(paper.get('source') or '—')
    lines.append(f"**{' | '.join(meta_parts)}**")
    lines.append('')

    # ── Paper link ─────────────────────────────────────────────
    arxiv_id = paper.get('arxiv_id')
    if arxiv_id:
        lines.append(f"📄 https://arxiv.org/abs/{arxiv_id}")
        lines.append('')

    # ── Read time ──────────────────────────────────────────────
    full_text = card + paper.get('title', '') + (paper.get('abstract') or '')
    read_time = _estimate_read_time(full_text)
    lines.append(f"**阅读时长**: {read_time}")
    lines.append('')

    # ── Divider ────────────────────────────────────────────────
    lines.append('---')
    lines.append('')

    # ── 14 sections (skip section 14 — internal sub-headings not suitable for WeChat) ──
    for i, sec in enumerate(sections):
        if sec['num'] == '14':
            continue
        num = int(sec['num']) if sec['num'].isdigit() else 0
        cn = SECTION_NUMBERS[num - 1] if 1 <= num <= 14 else sec['num']
        lines.append(f"### {cn}、{sec['title']}")
        lines.append('')
        # Demote internal headings (e.g. ## -> ####) so they stay below ###
        body = _demote_headings(sec['body'])
        lines.append(body)
        lines.append('')

    return '\n'.join(lines) + '\n'
