"""对话会话与消息的持久化。"""
import core.db
from core.db import (
    add_chat_message, add_paper, create_chat_session, delete_chat_session,
    delete_paper, get_chat_session, get_or_create_chat_session,
    list_chat_messages, list_chat_sessions, rename_chat_session,
    reset_stale_chat_messages, set_chat_session_context_mode,
)


def _paper(title='Chat Paper'):
    return add_paper(title=title, level='browse', status='done')


def test_create_and_get_session():
    paper = _paper()
    session_id = create_chat_session(paper.id)

    session = get_chat_session(session_id)
    assert session['paper_id'] == paper.id
    assert session['title'] == '新会话'
    assert session['context_mode'] == 'card'


def test_get_or_create_returns_the_newest_existing_session():
    paper = _paper()
    first = get_or_create_chat_session(paper.id)
    second = create_chat_session(paper.id)

    assert get_or_create_chat_session(paper.id) == second
    assert first != second


def test_messages_are_returned_oldest_first():
    paper = _paper()
    session_id = create_chat_session(paper.id)
    add_chat_message(session_id, 'user', 'Q1')
    add_chat_message(session_id, 'assistant', 'A1')
    add_chat_message(session_id, 'user', 'Q2')

    assert [m['content'] for m in list_chat_messages(session_id)] == ['Q1', 'A1', 'Q2']


def test_list_sessions_carries_paper_title_count_and_preview():
    paper = _paper('Named Paper')
    session_id = create_chat_session(paper.id)
    add_chat_message(session_id, 'user', '第一个问题')
    add_chat_message(session_id, 'assistant', '答案')

    row = next(r for r in list_chat_sessions() if r['id'] == session_id)
    assert row['paper_title'] == 'Named Paper'
    assert row['message_count'] == 2
    assert row['last_preview'] == '第一个问题'


def test_list_sessions_can_filter_by_paper_and_search():
    paper_a = _paper('Paper A')
    paper_b = _paper('Paper B')
    session_a = create_chat_session(paper_a.id, title='折扣建模')
    session_b = create_chat_session(paper_b.id, title='召回排序')

    assert [r['id'] for r in list_chat_sessions(paper_id=paper_a.id)] == [session_a]
    assert [r['id'] for r in list_chat_sessions(search='召回')] == [session_b]
    assert [r['id'] for r in list_chat_sessions(search='Paper A')] == [session_a]


def test_search_escapes_like_metacharacters():
    """'%' / '_' 是 LIKE 的通配符；不转义就会「搜什么都匹配全部会话」。"""
    paper = _paper('Paper A')
    create_chat_session(paper.id, title='折扣建模')
    create_chat_session(paper.id, title='召回排序')

    assert list_chat_sessions(search='%') == []
    assert list_chat_sessions(search='_') == []


def test_delete_session_removes_its_messages():
    paper = _paper()
    session_id = create_chat_session(paper.id)
    add_chat_message(session_id, 'user', 'Q')

    assert delete_chat_session(session_id) is True
    assert get_chat_session(session_id) is None
    # 直接查子表：list_chat_messages 在会话行消失后会短路返回 []，
    # 只断言它等于 [] 其实什么都没证明。
    with core.db.Session() as s:
        assert s.query(core.db.ChatMessage).filter_by(
            session_id=session_id).count() == 0


def test_deleting_a_paper_cascades_to_its_sessions():
    paper = _paper()
    session_id = create_chat_session(paper.id)
    add_chat_message(session_id, 'user', 'Q')

    assert delete_paper(paper.id) is True
    assert get_chat_session(session_id) is None
    # 同样直接查子表：会话删掉不等于消息被级联删掉。
    with core.db.Session() as s:
        assert s.query(core.db.ChatSession).filter_by(
            id=session_id).count() == 0
        assert s.query(core.db.ChatMessage).filter_by(
            session_id=session_id).count() == 0


def test_rename_and_context_mode_persist():
    paper = _paper()
    session_id = create_chat_session(paper.id)

    assert rename_chat_session(session_id, '折扣建模') is True
    assert set_chat_session_context_mode(session_id, 'full_text') is True

    session = get_chat_session(session_id)
    assert session['title'] == '折扣建模'
    assert session['context_mode'] == 'full_text'


def test_unknown_ids_are_handled():
    assert get_chat_session(999999) is None
    assert list_chat_messages(999999) == []
    assert delete_chat_session(999999) is False
    assert rename_chat_session(999999, 'x') is False
    assert set_chat_session_context_mode(999999, 'card') is False


def test_reset_stale_chat_messages_marks_interrupted():
    paper = _paper()
    session_id = create_chat_session(paper.id)
    message_id = add_chat_message(session_id, 'assistant', '半截',
                                  status='streaming')

    reset_stale_chat_messages()

    message = next(m for m in list_chat_messages(session_id)
                   if m['id'] == message_id)
    assert message['status'] == 'interrupted'
    assert message['content'] == '半截'
