"""
Library main page: level-filtered paper list with search, add, upgrade, delete.
"""
import json
import dash
from dash import html, dcc, callback, Input, Output, State, ctx, no_update
import dash_bootstrap_components as dbc
import dash_ag_grid as dag

from core.db import list_papers, stats, delete_paper
from core.arxiv import extract_arxiv_ids
from core.batch_add import get_batch_job, start_batch_add
from core.doi import is_doi, normalize_doi
from core.quick_add import confirm_doi_add, confirm_quick_add

dash.register_page(__name__, path='/', name='论文库', order=0)

# ──────────────────────────── Constants ──────────────────────────

LEVEL_META = {
    'overview':  ('概览级', 'secondary'),
    'browse':    ('粗读级', 'primary'),
    'deep_read': ('精读级', 'danger'),
}

STATUS_META = {
    'idle':       ('待处理', 'secondary'),
    'processing': ('处理中', 'info'),
    'done':       ('完成', 'success'),
    'error':      ('出错', 'dark'),
}

COLUMN_DEFS = [
    {'field': 'id',       'headerName': 'ID',   'width': 70,  'hide': True},
    {
        'field': 'title', 'headerName': '标题', 'flex': 3,
        'cellRenderer': 'BilingualTitle',
        'tooltipValueGetter': {
            'function': 'params.data.title_zh ? params.value + " &#10; " + params.data.title_zh : params.value'
        },
    },
    {'field': 'authors',  'headerName': '作者',  'flex': 2},
    {'field': 'year',     'headerName': '年份',  'width': 90},
    {'field': 'source',   'headerName': '来源',  'flex': 1},
    {
        'field': 'level', 'headerName': '级别', 'width': 100,
        'cellRenderer': 'StatusBadge',
    },
    {
        'field': 'status', 'headerName': '状态', 'width': 100,
        'cellRenderer': 'StatusBadge',
        'tooltipValueGetter': {'function':
            'params.data.error_msg ? "Error: " + params.data.error_msg : params.data.status'
        },
    },
    {
        'field': 'tags', 'headerName': '标签', 'flex': 1,
        'valueFormatter': {'function': 'params.value ? params.value.join(", ") : ""'},
    },
    {'field': 'created_at', 'headerName': '添加日期', 'width': 120},
    {
        'headerName': '操作', 'width': 160,
        'cellRenderer': 'ActionButtons',
        'sortable': False, 'filter': False,
    },
]


# ──────────────────────────── Layout ─────────────────────────────

def layout(**kwargs):
    # 查询串会作为关键字参数传进来（见 pages/reader.py 的说明），**kwargs 不能删。
    return html.Div([

        # ─── Top toolbar ─────────────────────────────────────────
        dbc.Row([
            dbc.Col(html.Div([
                html.Div('My Reading List', className='page-eyebrow'),
                html.H4('论文库', className='mb-0'),
            ]), width='auto', className='d-flex align-items-center'),
            dbc.Col(
                dbc.InputGroup([
                    dbc.Input(id='lib-search', placeholder='搜索标题、作者、摘要...',
                              debounce=True, type='text'),
                    dbc.Button('搜索', id='lib-search-btn', color='outline-secondary'),
                ]),
                width=4,
            ),
            dbc.Col(
                dbc.Select(
                    id='lib-level-filter',
                    options=[{'label': '全部级别', 'value': ''}] +
                            [{'label': v[0], 'value': k} for k, v in LEVEL_META.items()],
                    value='',
                ),
                width=2,
            ),
            dbc.Col(
                html.Div([
                    dbc.Button('＋ 添加论文', id='lib-add-btn', color='primary'),
                ], className='d-flex justify-content-end'),
                width='auto', className='ms-auto',
            ),
        ], className='mb-3 align-items-center'),

        # ─── Stat cards ──────────────────────────────────────────
        dbc.Row(id='lib-stats-row', className='mb-3'),

        # ─── Processing progress ──────────────────────────────────
        html.Div(id='lib-processing-progress', className='mb-2'),

        # ─── Batch add progress ───────────────────────────────────
        html.Div(id='lib-batch-progress', className='mb-2'),

        # ─── Paper grid ──────────────────────────────────────────
        dag.AgGrid(
            id='lib-grid',
            rowData=[],
            columnDefs=COLUMN_DEFS,
            defaultColDef={
                'sortable': True, 'filter': True,
                'resizable': True, 'floatingFilter': False,
            },
            dashGridOptions={
                'pagination': True,
                'paginationPageSize': 20,
                'rowSelection': 'single',
                'animateRows': False,
                'tooltipShowDelay': 300,
                'rowHeight': 56,
                'getRowId': {'function': 'params.data.id.toString()'},
                'suppressAnimationFrame': True,
                'ensureDomOrder': True,
            },
            style={'height': '75vh'},
            className='ag-theme-alpine',
        ),

        # ─── Add paper modal ─────────────────────────────────────
        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle('添加论文')),
            dbc.ModalBody([
                dbc.Tabs([
                    dbc.Tab(label='DOI / arXiv ID', tab_id='tab-id', children=[
                        html.Div(className='mt-3', children=[
                            dbc.Label('输入 DOI 或 arXiv ID'),
                            dbc.Input(id='add-paper-id-input',
                                      placeholder='e.g. 2303.08774 or 10.1145/xxx',
                                      type='text'),
                            dbc.FormText('添加后自动拉取元数据（标题、作者、年份、来源）。'
                                       '后续可升级到粗读级下载 PDF。'),
                        ]),
                    ]),
                    dbc.Tab(label='手动填写', tab_id='tab-manual', children=[
                        html.Div(className='mt-3', children=[
                            dbc.Label('标题 *'),
                            dbc.Input(id='add-manual-title', placeholder='Paper title',
                                      type='text', className='mb-2'),
                            dbc.Label('作者（逗号分隔）'),
                            dbc.Input(id='add-manual-authors', placeholder='Author 1, Author 2',
                                      type='text', className='mb-2'),
                            dbc.Row([
                                dbc.Col([
                                    dbc.Label('年份'),
                                    dbc.Input(id='add-manual-year', placeholder='2024',
                                              type='number'),
                                ], width=4),
                                dbc.Col([
                                    dbc.Label('来源'),
                                    dbc.Input(id='add-manual-source',
                                              placeholder='NeurIPS 2024', type='text'),
                                ], width=8),
                            ], className='mb-2'),
                            dbc.Label('DOI'),
                            dbc.Input(id='add-manual-doi', placeholder='10.xxx/xxx',
                                      type='text', className='mb-2'),
                            dbc.Label('arXiv ID'),
                            dbc.Input(id='add-manual-arxiv', placeholder='2303.08774',
                                      type='text'),
                        ]),
                    ]),
                    dbc.Tab(label='批量 arXiv ID', tab_id='tab-batch', children=[
                        html.Div(className='mt-3', children=[
                            dbc.Label('粘贴 arXiv ID 列表'),
                            dbc.Textarea(
                                id='add-batch-ids-input', rows=8,
                                placeholder='每行一个，也可直接粘贴含 ID 的表格或 URL 列表',
                            ),
                            dbc.FormText(
                                '从任意文本中识别 arXiv ID（支持 Markdown 表格、arXiv 链接、'
                                'arXiv: 前缀与 vN 版本号）。每条都按「识别并获取英文原文」流程'
                                '写入官方英文元数据：概览级、不下载 PDF，已存在的自动跳过。'
                                '单次最多 100 条。'
                            ),
                        ]),
                    ]),
                ], id='add-paper-tabs', active_tab='tab-id'),
                html.Div(id='add-paper-alert', className='mt-2'),
            ]),
            dbc.ModalFooter([
                dbc.Button('取消', id='add-paper-cancel', color='secondary', outline=True),
                dbc.Button('确认添加', id='add-paper-confirm', color='primary'),
            ]),
        ], id='add-paper-modal', is_open=False, size='lg'),

        # ─── Upgrade confirmation modal ──────────────────────────
        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle(id='upgrade-modal-title')),
            dbc.ModalBody(id='upgrade-modal-body'),
            dbc.ModalFooter([
                dbc.Button('取消', id='upgrade-cancel', color='secondary', outline=True),
                dbc.Button('确认升级', id='upgrade-confirm', color='primary'),
            ]),
        ], id='upgrade-modal', is_open=False),

        # ─── Delete confirmation modal ───────────────────────────
        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle('确认删除')),
            dbc.ModalBody('确定要删除这篇论文吗？相关笔记和 PDF 也会一并删除。'),
            dbc.ModalFooter([
                dbc.Button('取消', id='del-cancel', color='secondary', outline=True),
                dbc.Button('确认删除', id='del-confirm', color='danger'),
            ]),
        ], id='del-modal', is_open=False),

        # ─── Hidden stores ───────────────────────────────────────
        dcc.Store(id='lib-pending-delete-id'),
        dcc.Store(id='lib-pending-upgrade-id'),
        dcc.Store(id='lib-pending-upgrade-target'),
        dcc.Store(id='lib-refresh-signal', data=0),

        # Batch add by arXiv ID: job handle + fast poll while it runs
        dcc.Store(id='lib-batch-job'),
        dcc.Interval(id='lib-batch-interval', interval=30000, n_intervals=0),

        # Polling: 3s when tasks running, 30s otherwise
        dcc.Interval(id='lib-poll-interval', interval=3000, n_intervals=0),

        # Navigation target (clientside callback)
        dcc.Store(id='lib-nav-target', data=None),

    ], className='p-4')


# ──────────────────────────── Callbacks ──────────────────────────

@callback(
    Output('lib-stats-row',             'children'),
    Output('lib-grid',                  'rowData'),
    Output('lib-processing-progress',   'children'),
    Output('lib-poll-interval',         'interval'),
    Input('lib-refresh-signal',         'data'),
    Input('lib-poll-interval',          'n_intervals'),
    Input('lib-search',                 'value'),
    Input('lib-level-filter',           'value'),
)
def refresh_library(signal, _tick, search, level_filter):
    from core.tasks import running_count

    st = stats()
    stat_cards = dbc.Row([
        _stat_card('论文总数', st['total'],     '#FFF3C4', '📚'),
        _stat_card('概览级',  st['overview'],  '#ECE7D9', '👁'),
        _stat_card('粗读级',  st['browse'],    '#DDF1FB', '📖'),
        _stat_card('精读级',  st['deep_read'], '#FDE3DC', '✅'),
    ])

    papers = list_papers(search=search or '', level=level_filter or '')
    for p in papers:
        if isinstance(p.get('tags'), str):
            try:
                p['tags'] = json.loads(p['tags'])
            except Exception:
                p['tags'] = []

    # Processing progress
    n_running = running_count()
    if n_running > 0:
        progress = dbc.Alert(
            [html.Span('⏳ '), f'{n_running} background task(s) running...'],
            color='info', className='py-1 mb-0',
        )
        poll_interval = 3000
    else:
        progress = None
        poll_interval = 30000

    return stat_cards, papers, progress, poll_interval


def _stat_card(label, value, tint, icon):
    return dbc.Col(
        dbc.Card(dbc.CardBody([
            html.Div([
                html.Span(icon, style={'fontSize': '1.4rem'}),
                html.H3(str(value), className='mb-0 ms-2'),
            ], className='d-flex align-items-center'),
            html.Span(label, className='stat-label'),
        ]), className='note-stat', style={'backgroundColor': tint}),
        xs=6, md=3,
    )


# Open/close add dialog
@callback(
    Output('add-paper-modal', 'is_open'),
    Output('add-paper-alert', 'children'),
    Input('lib-add-btn',      'n_clicks'),
    Input('add-paper-cancel', 'n_clicks'),
    State('add-paper-modal',  'is_open'),
    prevent_initial_call=True,
)
def toggle_add_modal(open_click, cancel_click, is_open):
    return not is_open, ''


# ── Batch add by arXiv ID ───────────────────────────────────────

BATCH_STATUS_META = {
    'created':   ('新建', 'success'),
    'duplicate': ('已存在', 'secondary'),
    'error':     ('失败', 'danger'),
}


def _batch_row_view(row: dict):
    label, color = BATCH_STATUS_META.get(
        row.get('status'), (row.get('status'), 'secondary')
    )
    parts = [
        dbc.Badge(label, color=color, className='me-2'),
        html.Code(row.get('arxiv_id') or '', className='me-2'),
        html.Span(row.get('message') or row.get('title') or '',
                  className='small text-muted text-break'),
    ]
    if row.get('paper_id'):
        parts.append(html.A('打开', href='/reader/{}'.format(row['paper_id']),
                            className='small ms-2'))
    return html.Div(parts, className='d-flex align-items-center py-1')


def _build_batch_progress(snapshot):
    """Render the batch job card; None when no batch has been started."""
    if not snapshot:
        return None

    rows = [_batch_row_view(row) for row in snapshot.get('results') or []]

    if snapshot.get('finished'):
        summary = '批量添加完成：新建 {} · 已存在 {} · 失败 {}'.format(
            snapshot.get('created', 0), snapshot.get('duplicate', 0),
            snapshot.get('failed', 0),
        )
        color = 'warning' if snapshot.get('failed') else 'success'
    else:
        summary = '批量添加 {}/{}'.format(snapshot.get('done', 0),
                                          snapshot.get('total', 0))
        if snapshot.get('current_id'):
            summary += ' · 当前 {}'.format(snapshot['current_id'])
        color = 'info'

    return dbc.Alert([html.Strong(summary)] + rows, color=color,
                     className='py-2 mb-0')


# Confirm add paper
@callback(
    Output('add-paper-modal',    'is_open',  allow_duplicate=True),
    Output('add-paper-alert',    'children', allow_duplicate=True),
    Output('lib-refresh-signal', 'data',     allow_duplicate=True),
    Output('lib-batch-job',      'data',     allow_duplicate=True),
    Input('add-paper-confirm',   'n_clicks'),
    State('add-paper-tabs',      'active_tab'),
    State('add-paper-id-input',  'value'),
    State('add-manual-title',    'value'),
    State('add-manual-authors',  'value'),
    State('add-manual-year',     'value'),
    State('add-manual-source',   'value'),
    State('add-manual-doi',      'value'),
    State('add-manual-arxiv',    'value'),
    State('add-batch-ids-input', 'value'),
    State('lib-refresh-signal',  'data'),
    prevent_initial_call=True,
)
def confirm_add_paper(n, active_tab, id_input, title, authors_str,
                      year, source, doi, arxiv_id, batch_ids, signal):
    if not n:
        return no_update, no_update, no_update, no_update

    from core.db import add_paper
    from core.arxiv import normalize_arxiv_id

    def err(msg):
        return (True, dbc.Alert(msg, color='danger', className='py-1'),
                no_update, no_update)

    if active_tab == 'tab-batch':
        ids, rejected = extract_arxiv_ids(batch_ids or '')
        if not ids:
            hint = '；疑似 ID 片段：{}'.format('、'.join(rejected)) if rejected else ''
            return (True,
                    dbc.Alert('没有识别到有效的 arXiv ID' + hint,
                              color='warning', className='py-2'),
                    no_update, no_update)
        started = start_batch_add(ids)
        if started.get('status') != 'started':
            return (True,
                    dbc.Alert(started.get('message') or '批量添加启动失败',
                              color='danger', className='py-2'),
                    no_update, no_update)
        return (False, '', (signal or 0) + 1,
                {'job_id': started['job_id'], 'total': started['total']})

    if active_tab == 'tab-id':
        raw = (id_input or '').strip()
        if not raw:
            return err('Please enter a DOI or arXiv ID')

        if is_doi(raw):
            # Crossref metadata, with the same guarantee the arXiv path gives:
            # a real title/venue, never a `[Fetching]` placeholder.
            result = confirm_doi_add(normalize_doi(raw))
            if result.get('status') == 'duplicate':
                return err('This DOI already exists')
            if result.get('status') != 'created':
                return err(result.get('message') or 'Failed to fetch official metadata')
        else:
            # Same write path as the discover page's 「识别并获取英文原文后写入数据库」,
            # so no `[Fetching]` placeholder is ever left behind.
            clean = normalize_arxiv_id(raw)
            if not clean:
                return err('Invalid DOI or arXiv ID')
            result = confirm_quick_add(clean, None, None)
            if result.get('status') == 'duplicate':
                return err('This arXiv ID already exists')
            if result.get('status') != 'created':
                return err(result.get('message') or 'Failed to fetch official metadata')
    else:
        if not (title or '').strip():
            return err('Title is required')
        author_list = [a.strip() for a in (authors_str or '').split(',') if a.strip()]
        clean_arxiv = normalize_arxiv_id((arxiv_id or '').strip()) if (arxiv_id or '').strip() else None
        add_paper(
            title=title.strip(),
            authors=json.dumps(author_list, ensure_ascii=False),
            year=int(year) if year else None,
            source=source.strip() if source else None,
            doi=(doi or '').strip() or None,
            arxiv_id=clean_arxiv,
            level='overview',
            status='idle',
        )

    return False, '', (signal or 0) + 1, no_update


# Batch progress polling
@callback(
    Output('lib-batch-progress', 'children'),
    Output('lib-batch-interval', 'interval'),
    Output('lib-refresh-signal', 'data', allow_duplicate=True),
    Input('lib-batch-interval',  'n_intervals'),
    Input('lib-batch-job',       'data'),
    State('lib-refresh-signal',  'data'),
    prevent_initial_call=True,
)
def poll_batch_job(_tick, job_store, signal):
    job_id = (job_store or {}).get('job_id') if isinstance(job_store, dict) else None
    if not job_id:
        return None, 30000, no_update

    snapshot = get_batch_job(job_id)
    if snapshot is None:
        return None, 30000, no_update

    # Nudge the grid alongside the job so rows appear as they land.
    interval = 30000 if snapshot.get('finished') else 1000
    return _build_batch_progress(snapshot), interval, (signal or 0) + 1


# Grid action buttons
@callback(
    Output('lib-pending-delete-id',       'data',    allow_duplicate=True),
    Output('del-modal',                   'is_open', allow_duplicate=True),
    Output('lib-pending-upgrade-id',      'data',    allow_duplicate=True),
    Output('lib-pending-upgrade-target',  'data',    allow_duplicate=True),
    Output('upgrade-modal',               'is_open', allow_duplicate=True),
    Output('lib-nav-target',              'data',    allow_duplicate=True),
    Output('lib-refresh-signal',          'data',    allow_duplicate=True),
    Input('lib-grid',                     'cellRendererData'),
    State('lib-refresh-signal',           'data'),
    prevent_initial_call=True,
)
def handle_grid_action(data, signal):
    if not data:
        return no_update, no_update, no_update, no_update, no_update, no_update, no_update

    from core.tasks import submit
    from core.downloader import fetch_paper_metadata

    action   = (data.get('value') or {}).get('action')
    paper_id = (data.get('value') or {}).get('id')

    if action == 'delete':
        return paper_id, True, no_update, no_update, no_update, no_update, no_update

    if action == 'view':
        return no_update, no_update, no_update, no_update, no_update, f'/reader/{paper_id}', no_update

    if action == 'upgrade-browse':
        return no_update, no_update, paper_id, 'browse', True, no_update, no_update

    if action == 'upgrade-deep':
        return no_update, no_update, paper_id, 'deep_read', True, no_update, no_update

    return no_update, no_update, no_update, no_update, no_update, no_update, no_update


# Upgrade modal content - dynamic title/body
@callback(
    Output('upgrade-modal-title', 'children'),
    Output('upgrade-modal-body',  'children'),
    Input('lib-pending-upgrade-target', 'data'),
    State('lib-pending-upgrade-id',     'data'),
)
def update_upgrade_modal_content(target_level, paper_id):
    if not target_level or not paper_id:
        return '', ''
    if target_level == 'browse':
        return '升级到粗读级', html.Div([
            html.P('将从此论文的 arXiv 页面下载 PDF，然后由 AI 生成：'),
            html.Ul([
                html.Li('结构化知识卡片（14 节：一句话总结/核心思想/创新点/方法概览/实验结论/可迁移思想等）'),
            ]),
            html.P('此过程需要 30-90 秒，请耐心等待。',
                   className='text-muted', style={'fontSize': '0.85rem'}),
        ])
    else:
        return '升级到精读级', html.Div([
            html.P('将把此论文标记为精读级。'),
            html.P('之后可以在精读页面逐页添加精翻和笔记。',
                   className='text-muted', style={'fontSize': '0.85rem'}),
        ])


# Confirm upgrade
@callback(
    Output('upgrade-modal',       'is_open', allow_duplicate=True),
    Output('lib-refresh-signal',  'data',    allow_duplicate=True),
    Input('upgrade-confirm',      'n_clicks'),
    Input('upgrade-cancel',       'n_clicks'),
    State('lib-pending-upgrade-id',     'data'),
    State('lib-pending-upgrade-target','data'),
    State('lib-refresh-signal',         'data'),
    prevent_initial_call=True,
)
def confirm_upgrade(confirm_n, cancel_n, paper_id, target, signal):
    triggered = ctx.triggered_id

    if triggered == 'upgrade-cancel':
        return False, no_update

    if triggered == 'upgrade-confirm' and paper_id and target:
        if target == 'browse':
            from core.tasks import submit, upgrade_to_browse
            submit(int(paper_id), upgrade_to_browse)
        elif target == 'deep_read':
            from core.db import update_paper
            import datetime
            update_paper(int(paper_id), level='deep_read', read_at=datetime.datetime.utcnow())

    return False, (signal or 0) + 1


# Clientside navigation
dash.clientside_callback(
    """
    function(target) {
        if (target) { window.location.href = target; }
        return window.dash_clientside.no_update;
    }
    """,
    Output('lib-nav-target', 'data'),
    Input('lib-nav-target',  'data'),
    prevent_initial_call=True,
)


# Confirm delete
@callback(
    Output('del-modal',           'is_open', allow_duplicate=True),
    Output('lib-refresh-signal',  'data',    allow_duplicate=True),
    Input('del-confirm',          'n_clicks'),
    Input('del-cancel',           'n_clicks'),
    State('lib-pending-delete-id','data'),
    State('lib-refresh-signal',   'data'),
    prevent_initial_call=True,
)
def confirm_delete(confirm_n, cancel_n, paper_id, signal):
    if ctx.triggered_id == 'del-confirm' and paper_id:
        delete_paper(paper_id)
        return False, (signal or 0) + 1
    return False, no_update
