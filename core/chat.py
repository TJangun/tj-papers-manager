"""
论文多轮对话：拼装消息、窗口裁剪历史、流式生成并落库。

设计要点（见 spec）：
- system 承载「角色规则 + 论文内容」，messages 只放历史 + 本次提问
- fitz 只在 _read_full_text() 里 import，保证本模块可被 app boot 安全导入
- 单次回复有硬上限 CHAT_MAX_TOKENS，避免继承全局 max_tokens
"""
import logging
from typing import List, Optional, Tuple

from core.config import LLMClient
from core.prompts import PAPER_CHAT_PROMPT

logger = logging.getLogger(__name__)

# 上下文截断上限（**字符数**，不是 token）。320000 的依据是实测而非估计：本 provider
# 单次接受过 222,253 token 的输入，而英文全文约 0.22 token/字符 —— 320k 字符 ≈ 71k
# token；中文最坏情况约 0.6 token/字符 ≈ 192k token，仍在实测窗口内。真正硬限制在
# provider 的 context window，字符数只是代理；万一超了会走 error 分支回落，不会崩。
MAX_INPUT_CHARS   = 320000
# 回放历史的滑动窗口预算。**它同时是缓存开关**：provider 的前缀缓存按「从第 0 个
# token 起的最长公共前缀」命中，而本函数丢的是**最旧**的消息 —— 一旦真的丢，system
# 之后的前缀立刻分叉。实测（system 约 2.8k token + 6 段历史）：
#   末尾追加新提问  -> cache_hit 6912
#   丢掉最旧一段    -> cache_hit 2048（只有 system 那一段还命中，其余全价重算）
# 所以放宽到 320000：正常长度的对话永不触发裁剪，前缀保持完整，缓存才持续有效。
MAX_HISTORY_CHARS = 320000
# 单次回复的硬上限。**注意这个预算同时限制推理与回答**：deepseek-v4-flash 这类推理
# 模型先流式输出 reasoning_content，再输出 content。设成 2000 时实测推理本身就能把
# 预算吃光（finish_reason=length），最坏情况一个 content delta 都不产出、整段回复为空。
# 实测 provider 接受 320000，且**不**校验 prompt+max_tokens 之和是否超窗口（用 222k
# token 的 prompt 试过，仍 200），模型也确实产出过 32000 个输出 token。放宽到 320k
# 等于去掉这道成本闸门：正常情况下模型答完即停，极端情况下单次回复可能很长。
CHAT_MAX_TOKENS   = 320000


def _read_full_text(pdf_path: str) -> str:
    """解析 PDF 全文。薄缝，便于测试且避免 boot 期引入 PyMuPDF。"""
    from core.parser import extract_full_text

    return extract_full_text(pdf_path)


def build_paper_context(paper: dict, context_mode: str = 'card') -> str:
    """标题 + 摘要 + 知识卡片（full_text 模式再加解析出的全文）。"""
    parts = []
    if paper.get('title'):
        parts.append(f"论文标题：{paper['title']}")
    if paper.get('abstract'):
        parts.append(f"论文摘要：{paper['abstract']}")
    if paper.get('knowledge_card'):
        parts.append(f"知识卡片：\n{paper['knowledge_card']}")

    if context_mode == 'full_text' and paper.get('pdf_path'):
        full_text = _read_full_text(paper['pdf_path'])
        if full_text and full_text.strip():
            parts.append(f"论文全文：\n{full_text.strip()}")

    joined = '\n\n'.join(parts)
    if len(joined) > MAX_INPUT_CHARS:
        # 截断必须留痕：否则模型看不到论文尾部，而用户和日志都毫不知情。
        logger.warning('Paper %s: context truncated %s -> %s chars (%s dropped)',
                       paper.get('id'), len(joined), MAX_INPUT_CHARS,
                       len(joined) - MAX_INPUT_CHARS)
        joined = joined[:MAX_INPUT_CHARS]
    return joined


def build_system_prompt(paper: dict, context_mode: str = 'card') -> str:
    """角色规则 + 论文内容。

    刻意放在 system 且保持前缀稳定（历史只在 messages 末尾追加，见
    build_messages）：这样供应商的自动前缀缓存能命中。实测 DeepSeek 命中
    14,720 / 14,920 prompt token（`prompt_cache_hit_tokens`），命中部分按
    缓存价计费 —— 改这里的拼接顺序会直接让缓存失效，从而显著推高成本。
    """
    return f"{PAPER_CHAT_PROMPT}\n\n[论文内容]\n{build_paper_context(paper, context_mode)}"


def window_history(messages: List[dict],
                   budget: int = MAX_HISTORY_CHARS) -> Tuple[List[dict], int]:
    """从最新往回填，超预算就丢最早的。返回 (保留的消息, 丢弃条数)。"""
    kept: List[dict] = []
    used = 0
    for message in reversed(messages):
        text = message.get('content') or ''
        if kept and used + len(text) > budget:
            break
        kept.append(message)
        used += len(text)
    kept.reverse()
    # 裁剪边界可能正好切在 assistant 与其提问之间，留下「没人问的回答」。以
    # assistant 开头的历史在所有 provider 上都是错的上下文（Anthropic 更要求
    # 首条必须是 user），所以把这条孤儿回答一并丢掉。
    if kept and kept[0]['role'] == 'assistant':
        kept.pop(0)
    return kept, len(messages) - len(kept)


def drop_failed_exchanges(messages: List[dict]) -> List[dict]:
    """丢掉「没有产出回复」的那一轮，连同触发它的提问。

    失败的回复落库时 content 为空；被启动自愈标成 interrupted 的也一样。这种
    assistant 行会被 build_messages 的空内容过滤掉，只剩下两条连续的 user ——
    上一次失败的提问就会并进这一次提问里。整轮丢掉才能让角色保持交替。
    """
    kept: List[dict] = []
    for message in messages:
        empty_reply = (message.get('role') == 'assistant'
                       and not (message.get('content') or '').strip())
        if empty_reply:
            while kept and kept[-1].get('role') == 'user':
                kept.pop()
            continue
        kept.append(message)
    return kept


def build_messages(history: List[dict], question: str) -> List[dict]:
    """history（已裁剪，oldest-first）+ 本次提问。"""
    messages = [{'role': m['role'], 'content': m['content']}
                for m in history if m.get('content')]
    messages.append({'role': 'user', 'content': question})
    return messages


def send_message(session_id: int, question: str) -> Optional[int]:
    """落库提问 + 占位，然后后台开始生成。返回 assistant 消息 id。

    返回 None 表示：问题为空、会话不存在，或该会话正在生成中。
    """
    from core import chat_runtime
    from core.db import (add_chat_message, get_chat_session,
                         list_chat_messages, rename_chat_session,
                         update_chat_message)

    question = (question or '').strip()
    if not question or not get_chat_session(session_id):
        return None
    if chat_runtime.is_generating(session_id):
        return None

    if not list_chat_messages(session_id):
        rename_chat_session(session_id, question[:30])

    add_chat_message(session_id, 'user', question, status='done')
    assistant_id = add_chat_message(session_id, 'assistant', '',
                                    status='streaming')

    if not chat_runtime.submit(
            session_id, lambda: generate_reply(session_id, assistant_id)):
        update_chat_message(assistant_id, status='error',
                            error_msg='Reply already streaming for this session')
        return None
    return assistant_id


def generate_reply(session_id: int, assistant_message_id: int) -> None:
    """后台线程：流式生成 → 写入内存缓冲 → 结束后整段落库。"""
    from core import chat_runtime
    from core.db import (get_chat_session, get_paper_detail, list_chat_messages,
                         update_chat_message)

    chunks: List[str] = []
    try:
        session = get_chat_session(session_id)
        if not session:
            return
        paper = get_paper_detail(session['paper_id'])
        if not paper:
            update_chat_message(assistant_message_id, status='error',
                                error_msg='Paper not found')
            return

        history = [m for m in list_chat_messages(session_id)
                   if m['id'] != assistant_message_id]
        if not history:
            update_chat_message(assistant_message_id, status='error',
                                error_msg='No question to answer')
            return

        question = history[-1]['content']
        kept, dropped = window_history(drop_failed_exchanges(history[:-1]))
        if dropped:
            logger.info('Session %s: dropped %s old messages from context',
                        session_id, dropped)

        messages = build_messages(kept, question)
        system = build_system_prompt(paper, session.get('context_mode') or 'card')

        for delta in LLMClient().chat_messages_stream(
                messages, system=system, max_tokens=CHAT_MAX_TOKENS):
            chunks.append(delta)
            chat_runtime.append_partial(assistant_message_id, delta)

        answer = ''.join(chunks)
        if not answer.strip():
            # 流走完了却一个正文字符都没有：要么推理把 max_tokens 耗尽（推理模型先输出
            # reasoning_content），要么供应商返回了非 SSE 的响应体（解析器一行都认不出来）。
            # 这都不是成功，绝不能记成 done —— 否则界面只剩一个「…」。
            logger.warning('Session %s: provider stream produced no content',
                           session_id)
            update_chat_message(
                assistant_message_id, content=answer, status='error',
                error_msg='模型没有返回内容（推理可能耗尽了 max_tokens，'
                          '或供应商未返回可解析的流式响应）')
            return

        update_chat_message(assistant_message_id, content=answer, status='done')
    except Exception as exc:
        logger.error('Chat reply failed for session %s: %s', session_id, exc)
        update_chat_message(assistant_message_id, content=''.join(chunks),
                            status='error', error_msg=str(exc))
    finally:
        chat_runtime.clear_partial(assistant_message_id)
