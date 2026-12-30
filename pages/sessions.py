"""
会话管理：全局所有论文对话会话的列表、搜索、打开、重命名与删除。

路径为静态路由，app.py:_navbar() 会按 order 自动把它放进顶部导航。
"""
import dash
import dash_ag_grid as dag
import dash_bootstrap_components as dbc
from dash import callback, dcc, html, ctx, Input, Output, State, no_update

from core.db import (delete_chat_session, get_chat_session,
                     list_chat_sessions, rename_chat_session)

dash.register_page(__name__, path='/sessions', name='会话管理', order=20)

COLUMN_DEFS = [
    {'field': 'paper_title', 'headerName': '论文', 'flex': 2, 'minWidth': 200},
    {'field': 'title', 'headerName': '会话', 'flex': 1, 'minWidth': 140},
    {'field': 'context_mode', 'headerName': '依据', 'width': 100},
    {'field': 'message_count', 'headerName': '消息', 'width': 90},
    {'field': 'last_preview', 'headerName': '最后提问', 'flex': 2, 'minWidth': 180},
    {'field': 'updated_at', 'headerName': '最后活跃', 'width': 150},
]


def _load_rows(search: str = ''):
    """给测试直接调用的数据入口。"""
    return list_chat_sessions(search=search or '')


def layout(**kwargs):
    # 查询串会作为关键字参数传进来（见 pages/reader.py 的说明），**kwargs 不能删。
    return html.Div([
        html.H4('会话管理', className='mb-1'),
        html.Small('所有论文的对话会话，点「打开」进到该论文的对话 tab。',
                   className='text-muted d-block mb-3'),

        dbc.Row([
            dbc.Col(dbc.Input(id='sessions-search', type='search', size='sm',
                              placeholder='搜索会话标题或论文标题…'), width=4),
            dbc.Col(dbc.Button('打开', id='sessions-open-btn', color='primary',
                               size='sm', disabled=True), width='auto'),
            dbc.Col(dbc.Button('重命名', id='sessions-rename-btn',
                               color='outline-secondary', size='sm', disabled=True),
                    width='auto'),
            dbc.Col(dbc.Button('删除', id='sessions-delete-btn',
                               color='outline-danger', size='sm', disabled=True),
                    width='auto'),
        ], className='g-2 mb-2 align-items-center'),

        dag.AgGrid(
            id='sessions-grid',
            columnDefs=COLUMN_DEFS,
            rowData=[],
            defaultColDef={'sortable': True, 'resizable': True},
            dashGridOptions={'rowSelection': 'single',
                             'suppressCellFocus': True},
            style={'height': 'calc(100vh - 280px)'},
        ),

        html.Div(id='sessions-result', className='mt-2'),

        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle('重命名会话')),
            dbc.ModalBody(dbc.Input(id='sessions-rename-input', type='text')),
            dbc.ModalFooter([
                dbc.Button('取消', id='sessions-rename-cancel',
                           color='secondary', size='sm', className='me-2'),
                dbc.Button('保存', id='sessions-rename-save',
                           color='primary', size='sm'),
            ]),
        ], id='sessions-rename-modal', is_open=False),

        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle('删除会话')),
            dbc.ModalBody('删除后该会话的所有消息都会消失，无法恢复。'),
            dbc.ModalFooter([
                dbc.Button('取消', id='sessions-delete-cancel',
                           color='secondary', size='sm', className='me-2'),
                dbc.Button('确认删除', id='sessions-delete-confirm',
                           color='danger', size='sm'),
            ]),
        ], id='sessions-delete-modal', is_open=False),

        dcc.Store(id='sessions-selected', data=None),
        dcc.Store(id='sessions-refresh', data=0),
        dcc.Store(id='sessions-nav-target', data=None),
    ], className='p-3')


@callback(
    Output('sessions-grid', 'rowData'),
    Input('sessions-search', 'value'),
    Input('sessions-refresh', 'data'),
)
def load_sessions(search, _refresh):
    """只负责行数据。**不要**把 selectedRows 当输入——否则每选中一行都会重写
    rowData，把刚选中的行刷掉。"""
    return _load_rows(search)


@callback(
    Output('sessions-open-btn', 'disabled'),
    Output('sessions-rename-btn', 'disabled'),
    Output('sessions-delete-btn', 'disabled'),
    Input('sessions-grid', 'selectedRows'),
)
def toggle_session_actions(selected_rows):
    has_selection = bool(selected_rows)
    return not has_selection, not has_selection, not has_selection


@callback(
    Output('sessions-selected', 'data'),
    Input('sessions-grid', 'selectedRows'),
    prevent_initial_call=True,
)
def remember_selection(selected_rows):
    if not selected_rows:
        return None
    return selected_rows[0]['id']


@callback(
    Output('sessions-rename-modal', 'is_open'),
    Output('sessions-rename-input', 'value'),
    Input('sessions-rename-btn', 'n_clicks'),
    Input('sessions-rename-cancel', 'n_clicks'),
    State('sessions-selected', 'data'),
    prevent_initial_call=True,
)
def toggle_rename_modal(_open, _cancel, session_id):
    if ctx.triggered_id == 'sessions-rename-btn' and session_id:
        session = get_chat_session(int(session_id))
        return True, (session or {}).get('title') or ''
    return False, no_update


@callback(
    Output('sessions-rename-modal', 'is_open', allow_duplicate=True),
    Output('sessions-refresh', 'data', allow_duplicate=True),
    Output('sessions-result', 'children'),
    Input('sessions-rename-save', 'n_clicks'),
    State('sessions-rename-input', 'value'),
    State('sessions-selected', 'data'),
    State('sessions-refresh', 'data'),
    prevent_initial_call=True,
)
def save_rename(_n, title, session_id, refresh):
    if not session_id:
        return no_update, no_update, no_update
    title = (title or '').strip()
    if not title:
        return no_update, no_update, dbc.Alert('标题不能为空', color='warning',
                                               duration=2000, className='py-1')
    rename_chat_session(int(session_id), title)
    return False, (refresh or 0) + 1, dbc.Alert('已重命名', color='success',
                                                duration=2000, className='py-1')


@callback(
    Output('sessions-delete-modal', 'is_open'),
    Input('sessions-delete-btn', 'n_clicks'),
    Input('sessions-delete-cancel', 'n_clicks'),
    State('sessions-selected', 'data'),
    prevent_initial_call=True,
)
def toggle_delete_modal(_delete, _cancel, session_id):
    if ctx.triggered_id == 'sessions-delete-btn' and session_id:
        return True
    return False


@callback(
    Output('sessions-delete-modal', 'is_open', allow_duplicate=True),
    Output('sessions-refresh', 'data', allow_duplicate=True),
    Output('sessions-selected', 'data', allow_duplicate=True),
    Output('sessions-result', 'children', allow_duplicate=True),
    Input('sessions-delete-confirm', 'n_clicks'),
    State('sessions-selected', 'data'),
    State('sessions-refresh', 'data'),
    prevent_initial_call=True,
)
def confirm_delete_session(_n, session_id, refresh):
    if not session_id:
        return no_update, no_update, no_update, no_update
    delete_chat_session(int(session_id))
    return False, (refresh or 0) + 1, None, dbc.Alert(
        '已删除', color='success', duration=2000, className='py-1')


@callback(
    Output('sessions-nav-target', 'data'),
    Input('sessions-open-btn', 'n_clicks'),
    State('sessions-selected', 'data'),
    prevent_initial_call=True,
)
def open_selected_session(_n, session_id):
    if not session_id:
        return no_update
    session = get_chat_session(int(session_id))
    if not session:
        return no_update
    return '/reader/{}?tab=chat&session={}'.format(session['paper_id'], session_id)


# 仓库既有跳转方式（见 library.py）：clientside 写 window.location.href
dash.clientside_callback(
    """
    function(target) {
        if (target) { window.location.href = target; }
        return window.dash_clientside.no_update;
    }
    """,
    Output('sessions-nav-target', 'data', allow_duplicate=True),
    Input('sessions-nav-target', 'data'),
    prevent_initial_call=True,
)
