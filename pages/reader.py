"""
Paper detail / reading page: PDF viewer + knowledge-card accordion in the
left tab panel, with constant metadata / abstract / tags / notes info in the
right panel. URL: /reader/<paper_id>
"""
import base64
import json
import os
import urllib.parse

import dash
from dash import html, dcc, callback, Input, Output, State, ctx, no_update, ALL
import dash_bootstrap_components as dbc

import core.db as db
from core import chat_runtime
from core.chat import drop_failed_exchanges, window_history
from core.db import (
    create_chat_session, get_chat_session, get_or_create_chat_session,
    get_paper_detail, list_chat_messages, list_chat_sessions,
    set_chat_session_context_mode, update_paper,
)
from core.downloader import save_pdf_bytes
from core.latex import normalize_math_delimiters
from core.share_generator import parse_knowledge_card
from core.tasks import browse_from_local_pdf, submit
from core.vision_translation import (
    get_translation_state, request_cancel_translation,
    split_markdown_row, start_translation_job, translation_job_active,
)

dash.register_page(__name__, path_template='/reader/<paper_id>', name='精读', order=1)
app = dash.get_app()

# ──────────────────────────── Constants ──────────────────────────

LEVEL_LABELS = {
    'overview':  '概览级',
    'browse':    '粗读级',
    'deep_read': '精读级',
}

LEVEL_COLOR = {
    'overview':  'secondary',
    'browse':    'primary',
    'deep_read': 'danger',
}


# ──────────────────────────── Layout ─────────────────────────────

def layout(paper_id=None, **kwargs):
    # **kwargs 不能删：Dash 会把查询串拆成关键字参数传给 layout
    # （`layout(**path_variables, **query_parameters, **states)`，见 dash.py 的
    # update()），少了它 `/reader/3?tab=chat&session=7` 这类深链会直接
    # TypeError: layout() got an unexpected keyword argument 'tab'。
    if paper_id is None:
        return dbc.Alert('Missing paper ID', color='danger', className='m-4')

    return html.Div([
        # ─── Top nav bar ─────────────────────────────────────────
        dbc.Row([
            dbc.Col(
                dbc.Button('← Back to Library', href='/', color='outline-secondary', size='sm'),
                width='auto',
            ),
            dbc.Col(html.Div(id='reader-title-bar'), className='ms-3 d-flex align-items-center'),
        ], className='mb-3 align-items-center'),

        # ─── Main content: left tabs + right info panel ────────────
        dbc.Row([
            # ── Left: tabs (PDF / Knowledge Card) ──────────────────
            dbc.Col([
                dbc.Tabs([
                    dbc.Tab(html.Div(id='reader-pdf-panel'),
                            label='PDF 原文', tab_id='tab-pdf'),
                    dbc.Tab(html.Div(id='reader-card-panel'),
                            label='知识卡片', tab_id='tab-card'),
                    dbc.Tab(html.Div(id='reader-share-panel'),
                            label='分享', tab_id='tab-share'),
                    dbc.Tab(_build_chat_panel(),
                            label='对话', tab_id='tab-chat'),
                    dbc.Tab(html.Div(id='reader-translation-panel'),
                            label='翻译', tab_id='tab-translation'),
                ], id='reader-tabs', active_tab='tab-pdf',
                   className='mb-2'),
            ], width=8),

            # ── Right: constant reading info panel ─────────────────
            dbc.Col([
                html.Div(id='reader-left-panel'),
            ], width=4, style={'overflowY': 'auto', 'maxHeight': 'calc(100vh - 120px)'}),
        ], className='g-3'),

        # ─── Hidden state ─────────────────────────────────────────
        dcc.Store(id='reader-paper-id', data=int(paper_id) if str(paper_id).isdigit() else None),
        dcc.Store(id='reader-refresh', data=0),
        dcc.Store(id='share-article-store', data=''),

        dcc.Location(id='reader-url'),
        dcc.Store(id='chat-session-id', data=None),
        dcc.Store(id='chat-refresh', data=0),
        dcc.Interval(id='chat-poll', interval=600, n_intervals=0, disabled=True),

        # Processing status poll (4s when tasks are running)
        dcc.Interval(id='reader-poll', interval=4000, n_intervals=0, disabled=True),

    ], className='p-3')


# ──────────────────────────── Load Paper Data ────────────────────

@callback(
    Output('reader-title-bar',  'children'),
    Output('reader-left-panel', 'children'),
    Output('reader-pdf-panel',  'children'),
    Output('reader-card-panel', 'children'),
    Output('reader-share-panel', 'children'),
    Output('reader-translation-panel', 'children'),
    Output('share-article-store', 'data'),
    Output('reader-poll',       'disabled'),
    Input('reader-paper-id',    'data'),
    Input('reader-refresh',     'data'),
    Input('reader-poll',        'n_intervals'),
)
def load_paper(paper_id, _refresh, _poll):
    if not paper_id:
        return 'Paper not found', None, None, None, None, None, '', True

    paper = get_paper_detail(paper_id)
    if not paper:
        return dbc.Alert('Paper not found', color='danger'), None, None, None, None, None, '', True

    title_bar = _build_title_bar(paper)
    left      = _build_right_panel(paper)   # 右栏常驻信息

    # Only show PDF for browse+ levels
    has_pdf = paper.get('level') in ('browse', 'deep_read') and paper.get('pdf_path')
    pdf_panel  = _build_pdf_panel(paper) if has_pdf else _build_pdf_placeholder(paper)
    card_panel = _build_knowledge_card_panel(paper)
    share_panel = _build_share_panel(paper)
    translation_panel = _build_translation_panel(paper)
    from core.share_generator import generate_wechat_article
    share_article = generate_wechat_article(paper)

    # Enable polling if the paper pipeline or AI translation job is active
    is_processing = (paper.get('status') == 'processing'
                     or translation_job_active(paper_id))

    return title_bar, left, pdf_panel, card_panel, share_panel, translation_panel, share_article, not is_processing


def _build_title_bar(p: dict):
    level      = p.get('level', 'overview')
    level_name = LEVEL_LABELS.get(level, level)
    color      = LEVEL_COLOR.get(level, 'secondary')

    title_lines = [
        html.H5(p['title'], className='mb-0 text-truncate'),
    ]
    if p.get('title_zh'):
        title_lines.append(
            html.Div(
                p['title_zh'],
                className='text-muted text-truncate',
                style={'fontSize': '0.8rem'},
            )
        )

    return html.Div([
        html.Div(title_lines, className='me-3',
                 style={'maxWidth': '55vw', 'minWidth': 0, 'overflow': 'hidden'}),
        dbc.Badge(level_name, color=color, className='me-2'),
        dbc.Badge(p.get('status', ''), color='info', className='me-2'),
        html.Span([
            html.Span(
                '★' if i <= (p['rating'] or 0) else '☆',
                id={'type': 'star', 'index': i},
                style={'cursor': 'pointer', 'fontSize': '1.2rem',
                       'color': '#FFD54F' if i <= (p['rating'] or 0) else '#D8D2C2'},
                n_clicks=0,
            )
            for i in range(1, 6)
        ]),
    ], className='d-flex align-items-center', style={'minWidth': 0})


def _build_pdf_panel(p: dict):
    """PDF 原文 tab：直接嵌入浏览器自带的 PDF 阅读器（`<iframe src="/pdf/<id>">`）。

    这里原先挂的是 assets/pdfViewer.js —— 自绘 canvas、一次一页、没有文本选择，
    而且 pdf.js 还是运行时从 cdnjs 拉的。浏览器原生阅读器自带连续滚动、文本搜索
    与选择、原生缩放和打印，也不再依赖外网 CDN。

    代价是没法再往 PDF 上叠加我们自己的标注层，所以高亮/框选 UI 随之下线
    （pdf_annotations 表数据与 /annotations REST API 都保留）。
    `/pdf/<id>` 以 application/pdf + inline 返回并支持 Range(206)，原生阅读器
    可以流式加载、跳页。
    """
    return html.Div(
        html.Iframe(
            src=f'/pdf/{p["id"]}',
            title=f'{p.get("title") or "PDF"} (PDF)',
            style={'width': '100%', 'height': '100%', 'border': 'none'},
            # 浏览器没有内置 PDF 阅读器时的兜底内容（iframe 只在无法内联显示时才暴露）
            children=html.Div([
                html.P('当前浏览器没有内置 PDF 阅读器，请下载后查看。',
                       className='text-muted'),
                html.A('⬇ 下载 PDF', href=f'/pdf/{p["id"]}?download=1',
                       className='btn btn-primary btn-sm'),
            ], style={'padding': '1rem'}),
        ),
        id='pdf-viewer',
        style={
            'width': '100%',
            'height': 'calc(100vh - 120px)',
            'overflow': 'hidden',
            'borderRadius': '8px',
            'border': '1px solid #ddd',
        },
    )


def _build_pdf_placeholder(p: dict):
    level = p.get('level', 'overview')
    if level == 'overview':
        msg = 'Overview level — upgrade to Browse to download PDF'
    else:
        msg = 'PDF not yet downloaded'
    return dbc.Card(
        dbc.CardBody([
            html.Div([
                html.P('📄', style={'fontSize': '3rem', 'textAlign': 'center'}),
                html.P(msg, className='text-muted text-center'),
            ])
        ]),
        style={'height': 'calc(100vh - 120px)', 'display': 'flex',
               'alignItems': 'center', 'justifyContent': 'center'},
    )


def _build_knowledge_card_panel(p: dict):
    level = p.get('level', 'overview')
    card  = p.get('knowledge_card', '')
    paper_id = p['id']

    # Processing state
    if p.get('status') == 'processing':
        from core.tasks import get_progress
        prog = get_progress(p['id'])
        body = dbc.Alert(
            html.Div([
                html.Span(className='spinner-border spinner-border-sm me-2'),
                f"Processing: {prog['step']} ({prog['current']}/{prog['total']})"
                if prog else 'Processing...',
            ]), color='info', className='py-2',
        )
    elif card:
        sections = parse_knowledge_card(card)
        accordion_items = [
            dbc.AccordionItem(
                dcc.Markdown(sec['body'], style={'fontSize': '0.85rem'}),
                title=f"{sec['num']}. {sec['title']}" if sec['num'] else sec['title'],
                item_id=f"kc-{sec['num'] or i}",
            )
            for i, sec in enumerate(sections)
        ]
        # 目录索引：点击展开对应手风琴项
        toc = html.Div([
            dbc.Button(sec['num'] or sec['title'][:6],
                       id={'type': 'kc-toc', 'index': sec['num'] or i},
                       color='outline-secondary', size='sm',
                       className='me-1 mb-1')
            for i, sec in enumerate(sections)
        ], className='mb-2')
        body = html.Div([
            toc,
            dbc.Accordion(accordion_items,
                          id='reader-accordion',
                          start_collapsed=True,
                          active_item='kc-1',
                          persistence=False),
        ])
    else:
        body = html.Small('尚未生成知识卡片', className='text-muted')

    can_regenerate = level in ('browse', 'deep_read') and p.get('pdf_path')
    return dbc.Card([
        dbc.CardHeader(dbc.Row([
            dbc.Col(html.Strong('知识卡片'), width='auto'),
            dbc.Col(
                dbc.Button('🔄 Regenerate',
                           id='reader-regenerate-card-btn',
                           color='outline-secondary', size='sm',
                           className='py-0 px-1'),
                width='auto', className='ms-auto',
            ) if can_regenerate else None,
        ], align='center', className='g-0')),
        dbc.CardBody(body, style={'padding': '0.75rem'}),
        html.Div(id='reader-regenerate-card-result'),
    ])


def _build_share_panel(p: dict) -> html.Div:
    """Build the WeChat share article panel."""
    from core.share_generator import generate_wechat_article

    article = generate_wechat_article(p)

    # Title generator card
    title_card = dbc.Card([
        dbc.CardHeader(html.Strong('💡 分享标题推荐')),
        dbc.CardBody([
            dbc.Button(
                '🎯 生成分享标题',
                id='share-title-btn',
                color='outline-primary',
                size='sm',
                className='mb-2',
            ),
            html.Div(id='share-title-result', className='mt-2'),
        ]),
    ], className='mb-3')

    # Copy button
    copy_btn = dbc.Button(
        '📋 复制全文',
        id='share-copy-btn',
        color='primary',
        size='sm',
        className='mb-2',
    )

    copy_result = html.Div(id='share-copy-result', className='mb-2',
                           style={'fontSize': '0.85rem'})

    if article.startswith('*'):
        # Placeholder state — no knowledge card
        return html.Div([
            title_card,
            html.Div([
                html.P(article.strip('*'), className='text-muted'),
            ]),
        ])

    return html.Div([
        title_card,
        html.Div([
            copy_btn,
            copy_result,
        ]),
        dcc.Markdown(
            article,
            style={'fontSize': '0.85rem', 'lineHeight': '1.8'},
        ),
    ])


def _is_md_table_separator(line: str) -> bool:
    """True for a Markdown table delimiter row, tolerating spaces/alignment.

    Examples: ``|---|---|``, ``| :--- | :---: | ---: |``.
    """
    import re
    s = line.strip()
    if not s.startswith('|'):
        return False
    cells = split_markdown_row(s)
    return bool(cells) and all(re.fullmatch(r':?-+:?', cell.strip()) for cell in cells)


def _render_md_table(content: str) -> html.Div:
    """Render markdown table content as Dash html.Table components.

    Splits content into markdown text (before/after table) and renders
    the table portion as an HTML table.
    """
    import re
    lines = content.split('\n')
    table_lines = []
    non_table_segments = []
    in_table = False
    current_seg = []

    for line in lines:
        if line.strip().startswith('|') and not _is_md_table_separator(line):
            if not in_table:
                in_table = True
                if current_seg:
                    non_table_segments.append('\n'.join(current_seg))
                    current_seg = []
            table_lines.append(line)
        elif _is_md_table_separator(line):
            # Separator row, skip
            continue
        else:
            if in_table:
                in_table = False
                # Parse the table
                rows = []
                for i, tl in enumerate(table_lines):
                    cells = split_markdown_row(tl)
                    if i == 0:
                        rows.append(html.Thead(html.Tr([
                            html.Th(c, style={'padding': '4px 10px', 'border': '1px solid #ddd',
                                              'background': '#f5f5f5', 'fontWeight': '600',
                                              'fontSize': '0.95rem', 'textAlign': 'left'})
                            for c in cells
                        ])))
                    else:
                        rows.append(html.Tr([
                            html.Td(c, style={'padding': '4px 10px', 'border': '1px solid #ddd',
                                              'fontSize': '0.95rem'})
                            for c in cells
                        ]))
                non_table_segments.append(
                    html.Table(rows, style={'borderCollapse': 'collapse', 'width': '100%',
                                            'marginBottom': '0.5rem'})
                )
                table_lines = []
            current_seg.append(line)

    if current_seg:
        non_table_segments.append('\n'.join(current_seg))

    # Flush remaining table if content ends with table
    if table_lines:
        rows = []
        for i, tl in enumerate(table_lines):
            cells = split_markdown_row(tl)
            if i == 0:
                rows.append(html.Thead(html.Tr([
                    html.Th(c, style={'padding': '4px 10px', 'border': '1px solid #ddd',
                                      'background': '#f5f5f5', 'fontWeight': '600',
                                      'fontSize': '0.95rem', 'textAlign': 'left'})
                    for c in cells
                ])))
            else:
                rows.append(html.Tr([
                    html.Td(c, style={'padding': '4px 10px', 'border': '1px solid #ddd',
                                      'fontSize': '0.95rem'})
                    for c in cells
                ]))
        non_table_segments.append(
            html.Table(rows, style={'borderCollapse': 'collapse', 'width': '100%',
                                    'marginBottom': '0.5rem'})
        )

    # Render all segments
    children = []
    for seg in non_table_segments:
        if isinstance(seg, str) and seg.strip():
            children.append(
                html.Div(
                    dcc.Markdown(seg, mathjax=True,
                                 style={'fontSize': '1.05rem', 'lineHeight': '1.8'}),
                    className='mb-2',
                )
            )
        elif isinstance(seg, html.Table):
            children.append(html.Div(seg, className='mb-2'))

    return html.Div(children, className='mb-3')


_TRANSLATION_TAG_COLORS = {
    '原文': ('#1a73e8', '#e8f0fe'),
    '翻译': ('#34a853', '#e6f4ea'),
    '图注': ('#9c27b0', '#f3e5f5'),
    '表格': ('#e65100', '#fff3e0'),
    '公式': ('#00695c', '#e0f2f1'),
}
_AI_BLOCK_TAG = {
    'paragraph': '原文',
    'formula': '公式',
    'figure_caption': '图注',
    'table': '表格',
}
_AI_JOB_BADGE = {
    'pending': ('排队中', 'info'),
    'running': ('翻译中', 'info'),
    'cancelling': ('正在取消', 'warning'),
    'done': ('已完成', 'success'),
    'partial': ('部分完成', 'warning'),
    'error': ('失败', 'danger'),
    'cancelled': ('已取消', 'secondary'),
    'interrupted': ('已中断', 'warning'),
}


def _translation_tag_chip(label: str):
    color, bg = _TRANSLATION_TAG_COLORS.get(label, ('#555', '#eee'))
    return html.Div(
        html.Span(
            f'[{label}]',
            style={
                'fontWeight': '600', 'fontSize': '0.85rem',
                'color': color, 'background': bg,
                'padding': '2px 10px', 'borderRadius': '4px',
                'display': 'inline-block', 'marginBottom': '4px',
            },
        ),
        className='mb-1',
    )


def _render_ai_translation_markdown(content: str):
    """Render a stored block body; Chinese translation is always its own block."""
    content = normalize_math_delimiters(content or '')
    if not content.strip():
        return html.Small('（空）', className='text-muted')
    if '|' in content and '---' in content:
        return _render_md_table(content)
    return html.Div(
        dcc.Markdown(
            content, mathjax=True,
            style={'fontSize': '1rem', 'lineHeight': '1.8'},
        ),
        className='mb-3',
    )


def _render_ai_translation_block(block: dict):
    """One ordered bilingual block. Original figure appears above its caption."""
    kind = block.get('type') or 'paragraph'
    children = []
    image_url = block.get('image_url')
    if image_url:
        alt = (block.get('original') or 'Original figure')[:120]
        children.append(html.Div(
            html.Img(src=image_url, alt=alt, className='translation-figure-img'),
            className='translation-figure mb-2',
        ))
    children.append(_translation_tag_chip(_AI_BLOCK_TAG.get(kind, '原文')))
    children.append(_render_ai_translation_markdown(block.get('original') or ''))
    children.append(_translation_tag_chip('翻译'))
    children.append(_render_ai_translation_markdown(block.get('translation') or ''))
    return html.Div(children, className='translation-block')


def _render_ai_translation_pages(pages: list):
    rendered = []
    for page in pages:
        n = page.get('page_number')
        status = page.get('status') or 'pending'
        header = [html.Strong(f'第 {n} 页', className='me-2')]
        if status == 'done':
            header.append(dbc.Badge('已完成', color='success'))
            tokens = (page.get('prompt_tokens') or 0) + (page.get('completion_tokens') or 0)
            meta = f'{tokens:,} tokens'
            if page.get('elapsed_ms'):
                meta += f' · {page["elapsed_ms"] / 1000:.1f} s'
            header.append(html.Small(meta, className='text-muted ms-2',
                                     style={'fontSize': '0.74rem'}))
        elif status == 'processing':
            header.append(html.Span(className='spinner-border spinner-border-sm text-primary me-1'))
            header.append(dbc.Badge('翻译中', color='info'))
        elif status == 'error':
            header.append(dbc.Badge('失败', color='danger'))
            header.append(html.Div(
                dbc.Button(
                    '重试本页',
                    id={'type': 'translation-page-retry', 'page': n},
                    color='outline-danger', size='sm', className='py-0 px-2',
                ),
                className='ms-auto',
            ))
        else:
            header.append(dbc.Badge('待翻译', color='secondary'))
        body = []
        if status == 'done':
            blocks = page.get('blocks') or []
            if blocks:
                for block in blocks:
                    body.append(_render_ai_translation_block(block))
            else:
                body.append(html.Small('（本页内容为空，或已并入上一页的跨页段落）',
                                      className='text-muted'))
        elif status == 'error':
            body.append(dbc.Alert(
                page.get('error_msg') or '本页翻译失败',
                color='danger', className='py-1 px-2 mb-0',
                style={'fontSize': '0.8rem'},
            ))
        elif status == 'processing':
            body.append(html.Small('正在调用 DeepSeek 视觉逐页精翻…', className='text-muted'))
        else:
            body.append(html.Small('等待翻译', className='text-muted'))
        rendered.append(html.Div([
            html.Div(header, className='translation-page-header d-flex align-items-center mb-2'),
            html.Div(body, className='translation-page-body'),
        ], className='translation-page'))
    return rendered


def _build_ai_translation_panel(p: dict):
    """AI vision translation card: start / progress / cancel / resume / pages."""
    pid = int(p['id'])
    state = get_translation_state(pid)
    brand = [
        html.Strong('✨ AI 逐页精翻'),
        dbc.Badge('DeepSeek 视觉', color='primary', pill=True, className='ms-2'),
    ]
    if state is None:
        header = html.Div(brand, className='d-flex align-items-center w-100')
        body = dbc.CardBody([
            html.P(
                '把 PDF 按页渲染成图片交给 DeepSeek：按真实版面逐段精翻，保留 LaTeX 公式与 '
                'Markdown 表格，并把原 PDF 的插图按图注位置插回译文。',
                className='mb-2', style={'fontSize': '0.86rem'},
            ),
            html.Small(
                '一页一请求、自动关闭思考、失败自动校验重试；实测约 8 秒/页、约 $0.0015/页（非高峰）。'
                '任务在后台运行，进度会自动刷新。',
                className='text-muted d-block mb-2', style={'fontSize': '0.76rem'},
            ),
            dbc.Button('✨ 开始 AI 逐页精翻', id='translation-start-btn',
                       color='primary', size='sm'),
            html.Div(id='translation-action-result', className='mt-2'),
        ])
        return dbc.Card(
            [dbc.CardHeader(header), body],
            className='mb-3', id='translation-ai-card',
        )

    status = state.get('status') or 'pending'
    badge_label, badge_color = _AI_JOB_BADGE.get(status, (status, 'secondary'))
    pages = state.get('pages') or []
    total = state.get('total_pages') or 0
    done = state.get('completed_pages') or 0
    failed = state.get('failed_pages') or 0
    header = html.Div(
        brand + [dbc.Badge(badge_label, color=badge_color, className='ms-auto')],
        className='d-flex align-items-center w-100',
    )
    body = []
    controls = []
    if state.get('is_active'):
        if status == 'cancelling':
            body.append(dbc.Alert(
                state.get('error_msg') or '正在取消，等待当前页返回后停止…',
                color='warning', className='py-2', style={'fontSize': '0.84rem'},
            ))
        else:
            body.append(dbc.Progress(
                value=done, max=max(total, 1), striped=True, animated=True,
                color='info', className='mb-2',
            ))
            if status == 'pending':
                text = '任务已排队，等待后台线程启动…'
            else:
                text = f'正在逐页精翻：已完成 {done}/{total} 页'
                if failed:
                    text += f'，{failed} 页失败（稍后可重试）'
                if state.get('current_page'):
                    text += f'，当前第 {state["current_page"]} 页'
            body.append(html.Div([
                html.Span(className='spinner-border spinner-border-sm me-2'),
                text,
            ], className='d-flex align-items-center mb-2', style={'fontSize': '0.86rem'}))
        controls.append(dbc.Button(
            '取消翻译', id='translation-cancel-btn', color='outline-danger',
            size='sm', className='me-2 mb-1', disabled=(status == 'cancelling'),
        ))
    else:
        if status == 'done':
            body.append(dbc.Alert(
                f'✅ AI 逐页精翻完成：共 {total} 页，译文与原图已保存。',
                color='success', className='py-2', style={'fontSize': '0.84rem'},
            ))
        elif status == 'cancelled':
            body.append(dbc.Alert(
                state.get('error_msg') or f'已取消，已完成 {done}/{total} 页。',
                color='secondary', className='py-2', style={'fontSize': '0.84rem'},
            ))
        elif status in ('partial', 'interrupted'):
            body.append(dbc.Alert(
                '⚠️ ' + (state.get('error_msg') or f'已完成 {done}/{total} 页，{failed} 页失败。'),
                color='warning', className='py-2', style={'fontSize': '0.84rem'},
            ))
        else:
            body.append(dbc.Alert(
                '❌ ' + (state.get('error_msg') or '翻译失败'),
                color='danger', className='py-2', style={'fontSize': '0.84rem'},
            ))
        if done < total:
            label = '▶ 继续翻译未完成页' if done else '▶ 重试翻译'
            controls.append(dbc.Button(
                label, id='translation-resume-btn', color='primary',
                size='sm', className='me-2 mb-1',
            ))
        controls.append(dbc.Button(
            '重新翻译全部', id='translation-restart-btn', color='outline-danger',
            size='sm', className='me-2 mb-1',
        ))
    body.append(html.Div(id='translation-action-result'))
    if controls:
        body.append(html.Div(controls, className='mt-2'))
    if state.get('prompt_tokens') or state.get('completion_tokens'):
        calls = sum(int(pg.get('api_calls') or 0) for pg in pages)
        body.append(html.Small(
            f'累计用量：输入 {state.get("prompt_tokens", 0):,} tokens · '
            f'输出 {state.get("completion_tokens", 0):,} tokens'
            f'（其中思考 {state.get("reasoning_tokens", 0):,}）· API 调用 {calls} 次',
            className='text-muted d-block mt-1', style={'fontSize': '0.74rem'},
        ))
    if pages:
        body.append(html.Div(
            _render_ai_translation_pages(pages),
            className='translation-content ai-translation-pages mt-3',
            style={'maxHeight': 'calc(100vh - 310px)', 'overflowY': 'auto'},
        ))
    return dbc.Card(
        [dbc.CardHeader(header), dbc.CardBody(body)],
        className='mb-3', id='translation-ai-card',
    )


def _build_translation_panel(p: dict) -> html.Div:
    """Translation tab: AI vision translation first, manual Doubao flow kept as fallback."""
    if p.get('level') != 'deep_read':
        return _build_manual_translation_section(p)
    ai_panel = _build_ai_translation_panel(p)
    state = get_translation_state(int(p['id']))
    existing = bool((p.get('translation_text') or '').strip())
    manual = _build_manual_translation_section(p)
    if state is not None:
        manual_block = dbc.Accordion(
            [dbc.AccordionItem(
                manual,
                title='📖 手动翻译（豆包）/ 粘贴导入已有译文',
                item_id='manual-translation',
            )],
            start_collapsed=True, flush=True, className='mb-3',
        )
    elif existing:
        manual_block = html.Div([
            html.Hr(className='my-3'),
            html.H6('📖 手动保存的翻译（豆包）', className='mb-2'),
            manual,
        ])
    else:
        manual_block = html.Div([html.Hr(className='my-3'), manual])
    return html.Div([ai_panel, manual_block])


def _build_manual_translation_section(p: dict) -> html.Div:
    """Legacy manual Doubao paste/display flow, kept intact as fallback/import."""
    if p.get('level') != 'deep_read':
        return dbc.Card(
            dbc.CardBody([
                html.P('仅精读级论文支持翻译功能。', className='text-muted text-center mb-2'),
                dbc.Button('升级到精读级', id='reader-upgrade-btn',
                           color='danger', size='sm'),
            ], className='text-center py-5'),
            className='mb-3',
        )

    existing = p.get('translation_text') or ''

    if existing:
        # 反斜杠定界符 → dcc.Markdown(mathjax=True) 能识别的 $ / $$。
        # 用共享的 normalizer 而不是无脑 replace，避免改坏代码块里的方括号。
        existing = normalize_math_delimiters(existing)

        # Split into segments: tag lines vs markdown content blocks
        lines = existing.split('\n')
        segments = []
        current_md = []

        def flush_md():
            if current_md:
                text = '\n'.join(current_md).strip()
                if text:
                    segments.append(('md', text))
                current_md.clear()

        for line in lines:
            stripped = line.strip()
            if stripped in ('[原文段落]', '[中文翻译]', '[原文图注]', '[原文表格]', '[原文公式]'):
                flush_md()
                tag_type = {'[原文段落]': '原文', '[中文翻译]': '翻译', '[原文图注]': '图注',
                            '[原文表格]': '表格', '[原文公式]': '公式'}[stripped]
                segments.append(('tag', tag_type))
            else:
                current_md.append(line)

        flush_md()

        # Render segments
        rendered = []
        for seg_type, content in segments:
            if seg_type == 'tag':
                color = {'原文': '#1a73e8', '翻译': '#34a853', '图注': '#9c27b0', '表格': '#e65100', '公式': '#00695c'}[content]
                bg = {'原文': '#e8f0fe', '翻译': '#e6f4ea', '图注': '#f3e5f5', '表格': '#fff3e0', '公式': '#e0f2f1'}[content]
                rendered.append(html.Div(
                    html.Span(f'[{content}]', style={
                        'fontWeight': '600', 'fontSize': '0.85rem',
                        'color': color, 'background': bg,
                        'padding': '2px 10px', 'borderRadius': '4px',
                        'display': 'inline-block', 'marginBottom': '4px',
                    }),
                    className='mb-1',
                ))
            else:
                # Check if content contains markdown tables
                if '|' in content and '---' in content:
                    rendered.append(_render_md_table(content))
                else:
                    rendered.append(html.Div(
                        dcc.Markdown(
                            content,
                            mathjax=True,
                            style={'fontSize': '1rem', 'lineHeight': '1.8'},
                        ),
                        className='mb-3',
                    ))

        return html.Div([
            html.Div([
                dbc.Button('🔄 重新翻译', id='retranslate-btn',
                           color='outline-secondary', size='sm', className='me-2'),
                html.Small('已保存的翻译', className='text-muted'),
            ], className='mb-3'),
            html.Div(rendered, className='translation-content', style={'maxHeight': 'calc(100vh - 180px)', 'overflowY': 'auto'}),
        ])

    # No translation yet — show paste area
    TRANSLATION_PROMPT = (
        '你是一名专业的学术论文翻译助手。 请帮我 逐段翻译给定的 PDF 论文，并严格按照以下要求输出：\n'
        '逐段翻译：\n'
        '每一段先给出英文原文，再给出中文翻译。\n'
        '保持段落对应，方便对照阅读。\n'
        '公式处理：\n'
        '对论文中的公式，保持 LaTeX 原始格式\n'
        '翻译时不要改动公式本身，只在公式周围的解释性文字部分翻译。\n'
        '图片 / 图表处理：\n'
        '当遇到图片或图表时，先保留原文标题 / 说明（caption），再给出中文翻译。\n'
        '如果有图号（如 "Figure 1"），请保留。\n'
        '输出格式：\n'
        '使用如下结构：\n'
        '[原文段落]\n'
        '[中文翻译]\n'
        '[原文公式 / 图注]\n'
        '[中文翻译]'
    )

    return html.Div([
        dcc.Store(id='translation-prompt-store', data=TRANSLATION_PROMPT),
        html.H5('📖 豆包翻译', className='mb-3'),
        html.P('流程：', className='text-muted', style={'fontSize': '0.85rem'}),
        html.Ol([
            html.Li('在左侧「PDF 原文」tab 查看论文，或点击右侧「⬇ 下载 PDF」'),
            html.Li(['上传 PDF 到豆包，', html.Span('先点击下方复制 prompt', className='fw-bold'), '，粘贴到豆包后获取翻译']),
            html.Li('将豆包返回的完整结果粘贴到下方，点击保存'),
        ], style={'fontSize': '0.85rem', 'lineHeight': '1.8'}),
        html.Div([
            dbc.Button('📋 复制 prompt', id='copy-prompt-btn',
                       color='outline-secondary', size='sm', className='mb-2'),
            html.Span(id='copy-prompt-result', style={'fontSize': '0.8rem', 'marginLeft': '0.5rem'}),
        ]),
        dbc.Textarea(id='translation-input', rows=20,
                     style={'fontSize': '0.9rem', 'fontFamily': 'monospace',
                            'lineHeight': '1.6'},
                     placeholder='在此粘贴豆包返回的翻译结果...'),
        dbc.Button('💾 保存翻译', id='save-translation-btn',
                   color='primary', size='sm', className='mt-2'),
        html.Div(id='translation-save-result', className='mt-2'),
    ])


def _build_right_panel(p: dict):
    level = p.get('level', 'overview')

    cards = []

    # ── Metadata card (all levels) ────────────────────────────
    cards.append(_build_metadata_card(p))

    # ── Abstract card (all levels) ────────────────────────────
    cards.append(_build_abstract_card(p))

    # ── Tags card (all levels) ────────────────────────────────
    cards.append(_build_tags_card(p))

    # ── Upgrade button (if not deep_read) ─────────────────────
    if level != 'deep_read':
        cards.append(_build_upgrade_button(p))

    return html.Div(cards)


# ──────────────────────────── Card Builders ───────────────────────

def _build_metadata_card(p: dict):
    upgrade_btn = ''
    level = p.get('level', 'overview')
    if level == 'overview':
        upgrade_btn = dbc.Button(
            'Upgrade to Browse →', id='reader-upgrade-btn',
            color='primary', size='sm', className='mt-2',
        )
    elif level == 'browse':
        upgrade_btn = dbc.Button(
            'Upgrade to Deep Read →', id='reader-upgrade-btn',
            color='danger', size='sm', className='mt-2',
        )

    return dbc.Card([
        dbc.CardHeader(html.Strong('Paper Info')),
        dbc.CardBody([
            _meta_row('Authors', p['authors'] or '—'),
            _meta_row('Year', str(p['year']) if p['year'] else '—'),
            _meta_row('Source', p['source'] or '—'),
            _meta_row('DOI',
                html.A(p['doi'], href=f"https://doi.org/{p['doi']}",
                       target='_blank', style={'fontSize': '0.8rem'})
                if p['doi'] else '—'
            ),
            _meta_row('arXiv',
                html.A(p['arxiv_id'], href=f"https://arxiv.org/abs/{p['arxiv_id']}",
                       target='_blank', style={'fontSize': '0.8rem'})
                if p['arxiv_id'] else '—'
            ),
            _meta_row('Added', p['created_at'] or '—'),
            # Download PDF button for browse+ levels
            (html.Div([
                html.Hr(style={'margin': '0.5rem 0'}),
                html.A(
                    '⬇ 下载 PDF',
                    href=f'/pdf/{p["id"]}?download=1',
                    className='btn btn-outline-secondary btn-sm w-100',
                    style={'textDecoration': 'none'},
                ),
            ]) if p.get('level') in ('browse', 'deep_read') and p.get('pdf_path') else ''),
            # Doubao translation link
            (html.Div([
                html.Hr(style={'margin': '0.5rem 0'}),
                html.Div([
                    html.Small('豆包翻译链接', style={'fontWeight': '600', 'fontSize': '0.8rem'}),
                    dbc.Input(id='doubao-url-input', type='text',
                              value=p.get('doubao_url') or '',
                              placeholder='https://www.doubao.com/thread/...',
                              size='sm', className='mb-1 mt-1',
                              style={'fontSize': '0.8rem'}),
                    html.Div([
                        dbc.Button('💾 保存', id='save-doubao-url-btn',
                                   color='outline-secondary', size='sm',
                                   className='py-0 px-2', style={'fontSize': '0.8rem'}),
                        html.Span(id='doubao-url-result', style={'fontSize': '0.78rem', 'marginLeft': '0.5rem'}),
                    ]),
                    (html.Div([
                        html.A('🔗 打开豆包翻译', href=p['doubao_url'],
                               target='_blank', className='btn btn-outline-primary btn-sm w-100 mt-1',
                               style={'textDecoration': 'none', 'fontSize': '0.8rem'}),
                    ]) if p.get('doubao_url') else ''),
                ]),
            ]) if p.get('level') == 'deep_read' else ''),
        ]),
    ], className='mb-3')


def _build_abstract_card(p: dict):
    return dbc.Card([
        dbc.CardHeader(
            dbc.Tabs([
                dbc.Tab(label='Abstract (EN)', tab_id='tab-en'),
                dbc.Tab(label='Abstract (ZH)', tab_id='tab-zh'),
            ], id='abstract-tabs', active_tab='tab-en',
               style={'fontSize': '0.85rem'})
        ),
        dbc.CardBody(
            html.Div(id='abstract-content', style={
                'fontSize': '0.85rem', 'lineHeight': '1.6',
                'maxHeight': '200px', 'overflowY': 'auto',
            }),
            style={'padding': '0.75rem'},
        ),
    ], className='mb-3')


def _build_tags_card(p: dict):
    return dbc.Card([
        dbc.CardHeader(html.Strong('Tags')),
        dbc.CardBody([
            html.Div(id='reader-tags-display', className='mb-2'),
            dbc.InputGroup([
                dbc.Input(id='reader-tag-input', placeholder='New tag...',
                          type='text', size='sm'),
                dbc.Button('Add', id='reader-tag-add-btn',
                           color='outline-primary', size='sm'),
            ], size='sm'),
        ]),
    ], className='mb-3')


def _render_chat_message(m: dict):
    """单条气泡。status=streaming 时用内存 partial 顶替内容。"""
    is_user = m.get('role') == 'user'
    content = m.get('content') or ''
    if m.get('status') == 'streaming':
        content = chat_runtime.get_partial(m['id']) or content

    if m.get('status') == 'error':
        footer = html.Small(f"生成失败：{m.get('error_msg') or '未知错误'}",
                            className='text-danger d-block')
    elif m.get('status') == 'interrupted':
        footer = html.Small('（回复被中断）', className='text-muted d-block')
    else:
        footer = None

    if not is_user and not content.strip():
        # 还在生成的空占位可以显示「…」；已经结束却内容为空必须说清楚，否则用户
        # 只看到一个「…」，会以为只是没显示出来（见空回复 bug）。
        content = '…' if m.get('status') == 'streaming' else '（模型没有返回内容）'

    body = (html.Div(content, style={'whiteSpace': 'pre-wrap'}) if is_user
            else dcc.Markdown(normalize_math_delimiters(content), mathjax=True))

    return html.Div([
        html.Div('我' if is_user else 'AI', className='fw-bold',
                 style={'fontSize': '0.75rem', 'color': 'var(--ink-faint)'}),
        html.Div(body, style={
            'background': 'var(--bs-primary-bg-subtle)' if is_user else 'var(--paper)',
            'border': '1px solid var(--line)', 'borderRadius': 'var(--radius)',
            'padding': '0.5rem 0.6rem', 'fontSize': '0.85rem',
        }),
        footer,
    ], className='mb-2', style={'textAlign': 'right'} if is_user else {})


def _render_chat_history(messages: list) -> list:
    if not messages:
        return [html.Small('还没有对话。输入问题并发送就会开始一个新会话。',
                           className='text-muted', style={'fontSize': '0.8rem'})]
    return [_render_chat_message(m) for m in messages]


def _build_chat_panel():
    """对话 tab 的**静态外壳**，在 layout() 里直接挂载。

    关键：它绝不能由 load_paper 重新输出。load_paper 会在每次轮询与每一种
    reader-refresh（打标签、存笔记、评分、上传……）时重跑；重建面板会丢掉面板内
    所有由回调写入的 prop —— 其中 chat-question-input.value 没有第二个所有者
    （send_chat_message 是 prevent_initial_call=True，且它的一个输出在被替换的块内
    会被客户端的 input 过滤掉），于是用户正在输入的问题会被读成空。
    选项 / 选中值 / 消息一律由 render_chat 独占。
    """
    options: list = []

    return dbc.Card([
        dbc.CardHeader(dbc.Row([
            dbc.Col(html.Strong('💬 对话'), width='auto'),
            dbc.Col(dbc.Button('＋ 新建会话', id='chat-new-session-btn',
                               color='outline-secondary', size='sm',
                               className='py-0 px-1'),
                    width='auto', className='ms-auto'),
        ], align='center', className='g-0')),
        dbc.CardBody([
            dbc.Row([
                dbc.Col(dcc.Dropdown(id='chat-session-select', options=options,
                                     value=None, clearable=False,
                                     placeholder='选择或新建会话',
                                     style={'fontSize': '0.85rem'}), width=8),
                dbc.Col(dcc.RadioItems(
                    id='chat-context-mode',
                    options=[{'label': ' 知识卡片', 'value': 'card'},
                             {'label': ' 附带全文', 'value': 'full_text'}],
                    value='card', style={'fontSize': '0.8rem'}), width=4),
            ], className='g-2 mb-2'),
            html.Div(_render_chat_history([]), id='chat-messages',
                     style={'maxHeight': 'calc(100vh - 400px)', 'overflowY': 'auto'}),
            html.Div(id='chat-status', className='mb-1'),
            dbc.Textarea(id='chat-question-input', rows=2,
                         placeholder='就这篇论文继续追问，例如：那它的局限呢？',
                         style={'fontSize': '0.85rem'}, className='mb-2'),
            html.Div([
                dbc.Button('发送', id='chat-send-btn', color='primary', size='sm'),
                html.Span(id='chat-send-result',
                          style={'fontSize': '0.8rem', 'marginLeft': '0.5rem'}),
            ]),
        ], style={'padding': '0.75rem'}),
    ])


def _has_usable_pdf(p: dict) -> bool:
    """True when a PDF is recorded *and* still present on disk."""
    path = p.get('pdf_path')
    return bool(path) and os.path.exists(path)


def _build_upload_block(p: dict):
    """Offer a manual upload whenever there is no usable local PDF.

    This is the escape hatch for paywalled papers (ACM / Elsevier DOIs) that
    have no open-access PDF the app can download.
    """
    if _has_usable_pdf(p):
        return ''

    return html.Div([
        html.Hr(style={'margin': '0.75rem 0 0.5rem 0'}),
        html.Small('找不到开放获取 PDF？上传本地文件，自动生成知识卡片',
                   style={'fontWeight': '600', 'fontSize': '0.8rem'}),
        dcc.Upload(
            id='reader-pdf-upload',
            children=html.Div('拖拽 PDF 到此处，或点击选择（≤100MB）'),
            style={
                'width': '100%', 'height': '60px', 'lineHeight': '60px',
                'borderWidth': '1px', 'borderStyle': 'dashed',
                'borderRadius': '6px', 'textAlign': 'center',
                'margin': '0.4rem 0', 'fontSize': '0.8rem',
                'cursor': 'pointer',
            },
            multiple=False,
        ),
        html.Div(id='reader-upload-result', style={'fontSize': '0.8rem'}),
    ])


def _build_upgrade_button(p: dict):
    level = p.get('level', 'overview')
    if level == 'overview':
        label = '⬆ Upgrade to Browse Level (download PDF + AI extraction)'
        color = 'primary'
    else:
        label = '⬆ Upgrade to Deep Read Level'
        color = 'danger'

    return dbc.Card([
        dbc.CardBody([
            dbc.Button(label, id='reader-upgrade-btn', color=color, size='sm',
                       className='w-100'),
            html.Div(id='reader-upgrade-result', className='mt-2'),
            _build_upload_block(p),
        ]),
    ], className='mb-3')


def _meta_row(label, value):
    return dbc.Row([
        dbc.Col(html.Small(label, className='text-muted fw-bold'), width=4),
        dbc.Col(html.Small(value, style={'wordBreak': 'break-all'}), width=8),
    ], className='mb-1')


# ──────────────────────────── Callbacks ──────────────────────────

# Abstract tab switching
@callback(
    Output('abstract-content', 'children'),
    Input('abstract-tabs',     'active_tab'),
    Input('reader-paper-id',   'data'),
    Input('reader-refresh',    'data'),
)
def switch_abstract(tab, paper_id, _refresh):
    if not paper_id:
        return ''
    paper = get_paper_detail(paper_id)
    if not paper:
        return ''
    if tab == 'tab-en':
        text = paper.get('abstract') or '(No abstract)'
        return html.P(text, style={'whiteSpace': 'pre-wrap'})
    else:
        zh = paper.get('abstract_zh')
        if zh:
            return html.P(zh, style={'whiteSpace': 'pre-wrap'})
        return html.P('No Chinese abstract available.', className='text-muted')


# Star rating
@callback(
    Output('reader-refresh', 'data', allow_duplicate=True),
    Input({'type': 'star', 'index': ALL}, 'n_clicks'),
    State('reader-paper-id', 'data'),
    State('reader-refresh',  'data'),
    prevent_initial_call=True,
)
def on_rating_click(n_clicks_list, paper_id, refresh):
    if not paper_id or not any(n_clicks_list):
        return no_update
    triggered = ctx.triggered_id
    if not triggered:
        return no_update
    rating = triggered['index']
    update_paper(paper_id, rating=rating)
    return (refresh or 0) + 1


# Tags display
@callback(
    Output('reader-tags-display', 'children'),
    Input('reader-paper-id', 'data'),
    Input('reader-refresh',  'data'),
)
def show_tags(paper_id, _refresh):
    if not paper_id:
        return []
    paper = get_paper_detail(paper_id)
    if not paper:
        return []
    tags = paper.get('tags', [])
    if not tags:
        return html.Small('No tags', className='text-muted')
    return html.Div([
        html.Span([
            tag, ' ',
            html.Span('×', id={'type': 'tag-del', 'index': tag},
                      className='note-tag-x', n_clicks=0),
        ], className='note-tag me-1 mb-1')
        for tag in tags
    ])


# Add tag
@callback(
    Output('reader-refresh',   'data',  allow_duplicate=True),
    Output('reader-tag-input', 'value'),
    Input('reader-tag-add-btn', 'n_clicks'),
    Input('reader-tag-input',   'n_submit'),
    State('reader-tag-input',   'value'),
    State('reader-paper-id',    'data'),
    State('reader-refresh',     'data'),
    prevent_initial_call=True,
)
def add_tag(n, n_sub, tag_value, paper_id, refresh):
    tag = (tag_value or '').strip()
    if not tag or not paper_id:
        return no_update, no_update
    with db.Session() as s:
        paper = s.query(db.Paper).get(paper_id)
        if not paper:
            return no_update, no_update
        tags = paper.get_tags()
        if tag not in tags:
            tags.append(tag)
            paper.set_tags(tags)
            s.commit()
    return (refresh or 0) + 1, ''


# Delete tag
@callback(
    Output('reader-refresh', 'data', allow_duplicate=True),
    Input({'type': 'tag-del', 'index': ALL}, 'n_clicks'),
    State('reader-paper-id', 'data'),
    State('reader-refresh',  'data'),
    prevent_initial_call=True,
)
def del_tag(n_clicks_list, paper_id, refresh):
    if not paper_id or not any(n_clicks_list):
        return no_update
    triggered = ctx.triggered_id
    if not triggered:
        return no_update
    tag_to_del = triggered['index']
    with db.Session() as s:
        paper = s.query(db.Paper).get(paper_id)
        if not paper:
            return no_update
        tags = [t for t in paper.get_tags() if t != tag_to_del]
        paper.set_tags(tags)
        s.commit()
    return (refresh or 0) + 1


# Upgrade button (reader page)
@callback(
    Output('reader-refresh',       'data',    allow_duplicate=True),
    Output('reader-upgrade-result','children'),
    Input('reader-upgrade-btn',    'n_clicks'),
    State('reader-paper-id',       'data'),
    State('reader-refresh',        'data'),
    prevent_initial_call=True,
)
def trigger_upgrade_from_reader(n, paper_id, refresh):
    if not n or not paper_id:
        return no_update, no_update

    paper = get_paper_detail(paper_id)
    if not paper:
        return no_update, no_update

    level = paper.get('level', 'overview')
    pid   = int(paper_id)

    if level == 'overview':
        from core.tasks import submit, upgrade_to_browse
        submit(pid, upgrade_to_browse)
        return (refresh or 0) + 1, dbc.Alert(
            'Browse upgrade started — AI extraction in progress...',
            color='info', className='py-1 mt-1', style={'fontSize': '0.8rem'}
        )
    elif level == 'browse':
        from core.db import update_paper
        import datetime
        update_paper(pid, level='deep_read', read_at=datetime.datetime.utcnow())
        return (refresh or 0) + 1, dbc.Alert(
            'Upgraded to Deep Read level.',
            color='success', className='py-1 mt-1', style={'fontSize': '0.8rem'}
        )

    return no_update, no_update


# ── Manual PDF upload (paywalled papers with no open-access PDF) ──

def _decode_upload(contents: str) -> bytes:
    """dcc.Upload hands callbacks a ``data:<type>;base64,<payload>`` string."""
    if not contents or ',' not in contents:
        raise ValueError('上传内容为空')
    header, _, payload = contents.partition(',')
    if 'base64' not in header:
        raise ValueError('上传内容不是 base64 编码')
    return base64.b64decode(payload, validate=True)


def _apply_pdf_upload(paper_id, contents, filename, refresh=None):
    """Save an uploaded PDF and run the browse pipeline on it.

    Returns ``(alert, next_refresh)``; ``next_refresh`` is ``None`` when nothing
    was accepted, which the callback maps to ``no_update``.
    """
    if not paper_id:
        return dbc.Alert('缺少论文 ID', color='danger', className='py-1'), None

    if not str(filename or '').lower().endswith('.pdf'):
        return dbc.Alert('只支持 PDF 文件', color='warning', className='py-1'), None

    try:
        path = save_pdf_bytes(int(paper_id), _decode_upload(contents))
    except Exception as exc:
        return (dbc.Alert('上传失败：{}'.format(exc), color='danger',
                          className='py-1'), None)

    update_paper(int(paper_id), pdf_path=path)
    submit(int(paper_id), browse_from_local_pdf)
    return (dbc.Alert('PDF 已保存，正在生成知识卡片…', color='success',
                      className='py-1'), (refresh or 0) + 1)


@callback(
    Output('reader-refresh',       'data',    allow_duplicate=True),
    Output('reader-upload-result', 'children'),
    Input('reader-pdf-upload',     'contents'),
    State('reader-pdf-upload',     'filename'),
    State('reader-paper-id',       'data'),
    State('reader-refresh',        'data'),
    prevent_initial_call=True,
)
def handle_pdf_upload(contents, filename, paper_id, refresh):
    alert, next_refresh = _apply_pdf_upload(paper_id, contents, filename, refresh)
    return (no_update if next_refresh is None else next_refresh), alert


# Regenerate knowledge card
@callback(
    Output('reader-refresh',             'data', allow_duplicate=True),
    Output('reader-regenerate-card-result', 'children'),
    Input('reader-regenerate-card-btn',  'n_clicks'),
    State('reader-paper-id',             'data'),
    State('reader-refresh',              'data'),
    prevent_initial_call=True,
)
def regenerate_card(n, paper_id, refresh):
    if not n or not paper_id:
        return no_update, no_update
    from core.tasks import submit
    from core.extractor import regenerate_knowledge_card_for_paper
    submit(int(paper_id), regenerate_knowledge_card_for_paper)
    return (refresh or 0) + 1, dbc.Alert(
        '🔄 Regenerating knowledge card...',
        color='info', duration=2000, className='py-0 px-2',
        style={'fontSize': '0.8rem'},
    )


# TOC → accordion: clicking a TOC button opens the matching accordion item
@callback(
    Output('reader-accordion', 'active_item'),
    Input({'type': 'kc-toc', 'index': ALL}, 'n_clicks'),
    prevent_initial_call=True,
)
def kc_toc_select(n_clicks_list):
    if not any(n_clicks_list):
        return no_update
    triggered = ctx.triggered_id
    if not triggered:
        return no_update
    return f"kc-{triggered['index']}"


# ──────────────────────────── Translation ────────────────────────────

# Save translation
@callback(
    Output('translation-save-result', 'children'),
    Output('reader-refresh',          'data', allow_duplicate=True),
    Input('save-translation-btn',     'n_clicks'),
    State('translation-input',        'value'),
    State('reader-paper-id',          'data'),
    State('reader-refresh',           'data'),
    prevent_initial_call=True,
)
def save_translation(n, text, paper_id, refresh):
    if not n or not paper_id:
        return no_update, no_update
    update_paper(paper_id, translation_text=text or '')
    return dbc.Alert('✅ 翻译已保存', color='success', duration=2000,
                     className='py-0 px-2', style={'fontSize': '0.8rem'}), (refresh or 0) + 1


# Retranslate: clear saved translation and show paste area
@callback(
    Output('reader-refresh', 'data', allow_duplicate=True),
    Input('retranslate-btn', 'n_clicks'),
    State('reader-paper-id', 'data'),
    State('reader-refresh',  'data'),
    prevent_initial_call=True,
)
def retranslate(n, paper_id, refresh):
    if not n or not paper_id:
        return no_update
    update_paper(paper_id, translation_text='')
    return (refresh or 0) + 1


# ──────────────────────────── AI 逐页精翻 callbacks ────────────────────────────

def _translation_action_alert(message: str, ok: bool):
    return dbc.Alert(
        message, color='info' if ok else 'warning',
        duration=6000 if ok else 8000,
        className='py-1 px-2 mb-0', style={'fontSize': '0.8rem'},
    )


@callback(
    Output('reader-refresh',          'data',    allow_duplicate=True),
    Output('translation-action-result', 'children', allow_duplicate=True),
    Input('translation-start-btn',    'n_clicks'),
    State('reader-paper-id',          'data'),
    State('reader-refresh',           'data'),
    prevent_initial_call=True,
)
def start_ai_translation(n, paper_id, refresh):
    if not n or not paper_id:
        return no_update, no_update
    ok, msg = start_translation_job(int(paper_id))
    if ok:
        return (refresh or 0) + 1, _translation_action_alert(msg, True)
    return no_update, _translation_action_alert(msg, False)


@callback(
    Output('reader-refresh',          'data',    allow_duplicate=True),
    Output('translation-action-result', 'children', allow_duplicate=True),
    Input('translation-resume-btn',   'n_clicks'),
    State('reader-paper-id',          'data'),
    State('reader-refresh',           'data'),
    prevent_initial_call=True,
)
def resume_ai_translation(n, paper_id, refresh):
    if not n or not paper_id:
        return no_update, no_update
    ok, msg = start_translation_job(int(paper_id))
    if ok:
        return (refresh or 0) + 1, _translation_action_alert(msg, True)
    return no_update, _translation_action_alert(msg, False)


@callback(
    Output('reader-refresh',          'data',    allow_duplicate=True),
    Output('translation-action-result', 'children', allow_duplicate=True),
    Input('translation-restart-btn',  'n_clicks'),
    State('reader-paper-id',          'data'),
    State('reader-refresh',           'data'),
    prevent_initial_call=True,
)
def restart_ai_translation(n, paper_id, refresh):
    if not n or not paper_id:
        return no_update, no_update
    ok, msg = start_translation_job(int(paper_id), force_all=True)
    if ok:
        return (refresh or 0) + 1, _translation_action_alert(msg, True)
    return no_update, _translation_action_alert(msg, False)


@callback(
    Output('reader-refresh',          'data',    allow_duplicate=True),
    Output('translation-action-result', 'children', allow_duplicate=True),
    Input({'type': 'translation-page-retry', 'page': ALL}, 'n_clicks'),
    State('reader-paper-id',          'data'),
    State('reader-refresh',           'data'),
    prevent_initial_call=True,
)
def retry_ai_translation_page(n_clicks, paper_id, refresh):
    if not paper_id or not any(n_clicks or []):
        return no_update, no_update
    triggered = ctx.triggered_id
    if not isinstance(triggered, dict) or 'page' not in triggered:
        return no_update, no_update
    try:
        page_no = int(triggered['page'])
    except (TypeError, ValueError):
        return no_update, no_update
    ok, msg = start_translation_job(int(paper_id), only_pages=[page_no])
    if ok:
        return (refresh or 0) + 1, _translation_action_alert(msg, True)
    return no_update, _translation_action_alert(msg, False)


@callback(
    Output('reader-refresh',          'data',    allow_duplicate=True),
    Output('translation-action-result', 'children', allow_duplicate=True),
    Input('translation-cancel-btn',   'n_clicks'),
    State('reader-paper-id',          'data'),
    State('reader-refresh',           'data'),
    prevent_initial_call=True,
)
def cancel_ai_translation(n, paper_id, refresh):
    if not n or not paper_id:
        return no_update, no_update
    ok, msg = request_cancel_translation(int(paper_id))
    if ok:
        return (refresh or 0) + 1, _translation_action_alert(msg, True)
    return no_update, _translation_action_alert(msg, False)


# Save Doubao URL
@callback(
    Output('doubao-url-result', 'children'),
    Output('reader-refresh',    'data', allow_duplicate=True),
    Input('save-doubao-url-btn','n_clicks'),
    State('doubao-url-input',   'value'),
    State('reader-paper-id',    'data'),
    State('reader-refresh',     'data'),
    prevent_initial_call=True,
)
def save_doubao_url(n, url, paper_id, refresh):
    if not n or not paper_id:
        return no_update, no_update
    # Validate URL format (basic check)
    url = (url or '').strip()
    if url and not url.startswith('http'):
        return dbc.Alert('请输入有效的链接（以 http 开头）', color='warning',
                         duration=2000, className='py-0 px-2',
                         style={'fontSize': '0.78rem'}), no_update
    update_paper(paper_id, doubao_url=url)
    return dbc.Alert('✅ 已保存', color='success', duration=2000,
                     className='py-0 px-2', style={'fontSize': '0.78rem'}), (refresh or 0) + 1


# Copy translation prompt to clipboard
app.clientside_callback(
    '''
    function(n_clicks, prompt) {
        if (!n_clicks || !prompt) return "";
        var ta = document.createElement("textarea");
        ta.value = prompt;
        ta.style.position = "fixed";
        ta.style.left = "-9999px";
        document.body.appendChild(ta);
        ta.select();
        try {
            document.execCommand("copy");
            document.body.removeChild(ta);
            return "✅ 已复制";
        } catch(e) {
            document.body.removeChild(ta);
            return "❌ 复制失败";
        }
    }
    ''',
    Output('copy-prompt-result', 'children'),
    Input('copy-prompt-btn', 'n_clicks'),
    State('translation-prompt-store', 'data'),
    prevent_initial_call=True,
)


# ── 对话 tab ─────────────────────────────────────────────────

@callback(
    Output('chat-messages',       'children'),
    Output('chat-status',         'children'),
    Output('chat-poll',           'disabled'),
    Output('chat-session-select', 'options'),
    Output('chat-session-select', 'value'),
    Output('chat-context-mode',   'value'),
    Input('chat-refresh',         'data'),
    Input('chat-poll',            'n_intervals'),
    State('chat-session-id',      'data'),
    State('reader-paper-id',      'data'),
)
def render_chat(_refresh, _poll, session_id, paper_id):
    """chat-messages.children 的唯一写入方。"""
    if not paper_id:
        return [], None, True, [], None, no_update

    sessions = list_chat_sessions(paper_id=int(paper_id))
    options = [{'label': s['title'] or '会话 {}'.format(s['id']), 'value': s['id']}
               for s in sessions]

    session = get_chat_session(int(session_id)) if session_id else None
    # 深链里的 session 必须属于本页论文；否则手工构造的 URL 会渲染，
    # 并允许用户往别人的会话里追加消息。
    if session and (not paper_id
                    or session['paper_id'] != int(paper_id)):
        session = None
    if not session:
        return _render_chat_history([]), None, True, options, None, no_update

    messages = list_chat_messages(session['id'])
    generating = chat_runtime.is_generating(session['id'])

    # spec §5：让用户看到「更早的 K 条未发送给模型」。用与生成路径相同的
    # helper（drop_failed_exchanges + window_history）算，避免两处口径漂移。
    # 最后一条是本次提问，回放窗口只覆盖它之前的历史，故先 messages[:-1]。
    _kept, dropped = window_history(
        drop_failed_exchanges(messages[:-1] if messages else []))

    status_children = []
    if generating:
        status_children.append(
            html.Div([html.Span(className='spinner-border spinner-border-sm me-2'),
                      '正在生成…'], style={'fontSize': '0.8rem'}))
    if dropped:
        status_children.append(html.Small(
            '更早的 {} 条未发送给模型'.format(dropped),
            className='text-muted d-block', style={'fontSize': '0.75rem'}))
    status = status_children or None

    return (_render_chat_history(messages), status, not generating, options,
            session['id'], session.get('context_mode') or 'card')


@callback(
    Output('chat-session-id', 'data', allow_duplicate=True),
    Output('chat-refresh',    'data', allow_duplicate=True),
    Input('chat-session-select', 'value'),
    State('chat-session-id',  'data'),
    State('chat-refresh',     'data'),
    prevent_initial_call=True,
)
def select_chat_session(value, session_id, refresh):
    if value is None or value == session_id:
        return no_update, no_update      # render_chat 回写时安全空转
    return value, (refresh or 0) + 1


@callback(
    Output('chat-refresh', 'data', allow_duplicate=True),
    Input('chat-context-mode', 'value'),
    State('chat-session-id',   'data'),
    State('chat-refresh',      'data'),
    prevent_initial_call=True,
)
def set_context_mode(mode, session_id, refresh):
    if not session_id or not mode:
        return no_update
    session = get_chat_session(int(session_id))
    if not session or (session.get('context_mode') or 'card') == mode:
        return no_update                 # 断开 render_chat → 本回调 的反馈环
    set_chat_session_context_mode(int(session_id), mode)
    return (refresh or 0) + 1


@callback(
    Output('chat-session-id', 'data', allow_duplicate=True),
    Output('chat-refresh',    'data', allow_duplicate=True),
    Input('chat-new-session-btn', 'n_clicks'),
    State('reader-paper-id',  'data'),
    State('chat-refresh',     'data'),
    prevent_initial_call=True,
)
def new_chat_session(n_clicks, paper_id, refresh):
    if not n_clicks or not paper_id:
        return no_update, no_update
    return create_chat_session(int(paper_id)), (refresh or 0) + 1


@callback(
    Output('chat-question-input', 'value'),
    Output('chat-refresh',        'data', allow_duplicate=True),
    Output('chat-session-id',     'data', allow_duplicate=True),
    Output('chat-send-result',    'children'),
    Input('chat-send-btn',        'n_clicks'),
    State('chat-question-input',  'value'),
    State('chat-session-id',      'data'),
    State('reader-paper-id',      'data'),
    State('chat-refresh',         'data'),
    prevent_initial_call=True,
)
def send_chat_message(n_clicks, question, session_id, paper_id, refresh):
    if not n_clicks or not paper_id:
        return no_update, no_update, no_update, no_update

    question = (question or '').strip()
    if not question:
        return no_update, no_update, no_update, dbc.Alert(
            '请输入问题', color='warning', duration=2000,
            className='py-0 px-2', style={'fontSize': '0.8rem'})

    from core.chat import send_message

    if not session_id:
        session_id = get_or_create_chat_session(int(paper_id))
    elif not get_chat_session(int(session_id)):
        # stored id 可能已在别的标签页被删掉。send_message 对「问题为空 / 会话不
        # 存在 / 正在生成」都返回 None，共用一种「正在生成」的提示会让这里永远
        # 发不出去，所以先落回一个真实会话再发送。
        session_id = get_or_create_chat_session(int(paper_id))

    if send_message(int(session_id), question) is None:
        return no_update, no_update, session_id, dbc.Alert(
            '正在生成上一条回复，请稍候', color='info', duration=2500,
            className='py-0 px-2', style={'fontSize': '0.8rem'})

    return '', (refresh or 0) + 1, session_id, ''


@callback(
    Output('chat-session-id', 'data', allow_duplicate=True),
    Output('reader-tabs',     'active_tab'),
    Output('chat-refresh',    'data', allow_duplicate=True),
    Input('reader-url',       'search'),
    State('reader-paper-id',  'data'),
    State('chat-refresh',     'data'),
    prevent_initial_call='initial_duplicate',
)
def open_session_from_url(search, paper_id, refresh):
    """深链 /reader/3?tab=chat&session=7，兼作首次载入的会话初始化。"""
    params = urllib.parse.parse_qs((search or '').lstrip('?'))
    has_param = bool(params.get('session'))

    requested = None
    if has_param:
        try:
            requested = int(params['session'][0])
        except (TypeError, ValueError):
            requested = None
        if requested is not None:
            session = get_chat_session(requested)
            # 只有属于本页论文的会话才接受；外来会话按「没有会话」处理。
            if not session or not paper_id or session['paper_id'] != int(paper_id):
                requested = None
    elif paper_id:
        sessions = list_chat_sessions(paper_id=int(paper_id))
        requested = sessions[0]['id'] if sessions else None

    tab = 'tab-chat' if params.get('tab') == ['chat'] else no_update
    return requested, tab, (refresh or 0) + 1


# ──────────────────────────── Share Tab ────────────────────────────

# Copy WeChat article to clipboard
app.clientside_callback(
    '''
    function(n_clicks, text) {
        if (!n_clicks || !text) return "";
        // Create a temporary textarea and select its contents
        var ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.left = "-9999px";
        ta.style.top = "-9999px";
        document.body.appendChild(ta);
        ta.select();
        try {
            document.execCommand("copy");
            document.body.removeChild(ta);
            return "✅ 已复制到剪贴板！";
        } catch(e) {
            document.body.removeChild(ta);
            return "❌ 复制失败，请手动复制";
        }
    }
    ''',
    Output('share-copy-result', 'children', allow_duplicate=True),
    Input('share-copy-btn', 'n_clicks'),
    State('share-article-store', 'data'),
    prevent_initial_call=True,
)


# Generate share titles
@callback(
    Output('share-title-result', 'children'),
    Input('share-title-btn',    'n_clicks'),
    State('reader-paper-id',    'data'),
    prevent_initial_call=True,
)
def generate_titles(n_clicks, paper_id):
    if not n_clicks or not paper_id:
        return no_update

    paper = get_paper_detail(paper_id)
    if not paper:
        return dbc.Alert('Paper not found', color='danger')

    from core.title_generator import generate_share_titles

    titles = generate_share_titles(paper)

    if titles[0].startswith('*'):
        msg = titles[0].strip('*')
        return dbc.Alert(msg, color='info', className='py-1')

    items = [
        html.Div([
            html.Span(f"{i+1}. ", style={'fontWeight': 'bold', 'marginRight': '0.5rem'}),
            html.Span(t),
        ], className='mb-1')
        for i, t in enumerate(titles)
    ]
    return html.Div(items)
