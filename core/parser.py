"""
PDF 解析：用 PyMuPDF 提取结构化章节 + 参考文献列表

标题识别策略（多信号融合）：
  1. 内容模式（最可靠）：
     - 全大写短行：INTRODUCTION / III. METHOD / RELATED WORK
     - 罗马数字前缀：I. / II. / III.
     - 阿拉伯数字一级标题：1. / 2. （后接大写）
     - 关键词匹配：abstract / introduction / conclusion …
  2. 字号辅助（可选，比正文大 ≥ 20%）
  3. 加粗辅助（可选，配合短行判断）

后处理：
  - 过短的节（< MIN_SECTION_CHARS）并入前一节
  - 节数超过 MAX_SECTIONS 时合并相邻最短节对
"""
import re
import logging
from typing import List, Dict, Tuple

import fitz

logger = logging.getLogger(__name__)

MIN_SECTION_CHARS = 300
MAX_SECTIONS      = 12
FONT_SIZE_RATIO   = 1.20   # 辅助信号阈值（较宽松）

# ── 内容模式 ──────────────────────────────────────────────────

# 全大写短行（含可选罗马数字或数字前缀）
# 要求：至少含一个空格（多词）或带编号前缀，且不以句末标点结尾
ALL_CAPS_HEADING = re.compile(
    r'^(([IVXLC]+|[0-9]+)[\.\s]+[A-Z][A-Z\s\-:/]{2,59}'  # 带编号的全大写
    r'|[A-Z][A-Z\-:]{1,20}\s[A-Z\s\-:/]{2,40}'            # 纯全大写多词
    r')$'
)

# 强关键词：必须带编号前缀 或 全大写
KEYWORD_STRONG = re.compile(
    r'^(([IVXLC]+|\d+)[\.\s]+)'          # 必须有编号前缀
    r'(abstract|introduction|related\s+work|background|preliminar|'
    r'method(?:ology|s)?|approach|model|framework|architecture|'
    r'experiment[s]?|evaluation|result[s]?|analysis|ablation|discussion|'
    r'limitation[s]?|future\s+work|conclusion[s]?|summary|'
    r'acknowledge?ment[s]?|reference[s]?|bibliography|appendix\b)'
    r'[\s\.:]*$',
    re.IGNORECASE,
)

# 弱关键词：无前缀，仅全大写时才单独触发（非全大写需配合字体）
KEYWORD_WEAK = re.compile(
    r'^(abstract|introduction|related\s+work|background|'
    r'method(?:ology|s)?|experiment[s]?|evaluation|result[s]?|'
    r'discussion|conclusion[s]?|summary|'
    r'acknowledge?ment[s]?|reference[s]?|bibliography|appendix\b)'
    r'[\s\.:]*$',
    re.IGNORECASE,
)

# 一级数字编号标题（1. Introduction / 2 Related Work），不匹配子节(1.1)
NUMBERED_L1 = re.compile(
    r'^\d+[\.\s]+[A-Z][^\n]{0,59}$'
)

# 字母子节标题（A. xxx / B. xxx），通常出现在 IEEE 格式
LETTER_SUBSEC = re.compile(
    r'^[A-Z]\.\s+[A-Z][^\n]{0,60}$'
)

# 噪声过滤（图注/表注/算法/公式）
NOISE = re.compile(
    r'^(fig(ure)?[\s\.\d]|table[\s\.\d]|algorithm[\s\.\d]|'
    r'listing[\s\.\d]|eq\.?\s*\d)',
    re.IGNORECASE,
)

REF_START = re.compile(
    r'^(references?|bibliography)\s*$', re.IGNORECASE
)


# ──────────────────────────── 公共接口 ──────────────────────────

def parse_pdf(pdf_path: str) -> Dict:
    doc    = fitz.open(pdf_path)
    blocks = _extract_blocks(doc)
    sections, references = _split_sections(blocks)
    full_text = '\n\n'.join(b['text'] for b in blocks)
    logger.info(
        f'解析完成：{len(sections)} 个章节，{len(references)} 条参考文献'
    )
    return {'sections': sections, 'references': references, 'full_text': full_text}


def extract_full_text(pdf_path: str) -> str:
    """只提取全文纯文本，不做标题识别或章节分割。"""
    doc = fitz.open(pdf_path)
    blocks = _extract_blocks(doc)
    return '\n\n'.join(block['text'] for block in blocks)


# ──────────────────────────── 提取 ──────────────────────────────

def _extract_blocks(doc: fitz.Document) -> List[Dict]:
    """逐页提取文字段落，记录每段的字号和加粗信息。"""
    all_blocks = []
    for page_num, page in enumerate(doc):
        page_height = page.rect.height
        raw_blocks  = page.get_text('dict').get('blocks', [])

        # 收集行（含字体属性）
        lines: List[Dict] = []
        for block in raw_blocks:
            if block.get('type') != 0:
                continue
            y0, y1 = block['bbox'][1], block['bbox'][3]
            if y0 < page_height * 0.06 or y1 > page_height * 0.94:
                continue
            for line in block.get('lines', []):
                spans  = line.get('spans', [])
                text   = ''.join(s['text'] for s in spans).strip()
                if not text:
                    continue
                sizes  = [s['size']  for s in spans if s.get('size')]
                flags  = [s.get('flags', 0) for s in spans if s.get('size')]
                avg_sz = sum(sizes) / len(sizes) if sizes else 10
                bold   = any(f & 16 for f in flags)   # bit 4 = bold
                lines.append({'text': text, 'size': avg_sz, 'bold': bold})

        all_blocks.extend(_lines_to_paras(lines, page_num))

    return all_blocks


def _lines_to_paras(lines: List[Dict], page_num: int) -> List[Dict]:
    """将行合并为段落，同时标记标题候选。"""
    if not lines:
        return []

    sizes      = sorted(l['size'] for l in lines)
    body_size  = sizes[len(sizes) // 2]

    result: List[Dict] = []
    cur: List[str]     = []

    def flush(is_title=False):
        if cur:
            result.append({
                'text':     _clean(' '.join(cur)),
                'is_title': is_title,
                'page':     page_num,
            })
            cur.clear()

    for line in lines:
        text      = line['text']
        is_large  = line['size'] >= body_size * FONT_SIZE_RATIO
        is_bold   = line['bold']
        candidate = _is_heading_candidate(text, is_large, is_bold)

        if candidate:
            flush()
            result.append({'text': text, 'is_title': True, 'page': page_num})
        else:
            # 连字符断行
            if cur and cur[-1].endswith('-'):
                cur[-1] = cur[-1][:-1] + text
            else:
                cur.append(text)

    flush()
    return result


def _is_heading_candidate(text: str, is_large: bool, is_bold: bool) -> bool:
    stripped = text.strip()
    if not stripped or len(stripped) > 80:
        return False
    if NOISE.match(stripped):
        return False

    # 强关键词：有编号前缀，不依赖字体
    if KEYWORD_STRONG.match(stripped):
        return True

    # 弱关键词：无前缀，要求全大写 或 (bold+large)
    if KEYWORD_WEAK.match(stripped):
        if stripped == stripped.upper() and not stripped[-1] in '.!?,;':
            return True           # 全大写版本：INTRODUCTION / REFERENCES
        if is_bold and is_large:
            return True           # 混合大小写但字体突出

    # 全大写多词，且不以句末标点结尾（避免误判正文片段）
    if ALL_CAPS_HEADING.match(stripped) and not stripped[-1] in '.!?,;:':
        return True

    # 一级数字编号（1. Introduction）
    if NUMBERED_L1.match(stripped):
        return True

    # 字母子节（A. Problem Formulation），需配合 bold 或 large
    if LETTER_SUBSEC.match(stripped) and (is_bold or is_large):
        return True

    # 加粗 + 短行 + 首字母大写（兜底）
    if is_bold and is_large and len(stripped) < 50 and stripped[0].isupper():
        return True

    return False


# ──────────────────────────── 分割 ──────────────────────────────

def _split_sections(blocks: List[Dict]) -> Tuple[List[Dict], List[str]]:
    raw:        List[Dict] = []
    references: List[str]  = []
    in_refs    = False
    cur_title  = 'Preamble'
    cur_paras: List[str]   = []

    for block in blocks:
        text     = block['text']
        is_title = block.get('is_title', False)

        if is_title:
            _flush(raw, cur_title, cur_paras, in_refs)
            cur_title = text
            cur_paras = []
            in_refs   = bool(REF_START.match(text.strip()))
        else:
            if in_refs:
                if text.strip():
                    references.append(text.strip())
            else:
                cur_paras.append(text)

    _flush(raw, cur_title, cur_paras, in_refs)

    sections = _merge_short(raw)
    return sections, references


def _flush(out, title, paras, in_refs):
    if in_refs or not paras:
        return
    body = '\n\n'.join(paras).strip()
    if len(body) >= 50:
        out.append({'title': title, 'text': body})


def _merge_short(sections: List[Dict]) -> List[Dict]:
    if not sections:
        return sections

    merged = [sections[0]]
    for sec in sections[1:]:
        if len(sec['text']) < MIN_SECTION_CHARS and merged:
            prev = merged[-1]
            prev['text']  += '\n\n' + sec['text']
            prev['title'] += ' / ' + sec['title']
        else:
            merged.append(sec)

    # 节数过多时合并最短相邻对
    while len(merged) > MAX_SECTIONS:
        idx = min(
            range(len(merged) - 1),
            key=lambda i: len(merged[i]['text']) + len(merged[i + 1]['text']),
        )
        a, b = merged[idx], merged[idx + 1]
        merged[idx] = {
            'title': a['title'] + ' / ' + b['title'],
            'text':  a['text'] + '\n\n' + b['text'],
        }
        merged.pop(idx + 1)

    return merged


def _clean(text: str) -> str:
    text = text.replace('\xad', '')
    text = re.sub(r'  +', ' ', text)
    return text.strip()
