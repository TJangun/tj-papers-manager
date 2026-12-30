"""多轮对话：上下文拼装、历史窗口、流式落库。"""
import logging
import threading
import time
from unittest.mock import patch

from core import chat_runtime
from core.chat import (
    CHAT_MAX_TOKENS, MAX_HISTORY_CHARS, MAX_INPUT_CHARS, build_messages,
    build_paper_context, build_system_prompt, drop_failed_exchanges,
    generate_reply, send_message, window_history,
)
from core.chat_runtime import get_partial
from core.db import (
    add_chat_message, add_paper, create_chat_session, get_chat_session,
    list_chat_messages,
)
from core.prompts import PAPER_CHAT_PROMPT

CARD = '知识卡片正文：用自注意力替代循环结构。'


def _paper(**overrides):
    fields = dict(title='Attention Is All You Need',
                  abstract='We propose the Transformer.',
                  knowledge_card=CARD, level='browse', status='done')
    fields.update(overrides)
    return add_paper(**fields)


class TestBuildPaperContext:
    def test_card_mode_includes_title_abstract_and_card(self):
        context = build_paper_context(
            {'title': 'T', 'abstract': 'A', 'knowledge_card': CARD})

        assert 'T' in context and 'A' in context and CARD in context

    def test_full_text_mode_appends_the_parsed_pdf(self):
        paper = {'knowledge_card': CARD, 'pdf_path': '/tmp/x.pdf'}
        with patch('core.chat._read_full_text', return_value='FULLTEXT') as read:
            context = build_paper_context(paper, 'full_text')

        read.assert_called_once_with('/tmp/x.pdf')
        assert 'FULLTEXT' in context

    def test_card_mode_never_parses_the_pdf(self):
        with patch('core.chat._read_full_text') as read:
            build_paper_context({'knowledge_card': CARD,
                                 'pdf_path': '/tmp/x.pdf'}, 'card')

        read.assert_not_called()

    def test_keeps_the_context_within_the_input_budget(self):
        """超出 MAX_INPUT_CHARS 时必须截断，否则超长论文会撑爆请求。"""
        context = build_paper_context(
            {'title': 'T', 'abstract': 'A' * (MAX_INPUT_CHARS + 5000)})

        assert len(context) == MAX_INPUT_CHARS

    def test_truncation_is_logged_so_the_cut_is_never_silent(self, caplog):
        """截断必须留痕：否则模型看不到论文尾部，而用户和日志都毫不知情。"""
        paper = {'title': 'T', 'abstract': 'A' * (MAX_INPUT_CHARS + 5000)}

        with caplog.at_level(logging.WARNING, logger='core.chat'):
            build_paper_context(paper, 'card')

        assert any('truncated' in r.getMessage() for r in caplog.records)

    def test_no_truncation_warning_when_the_context_fits(self, caplog):
        """留痕不能误报：装得下就必须一声不响。"""
        with caplog.at_level(logging.WARNING, logger='core.chat'):
            build_paper_context({'title': 'T', 'abstract': 'A' * 100}, 'card')

        assert not [r for r in caplog.records if 'truncated' in r.getMessage()]


class TestWindowHistory:
    def test_keeps_everything_within_budget(self):
        messages = [{'role': 'user', 'content': 'a'},
                    {'role': 'assistant', 'content': 'b'}]

        kept, dropped = window_history(messages, budget=100)

        assert kept == messages
        assert dropped == 0

    def test_drops_the_oldest_when_over_budget(self):
        messages = [{'role': 'user', 'content': 'old' * 10},
                    {'role': 'assistant', 'content': 'mid' * 10},
                    {'role': 'user', 'content': 'new' * 10}]

        kept, dropped = window_history(messages, budget=40)

        assert dropped == 2
        assert [m['content'] for m in kept] == ['new' * 10]

    def test_always_keeps_the_newest_message(self):
        messages = [{'role': 'user', 'content': 'x' * (MAX_HISTORY_CHARS + 100)}]

        kept, dropped = window_history(messages)

        assert dropped == 0
        assert len(kept) == 1

    def test_trimming_never_leaves_a_leading_assistant(self):
        """裁剪边界不能留下「没有提问的回答」。

        否则发出的 messages 会以 assistant 开头——所有 provider 上都是错上下文，
        Anthropic 还要求首条必须是 user。短历史不触发裁剪，所以这条必须自己造长历史，
        并且**显式给一个能触发裁剪的小预算**：预算一旦大于历史总量，裁剪根本不发生，
        测试就会变成空转（默认值从 16000 放宽到 320000 时正是如此）。
        """
        messages = []
        for _ in range(6):
            messages += [{'role': 'user', 'content': 'u' * 5000},
                         {'role': 'assistant', 'content': 'a' * 5000}]

        # 15000 的预算只装得下最新 3 条 —— [assistant, user, assistant]，首条是孤儿回答。
        kept, dropped = window_history(messages, budget=15000)
        roles = [m['role'] for m in build_messages(kept, 'NEW')]

        assert dropped > 0, '预算必须真的触发裁剪，否则这条测试是空转'
        assert roles[0] == 'user'
        assert all(a != b for a, b in zip(roles, roles[1:]))


class TestDropFailedExchanges:
    def test_removes_an_empty_reply_and_the_question_that_produced_it(self):
        messages = [{'role': 'user', 'content': 'Q1'},
                    {'role': 'assistant', 'content': ''},
                    {'role': 'user', 'content': 'Q2'},
                    {'role': 'assistant', 'content': 'A2'}]

        assert drop_failed_exchanges(messages) == [
            {'role': 'user', 'content': 'Q2'},
            {'role': 'assistant', 'content': 'A2'},
        ]

    def test_keeps_a_partial_reply_from_a_failed_turn(self):
        messages = [{'role': 'user', 'content': 'Q1'},
                    {'role': 'assistant', 'content': '半截'}]

        assert drop_failed_exchanges(messages) == messages

    def test_keeps_complete_exchanges_untouched(self):
        messages = [{'role': 'user', 'content': 'Q1'},
                    {'role': 'assistant', 'content': 'A1'}]

        assert drop_failed_exchanges(messages) == messages


class TestFailedTurnDoesNotPoisonTheNextTurn:
    """R12 的接线测试：helper 单测只证明它自己正确，这里证明它真的被用上了。

    没有这条，日后把 generate_reply 里的 drop_failed_exchanges 去掉，三个 helper
    测试仍会全绿，而后发出的请求又变回「连续两条 user」。
    """

    def test_a_failed_turn_is_absent_from_the_next_request(self):
        paper = add_paper(title='P', level='browse', status='done',
                          knowledge_card=CARD)
        session_id = create_chat_session(paper.id)
        # 一轮成功的历史
        add_chat_message(session_id, 'user', '第一个提问')
        add_chat_message(session_id, 'assistant', '第一个回答')
        # 一轮失败的历史：回复在首个 token 之前就失败 → content 落成空字符串
        add_chat_message(session_id, 'user', '失败的提问')
        add_chat_message(session_id, 'assistant', '', status='error',
                         error_msg='boom')
        # 本次提问
        add_chat_message(session_id, 'user', '新的提问')
        assistant_id = add_chat_message(session_id, 'assistant', '',
                                        status='streaming')

        with patch('core.chat.LLMClient') as llm:
            llm.return_value.chat_messages_stream.return_value = iter(['A'])
            generate_reply(session_id, assistant_id)

        sent = llm.return_value.chat_messages_stream.call_args.args[0]
        assert sent == [
            {'role': 'user', 'content': '第一个提问'},
            {'role': 'assistant', 'content': '第一个回答'},
            {'role': 'user', 'content': '新的提问'},
        ]
        roles = [m['role'] for m in sent]
        assert all(a != b for a, b in zip(roles, roles[1:]))


class TestChatRuntimeConcurrency:
    """真跑 chat_runtime 的线程与锁：同会话不并发，且状态一定会被清掉。"""

    def test_a_second_run_for_the_same_session_is_rejected(self):
        started = threading.Event()
        release = threading.Event()

        def slow():
            started.set()
            release.wait(timeout=5)

        assert chat_runtime.submit(4242, slow) is True
        assert started.wait(timeout=5) is True
        try:
            assert chat_runtime.is_generating(4242) is True
            assert chat_runtime.submit(4242, lambda: None) is False
        finally:
            release.set()

        deadline = time.time() + 5
        while chat_runtime.is_generating(4242) and time.time() < deadline:
            time.sleep(0.01)
        assert chat_runtime.is_generating(4242) is False

    def test_the_flag_clears_even_when_the_worker_raises(self):
        def boom():
            raise RuntimeError('worker exploded')

        assert chat_runtime.submit(4243, boom) is True

        deadline = time.time() + 5
        while chat_runtime.is_generating(4243) and time.time() < deadline:
            time.sleep(0.01)
        assert chat_runtime.is_generating(4243) is False


class TestBuildMessages:
    def test_history_then_the_new_question(self):
        history = [{'role': 'user', 'content': 'Q1'},
                   {'role': 'assistant', 'content': 'A1'}]

        messages = build_messages(history, 'Q2')

        assert messages == [{'role': 'user', 'content': 'Q1'},
                            {'role': 'assistant', 'content': 'A1'},
                            {'role': 'user', 'content': 'Q2'}]

    def test_the_new_question_is_only_ever_appended(self):
        """前缀缓存靠的正是这个不变量：历史原样在前，新提问只追加在末尾。

        实测：末尾追加时 cache_hit 6912/7089；一旦从最旧处裁剪（前缀分叉）就掉到
        2048/6273。所以这里钉住「不插入、不重排、不就地改写历史」。
        """
        history = [{'role': 'user', 'content': 'Q1'},
                   {'role': 'assistant', 'content': 'A1'},
                   {'role': 'user', 'content': 'Q2'},
                   {'role': 'assistant', 'content': 'A2'}]

        messages = build_messages(history, 'Q3')

        assert messages[:-1] == [{'role': m['role'], 'content': m['content']}
                                 for m in history]
        assert messages[-1] == {'role': 'user', 'content': 'Q3'}

    def test_system_prompt_carries_instructions_and_paper(self):
        system = build_system_prompt({'title': 'T', 'knowledge_card': CARD}, 'card')

        assert system.startswith(PAPER_CHAT_PROMPT)
        assert CARD in system


class TestSendMessage:
    def test_persists_question_and_opens_a_streaming_placeholder(self):
        paper = _paper()
        session_id = create_chat_session(paper.id)

        with patch('core.chat_runtime.submit', return_value=True) as submit:
            assistant_id = send_message(session_id, '核心思想？')

        assert assistant_id is not None
        messages = list_chat_messages(session_id)
        assert [m['role'] for m in messages] == ['user', 'assistant']
        assert messages[0]['content'] == '核心思想？'
        assert messages[1]['status'] == 'streaming'
        submit.assert_called_once()

    def test_first_question_becomes_the_session_title(self):
        paper = _paper()
        session_id = create_chat_session(paper.id)
        # 必须长于 30 字：否则 startswith + len<=30 连 question[:5] 都能通过。
        question = ('这个方法为什么有效？请从注意力机制的复杂度与归纳偏置'
                    '两个方面详细解释一下，并给出一个反例')

        with patch('core.chat_runtime.submit', return_value=True):
            send_message(session_id, question)

        title = get_chat_session(session_id)['title']
        assert title == question[:30]

    def test_blank_question_is_ignored(self):
        paper = _paper()
        session_id = create_chat_session(paper.id)

        assert send_message(session_id, '   ') is None
        assert list_chat_messages(session_id) == []

    def test_unknown_session_is_ignored(self):
        assert send_message(999999, 'Q') is None

    def test_returns_none_while_a_reply_is_streaming(self):
        paper = _paper()
        session_id = create_chat_session(paper.id)

        with patch('core.chat_runtime.is_generating', return_value=True):
            assert send_message(session_id, 'Q') is None


class TestGenerateReply:
    def _streaming_turn(self, question='核心思想？'):
        paper = add_paper(title='P', level='browse', status='done',
                          knowledge_card=CARD)
        session_id = create_chat_session(paper.id)
        add_chat_message(session_id, 'user', question)
        assistant_id = add_chat_message(session_id, 'assistant', '',
                                        status='streaming')
        return session_id, assistant_id

    def test_streams_to_buffer_then_persists_the_answer(self):
        session_id, assistant_id = self._streaming_turn()

        with patch('core.chat.LLMClient') as llm:
            llm.return_value.chat_messages_stream.return_value = iter(['自', '注意力'])
            generate_reply(session_id, assistant_id)

        message = next(m for m in list_chat_messages(session_id)
                       if m['id'] == assistant_id)
        assert message['content'] == '自注意力'
        assert message['status'] == 'done'

        kwargs = llm.return_value.chat_messages_stream.call_args.kwargs
        assert kwargs['max_tokens'] == CHAT_MAX_TOKENS
        assert CARD in kwargs['system']
        assert llm.return_value.chat_messages_stream.call_args.args[0] == [
            {'role': 'user', 'content': '核心思想？'}]

    def test_partial_text_is_readable_mid_stream_and_cleared_after(self):
        session_id, assistant_id = self._streaming_turn()
        seen = []

        def fake_stream(messages, system='', max_tokens=None):
            yield '第一段'
            seen.append(get_partial(assistant_id))
            yield '第二段'

        with patch('core.chat.LLMClient') as llm:
            llm.return_value.chat_messages_stream.side_effect = fake_stream
            generate_reply(session_id, assistant_id)

        assert seen == ['第一段']
        assert get_partial(assistant_id) == ''

    def test_failure_keeps_the_partial_and_marks_error(self):
        session_id, assistant_id = self._streaming_turn()
        calls = {'n': 0}

        def flaky_stream(messages, system='', max_tokens=None):
            yield '半截'
            raise RuntimeError('boom')

        with patch('core.chat.LLMClient') as llm:
            llm.return_value.chat_messages_stream.side_effect = flaky_stream
            generate_reply(session_id, assistant_id)

        message = next(m for m in list_chat_messages(session_id)
                       if m['id'] == assistant_id)
        assert message['status'] == 'error'
        assert 'boom' in message['error_msg']
        assert message['content'] == '半截'
        assert get_partial(assistant_id) == ''

    def test_an_empty_stream_is_an_error_not_a_done_reply(self):
        """推理模型可能把整个 max_tokens 预算花在 reasoning_content 上，一个
        content delta 都不产出。空回复绝不能记成 done —— 否则界面只能显示「…」。"""
        session_id, assistant_id = self._streaming_turn()

        with patch('core.chat.LLMClient') as llm:
            llm.return_value.chat_messages_stream.return_value = iter([])
            generate_reply(session_id, assistant_id)

        message = next(m for m in list_chat_messages(session_id)
                       if m['id'] == assistant_id)
        assert message['status'] == 'error'
        assert message['error_msg']
