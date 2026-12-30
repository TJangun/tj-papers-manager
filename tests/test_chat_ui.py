"""精读页「对话」tab 与会话管理页。"""
import importlib
from unittest.mock import patch

import dash_bootstrap_components as dbc
from dash import dcc, no_update

from core.chat import MAX_HISTORY_CHARS
from core.db import (
    add_chat_message, add_paper, create_chat_session, delete_chat_session,
    get_chat_session, list_chat_messages,
)


def _walk(component):
    if component is None:
        return []
    if isinstance(component, (list, tuple)):
        return [c for item in component for c in _walk(item)]
    items = [component]
    children = getattr(component, 'children', None)
    if isinstance(children, (list, tuple)):
        for child in children:
            items.extend(_walk(child))
    elif children is not None:
        items.extend(_walk(children))
    return items


def _ids(component):
    return {getattr(c, 'id', None) for c in _walk(component)}


def _texts(component):
    return [c for c in _walk(component) if isinstance(c, str)]


def _reader():
    importlib.import_module('app')
    return importlib.import_module('pages.reader')




class TestChatTab:
    def test_tab_order_puts_chat_right_of_share(self):
        reader = _reader()
        # reader 布局用的是 dbc.Tabs，而 dbc.Tabs 不是 dcc.Tabs 的子类，两种都要认。
        tabs = [c for c in _walk(reader.layout(paper_id='1'))
                if isinstance(c, (dcc.Tabs, dbc.Tabs))
                and getattr(c, 'id', None) == 'reader-tabs']

        assert [tab.tab_id for tab in tabs[0].children] == [
            'tab-pdf', 'tab-card', 'tab-share', 'tab-chat', 'tab-translation']

    def test_panel_exposes_picker_composer_and_message_area(self):
        ids = _ids(_reader()._build_chat_panel())

        assert {'chat-session-select', 'chat-new-session-btn', 'chat-context-mode',
                'chat-messages', 'chat-question-input', 'chat-send-btn',
                'chat-send-result', 'chat-status'} <= ids


    def test_chat_shell_is_mounted_statically_in_the_layout(self):
        """对话面板必须是 layout() 的静态外壳，而不是由 load_paper 输出。

        否则每次轮询 / 每种 reader-refresh 都会重建面板、清掉面板内回调写入的
        prop，其中 chat-question-input.value 无人重新拥有 —— 用户正在输入的
        问题会被读成空（T5 评审的 Important 发现）。
        """
        reader = _reader()
        ids = _ids(reader.layout(paper_id='1'))

        assert 'chat-question-input' in ids
        assert 'chat-messages' in ids
        assert 'reader-chat-panel' not in ids


class TestRenderChat:
    def test_renders_saved_messages_and_disables_polling(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')
        session_id = create_chat_session(paper.id)
        add_chat_message(session_id, 'user', '核心思想？')
        add_chat_message(session_id, 'assistant', '用自注意力。')

        children, status, poll_disabled, options, value, mode = reader.render_chat(
            0, 0, session_id, paper.id)

        assert any('核心思想？' in t for t in _texts(children))
        assert any('用自注意力。' in t for t in _texts(children))
        assert poll_disabled is True
        assert value == session_id
        assert mode == 'card'

    def test_shows_the_streaming_partial_and_keeps_polling(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')
        session_id = create_chat_session(paper.id)
        add_chat_message(session_id, 'user', 'Q')
        assistant_id = add_chat_message(session_id, 'assistant', '',
                                        status='streaming')

        with patch('core.chat_runtime.is_generating', return_value=True), \
             patch('core.chat_runtime.get_partial', return_value='半截答案'):
            children, status, poll_disabled, *_rest = reader.render_chat(
                0, 0, session_id, paper.id)

        assert any('半截答案' in t for t in _texts(children))
        assert poll_disabled is False
        assert status is not None

    def test_empty_state_does_not_create_a_session(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')

        children, _status, poll_disabled, options, value, _mode = reader.render_chat(
            0, 0, None, paper.id)

        assert options == []
        assert value is None
        assert poll_disabled is True
        assert any('还没有对话' in t for t in _texts(children))

    def test_an_empty_done_reply_is_explained_not_shown_as_an_ellipsis(self):
        reader = _reader()

        values = _texts(reader._render_chat_message(
            {'id': 9, 'role': 'assistant', 'content': '', 'status': 'done',
             'error_msg': None}))

        assert any('没有返回内容' in t for t in values)
        assert not any(t.strip() == '…' for t in values)

    def test_a_streaming_reply_with_no_tokens_yet_keeps_the_placeholder(self):
        reader = _reader()

        values = _texts(reader._render_chat_message(
            {'id': 10, 'role': 'assistant', 'content': '', 'status': 'streaming',
             'error_msg': None}))

        assert any(t.strip() == '…' for t in values)


class TestTruncationHint:
    """spec §5「上下文与成本」要求 UI 标注「更早的 K 轮未发送给模型」。"""

    def test_long_history_reports_the_dropped_message_count(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')
        session_id = create_chat_session(paper.id)
        # 「少而长」地把历史顶出窗口：尺寸跟着 MAX_HISTORY_CHARS 走，所以以后调整
        # 预算时这条依然真的触发裁剪（原先写死的 6×5000 在预算放宽到 320k 后就失效了）。
        big = 'x' * (MAX_HISTORY_CHARS // 2 + 1000)
        for _ in range(4):
            add_chat_message(session_id, 'user', big)

        _children, status, _poll, *_rest = reader.render_chat(
            0, 0, session_id, paper.id)

        assert any('未发送给模型' in t for t in _texts(status))

    def test_short_history_shows_no_hint(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')
        session_id = create_chat_session(paper.id)
        add_chat_message(session_id, 'user', 'Q')
        add_chat_message(session_id, 'assistant', 'A')

        _children, status, _poll, *_rest = reader.render_chat(
            0, 0, session_id, paper.id)

        assert not any('未发送给模型' in t for t in _texts(status))


class TestSendCallback:
    def test_creates_a_session_and_clears_the_input(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')

        with patch('core.chat_runtime.submit', return_value=True):
            value, refresh, session_id, result = reader.send_chat_message(
                1, '核心思想？', None, paper.id, 0)

        assert value == ''
        assert refresh == 1
        assert session_id is not None
        assert result == ''

    def test_blank_question_is_rejected(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')

        value, _refresh, _session_id, result = reader.send_chat_message(
            1, '   ', None, paper.id, 0)

        assert value is no_update
        assert result is not None

    def test_stale_session_id_falls_back_to_a_live_session(self):
        """stored 会话被别的标签页删掉后，发送不能永远卡在「正在生成」。"""
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')
        stale = create_chat_session(paper.id)
        assert delete_chat_session(stale) is True

        with patch('core.chat_runtime.submit', return_value=True):
            value, refresh, session_id, result = reader.send_chat_message(
                1, '核心思想？', stale, paper.id, 0)

        assert value == ''
        assert refresh == 1
        assert result == ''
        # 返回的必须是活会话，而且这次提问真的落了库。不断言 id 数值不同：
        # SQLite 会复用被删掉的 rowid。
        assert get_chat_session(session_id) is not None
        assert [m['content'] for m in list_chat_messages(session_id)] == [
            '核心思想？', '']


class TestLoopBreakingGuards:
    """render_chat 会写下拉/模式的值，这两个回调必须能安全空转（否则成环）。"""

    def test_selecting_the_same_session_does_not_bump_refresh(self):
        reader = _reader()

        session, refresh = reader.select_chat_session(7, 7, 3)

        assert session is no_update
        assert refresh is no_update

    def test_setting_the_same_context_mode_does_not_bump_refresh(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')
        session_id = create_chat_session(paper.id)   # 默认 card

        assert reader.set_context_mode('card', session_id, 5) is no_update

    def test_changing_context_mode_persists_and_bumps(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')
        session_id = create_chat_session(paper.id)

        result = reader.set_context_mode('full_text', session_id, 5)

        assert result == 6
        assert reader.get_chat_session(session_id)['context_mode'] == 'full_text'


class TestDeepLink:
    def test_session_and_tab_come_from_the_query_string(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')
        session_id = create_chat_session(paper.id)

        result_id, tab, _refresh = reader.open_session_from_url(
            '?tab=chat&session={}'.format(session_id), paper.id, 0)

        assert result_id == session_id
        assert tab == 'tab-chat'

    def test_first_load_picks_the_most_recent_session(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')
        create_chat_session(paper.id)
        newest = create_chat_session(paper.id)

        result_id, _tab, _refresh = reader.open_session_from_url('', paper.id, 0)

        assert result_id == newest

    def test_unknown_session_id_is_ignored(self):
        reader = _reader()
        paper = add_paper(title='P', level='browse', status='done')

        result_id, _tab, _refresh = reader.open_session_from_url(
            '?tab=chat&session=999999', paper.id, 0)

        assert result_id is None


class TestSessionOwnership:
    """手工构造的深链不能把别人的会话挂到本页论文上。"""

    def _two_papers(self):
        reader = _reader()
        paper = add_paper(title='Paper One', level='browse', status='done')
        other = add_paper(title='Paper Two', level='browse', status='done')
        foreign = create_chat_session(other.id)
        add_chat_message(foreign, 'user', '别的论文的机密问题')
        return reader, paper, other, foreign

    def test_foreign_session_is_not_selected_from_the_url(self):
        reader, paper, _other, foreign = self._two_papers()

        result_id, _tab, _refresh = reader.open_session_from_url(
            '?tab=chat&session={}'.format(foreign), paper.id, 0)

        assert result_id is None

    def test_foreign_session_is_not_rendered(self):
        reader, paper, _other, foreign = self._two_papers()

        children, _status, _poll, _options, value, _mode = reader.render_chat(
            0, 0, foreign, paper.id)

        assert value is None
        assert not any('别的论文的机密问题' in t for t in _texts(children))
