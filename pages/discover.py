"""Task-based papers.cool tracking and quick add actions."""
import datetime
import logging

import dash
from dash import html, dcc, callback, Input, Output, State, ctx, no_update, ALL
import dash_bootstrap_components as dbc
import dash_ag_grid as dag

from core.db import (
    list_tracking_tasks,
    tracking_task_stats,
    transition_tracking_task,
)
from core.quick_add import direct_quick_add, direct_quick_add_official
from core.tracking import SOURCE_KEY, ensure_recent_tracking_tasks

logger = logging.getLogger(__name__)

HISTORY_COLUMN_DEFS = [
    {'field': 'scheduled_date', 'headerName': '检查日期', 'width': 120},
    {'field': 'source_date',    'headerName': '目标日期', 'width': 120},
    {
        'field': 'status', 'headerName': '状态', 'width': 100,
        'cellRenderer': 'TrackingStatusBadge',
    },
    {'field': 'handled_at', 'headerName': '处理时间', 'width': 140},
    {
        'field': 'source_url', 'headerName': '外链', 'flex': 1,
        'cellRenderer': 'SourceLink',
        'sortable': False, 'filter': False,
    },
]


dash.register_page(__name__, path='/discover', name='定期论文概览', order=10)


def layout(**kwargs):
    # 查询串会作为关键字参数传进来（见 pages/reader.py 的说明），**kwargs 不能删。
    initial_alert = None
    try:
        ensure_recent_tracking_tasks()
    except Exception as exc:
        logger.exception('补生成论文跟踪任务失败')
        initial_alert = dbc.Alert(
            f'任务补生成失败：{exc}', color='warning', className='py-2'
        )

    return html.Div([
        dbc.Row([
            dbc.Col([
                html.H4('定期论文概览', className='mb-1 fw-bold'),
                html.P('处理 papers.cool cs.IR 检查任务并快速收录论文',
                       className='text-muted mb-0'),
            ]),
            dbc.Col(
                dbc.RadioItems(
                    id='discover-view-mode',
                    options=[
                        {'label': '待办', 'value': 'pending'},
                        {'label': '历史', 'value': 'history'},
                    ],
                    value='pending',
                    inline=True,
                    className='discover-view-switch',
                    inputClassName='me-1',
                    labelClassName='me-3 small',
                ),
                width='auto', className='d-flex align-items-center',
            ),
        ], className='align-items-center mb-3'),
        html.Div(initial_alert, id='discover-load-alert'),
        dbc.Row([
            dbc.Col([
                dbc.InputGroup([
                    dbc.InputGroupText('回刷天数'),
                    dbc.Input(
                        id='discover-backfill-days', type='number',
                        value=90, min=1, max=3650, step=1,
                        style={'maxWidth': '120px'},
                    ),
                    dbc.Button(
                        '回刷历史待办', id='discover-backfill-btn',
                        color='outline-primary', n_clicks=0,
                    ),
                ]),
            ], width='auto'),
            dbc.Col(
                html.Div(id='discover-backfill-alert'),
                className='d-flex align-items-center',
            ),
        ], className='align-items-center mb-3'),
        html.Div(id='discover-stats', className='mb-3'),
        dbc.Row([
            dbc.Col([
                html.Div(id='discover-task-alert'),
                html.Div(id='discover-task-list'),
                dag.AgGrid(
                    id='discover-history-grid',
                    rowData=[],
                    columnDefs=HISTORY_COLUMN_DEFS,
                    defaultColDef={
                        'sortable': True, 'filter': True, 'resizable': True,
                    },
                    dashGridOptions={
                        'pagination': True,
                        'paginationPageSize': 20,
                        'rowSelection': 'single',
                        'animateRows': False,
                        'rowHeight': 40,
                        'getRowId': {'function': 'params.data.id.toString()'},
                    },
                    style={'height': '60vh', 'display': 'none'},
                    className='ag-theme-alpine',
                ),
            ], xs=12, lg=8),
            dbc.Col(_build_quick_add_panel(), xs=12, lg=4),
        ], className='g-3'),
        dcc.Store(id='discover-refresh', data=0),
    ], className='p-4')


def _build_quick_add_panel():
    return dbc.Card([
        dbc.CardHeader(html.Strong('快速添加论文')),
        dbc.CardBody([
            dbc.Label('粘贴 papers.cool 分享内容'),
            dbc.Textarea(
                id='discover-share-input', rows=11,
                placeholder='标题、arXiv 链接、Authors、Summary',
            ),
            dbc.Row([
                dbc.Col(
                    dbc.Button(
                        '识别并获取英文原文后写入数据库',
                        id='discover-official-add-btn',
                        color='primary', className='w-100 py-2', n_clicks=0,
                    ),
                    xs=12, md=6,
                ),
                dbc.Col(
                    dbc.Button(
                        '直接写入数据库',
                        id='discover-direct-write-btn',
                        color='outline-secondary', className='w-100 py-2',
                        n_clicks=0,
                    ),
                    xs=12, md=6,
                ),
            ], className='g-2 mt-2'),
            html.Div(
                '左侧按钮会先获取官方英文元数据再写入；右侧按钮直接使用当前输入写入，不获取英文原文。',
                className='text-muted small mt-2',
            ),
            dcc.Loading(
                html.Div(id='discover-quick-alert', className='mt-2'),
                type='default',
            ),
        ]),
    ])


def _stat_box(label, value, hex_color):
    return dbc.Col(
        html.Div([
            html.Div(str(value), className='fs-4 fw-bold',
                     style={'color': hex_color}),
            html.Small(label, className='text-muted'),
        ], className='discover-stat-box'),
        xs=6, md=3,
    )


def _build_task_item(task: dict):
    is_pending = task['status'] == 'pending'
    scheduled = datetime.date.fromisoformat(task['scheduled_date'])
    today = datetime.date.today()
    if is_pending and scheduled < today:
        badge = dbc.Badge('逾期', color='danger')
    elif is_pending and scheduled == today:
        badge = dbc.Badge('今天', color='primary')
    else:
        label = '已完成' if task['status'] == 'completed' else '已跳过'
        color = 'success' if task['status'] == 'completed' else 'secondary'
        badge = dbc.Badge(label, color=color)

    actions = [
        html.A(
            dbc.Button('打开外链', color='outline-primary', size='sm'),
            href=task['source_url'], target='_blank',
            rel='noopener noreferrer',
        )
    ]
    if is_pending:
        actions.extend([
            dbc.Button(
                '完成', id={'type': 'discover-task-complete', 'index': task['id']},
                color='success', size='sm', n_clicks=0,
            ),
            dbc.Button(
                '跳过', id={'type': 'discover-task-skip', 'index': task['id']},
                color='outline-secondary', size='sm', n_clicks=0,
            ),
        ])

    return html.Div([
        html.Div([
            html.Div([
                html.Strong('cs.IR 检查 · {}'.format(task['scheduled_date'])),
                html.Div('目标页面日期：{}'.format(task['source_date']),
                         className='text-muted small'),
            ]),
            badge,
        ], className='d-flex justify-content-between align-items-start'),
        html.Div(task['source_url'], className='small text-muted text-break mt-2'),
        html.Div(actions, className='d-flex gap-2 mt-2 flex-wrap'),
        html.Small(
            '处理时间：{}'.format(task['handled_at']), className='text-muted d-block mt-2'
        ) if task.get('handled_at') else None,
    ], className='discover-task-item')


# ── Dashboard refresh callback ──

@callback(
    Output('discover-stats', 'children'),
    Output('discover-task-list', 'children'),
    Output('discover-task-list', 'style'),
    Output('discover-history-grid', 'rowData'),
    Output('discover-history-grid', 'style'),
    Input('discover-refresh', 'data'),
    Input('discover-view-mode', 'value'),
)
def refresh_dashboard(_refresh, view_mode):
    stats = tracking_task_stats(
        today=datetime.date.today(), source_key=SOURCE_KEY
    )
    stat_row = dbc.Row([
        _stat_box('待处理', stats['pending'], '#2E6FB7'),
        _stat_box('逾期', stats['overdue'], '#C2452B'),
    ], className='g-2')

    if view_mode == 'pending':
        tasks = list_tracking_tasks(
            statuses=['pending'], source_key=SOURCE_KEY, limit=None,
        )
        if tasks:
            task_view = [_build_task_item(task) for task in tasks]
        else:
            task_view = dbc.Alert(
                '当前没有待处理任务', color='light', className='text-muted'
            )
        return (stat_row, task_view, {'display': 'block'},
                [], {'height': '60vh', 'display': 'none'})
    else:
        tasks = list_tracking_tasks(
            statuses=['completed', 'skipped'], source_key=SOURCE_KEY, limit=None,
        )
        return (stat_row, [], {'display': 'none'},
                tasks, {'height': '60vh', 'display': 'block'})


# ── Task action callbacks ──


def _apply_task_action(triggered, triggered_value, refresh):
    if not isinstance(triggered, dict) or not triggered_value:
        return no_update, no_update

    target = 'completed' if triggered['type'].endswith('complete') else 'skipped'
    if not transition_tracking_task(int(triggered['index']), target):
        return (refresh or 0) + 1, dbc.Alert(
            '任务状态已变化，已刷新当前状态', color='warning', className='py-2'
        )
    return (refresh or 0) + 1, None


@callback(
    Output('discover-refresh', 'data', allow_duplicate=True),
    Output('discover-task-alert', 'children', allow_duplicate=True),
    Input({'type': 'discover-task-complete', 'index': ALL}, 'n_clicks'),
    Input({'type': 'discover-task-skip', 'index': ALL}, 'n_clicks'),
    State('discover-refresh', 'data'),
    prevent_initial_call=True,
)
def handle_task_action(_complete_clicks, _skip_clicks, refresh):
    triggered = ctx.triggered_id
    triggered_value = ctx.triggered[0]['value'] if ctx.triggered else None
    return _apply_task_action(triggered, triggered_value, refresh)


# ── Backfill callbacks ──

def _apply_backfill(days, refresh):
    try:
        days = int(days)
    except (TypeError, ValueError):
        return no_update, dbc.Alert(
            '请输入有效的回刷天数', color='warning', className='py-2'
        )
    if days < 1 or days > 3650:
        return no_update, dbc.Alert(
            '回刷天数需在 1–3650 之间', color='warning', className='py-2'
        )
    added = ensure_recent_tracking_tasks(limit=days)
    next_refresh = (refresh or 0) + 1
    if added:
        alert = dbc.Alert(
            '已回刷，新增 {} 个待办'.format(added),
            color='success', className='py-2',
        )
    else:
        alert = dbc.Alert(
            '无新增，历史待办已是最新', color='info', className='py-2',
        )
    return next_refresh, alert


@callback(
    Output('discover-refresh', 'data', allow_duplicate=True),
    Output('discover-backfill-alert', 'children', allow_duplicate=True),
    Input('discover-backfill-btn', 'n_clicks'),
    State('discover-backfill-days', 'value'),
    State('discover-refresh', 'data'),
    prevent_initial_call=True,
)
def handle_backfill(_clicks, days, refresh):
    return _apply_backfill(days, refresh)


# ── Quick add callbacks ──


def _quick_add_alert(prefix: str, paper_id: int, color: str):
    return dbc.Alert([
        prefix,
        html.A('打开论文详情', href='/reader/{}'.format(paper_id)),
    ], color=color, className='py-2')


def _apply_quick_add_action(triggered_id, raw_text):
    if triggered_id == 'discover-official-add-btn':
        result = direct_quick_add_official(raw_text)
        success_prefix = '已识别并获取英文原文后写入：'
    elif triggered_id == 'discover-direct-write-btn':
        result = direct_quick_add(raw_text)
        success_prefix = '已直接写入：'
    else:
        return no_update, no_update

    if result['status'] == 'created':
        return _quick_add_alert(success_prefix, result['paper_id'], 'success'), ''
    if result['status'] == 'duplicate':
        return _quick_add_alert('该论文已在库中：', result['paper_id'], 'info'), no_update
    if result['status'] == 'invalid':
        return dbc.Alert(
            result.get('message', '输入无效'),
            color='warning', className='py-2',
        ), no_update
    return dbc.Alert(
        '写入失败：{}'.format(result.get('message', '请重试')),
        color='danger', className='py-2',
    ), no_update


@callback(
    Output('discover-quick-alert', 'children'),
    Output('discover-share-input', 'value'),
    Input('discover-official-add-btn', 'n_clicks'),
    Input('discover-direct-write-btn', 'n_clicks'),
    State('discover-share-input', 'value'),
    prevent_initial_call=True,
    running=[
        (Output('discover-official-add-btn', 'disabled'), True, False),
        (Output('discover-direct-write-btn', 'disabled'), True, False),
    ],
)
def handle_quick_add(_official_clicks, _direct_clicks, raw_text):
    return _apply_quick_add_action(ctx.triggered_id, raw_text or '')
