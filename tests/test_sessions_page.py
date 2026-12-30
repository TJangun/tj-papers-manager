"""会话管理页的布局与数据加载。"""
import importlib

from core.db import add_chat_message, add_paper, create_chat_session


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


def _sessions():
    importlib.import_module('app')
    return importlib.import_module('pages.sessions')


def test_layout_has_search_grid_and_actions():
    ids = _ids(_sessions().layout())

    assert {'sessions-search', 'sessions-grid', 'sessions-open-btn',
            'sessions-rename-btn', 'sessions-delete-btn',
            'sessions-rename-modal', 'sessions-delete-modal'} <= ids


def test_page_is_registered_under_sessions_path():
    importlib.import_module('app')
    import dash

    assert dash.page_registry['pages.sessions']['path'] == '/sessions'


def test_load_rows_returns_sessions_with_paper_titles():
    module = _sessions()
    paper = add_paper(title='Named Paper', level='browse', status='done')
    session_id = create_chat_session(paper.id, title='折扣建模')
    add_chat_message(session_id, 'user', '为什么有效？')

    rows = module._load_rows('')

    row = next(r for r in rows if r['id'] == session_id)
    assert row['paper_title'] == 'Named Paper'
    assert row['title'] == '折扣建模'
    assert row['message_count'] == 1


def test_load_rows_filters_by_search():
    module = _sessions()
    paper = add_paper(title='Paper A', level='browse', status='done')
    create_chat_session(paper.id, title='折扣建模')

    assert module._load_rows('不存在的关键词') == []
    assert len(module._load_rows('折扣')) == 1


def test_action_buttons_follow_selection():
    module = _sessions()

    assert module.toggle_session_actions([]) == (True, True, True)
    assert module.toggle_session_actions([{'id': 1}]) == (False, False, False)


def test_open_selected_session_emits_the_reader_deep_link():
    """钉住 sessions.py ↔ reader.py 的跨任务接口：两侧各自有测试，但没有一条
    断言这对字符串真的对得上。"""
    module = _sessions()
    paper = add_paper(title='P', level='browse', status='done')
    session_id = create_chat_session(paper.id)

    assert module.open_selected_session(1, session_id) == (
        '/reader/{}?tab=chat&session={}'.format(paper.id, session_id))
