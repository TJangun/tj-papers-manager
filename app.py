"""
Papers Manager — 主入口
"""
import os
import dash
from dash import html
import dash_bootstrap_components as dbc
from flask import send_file, send_from_directory, abort, request, jsonify, Response

from core.db import (
    FIGURE_DIR, init_db, get_paper, get_annotations, add_annotation, delete_annotation,
)

# 初始化数据库
init_db()

app = dash.Dash(
    __name__,
    use_pages=True,
    external_stylesheets=[
        dbc.themes.BOOTSTRAP,
        # 精读标注风字体：Fraunces(展示) / Atkinson Hyperlegible(正文) / IBM Plex Mono(数据)
        'https://fonts.googleapis.com/css2?'
        'family=Atkinson+Hyperlegible:ital,wght@0,400;0,700;1,400&'
        'family=Fraunces:ital,opsz,wght@0,9..144,400;0,9..144,500;0,9..144,600;0,9..144,700;1,9..144,400&'
        'family=IBM+Plex+Mono:ital,wght@0,400;0,500;0,600;1,400&'
        'display=swap',
    ],
    title='论文管理',
    suppress_callback_exceptions=True,
)

# ──────────────────────────── 导航栏 ────────────────────────────

def _navbar():
    # 只显示静态路由页：path_template 页（如 /reader/<paper_id>）的 registry
    # `path` 会被 Dash 改写成 '/reader/none'，用 `'<' in path` 过滤不掉。
    nav_pages = sorted(
        (p for p in dash.page_registry.values() if not p.get('path_template')),
        key=lambda p: p.get('order', 99),
    )
    return dbc.Navbar(
        dbc.Container([
            # 品牌：一张带铅笔的小便签
            dbc.NavbarBrand([
                html.Span('✎', className='brand-note'),
                html.Span('论文管理', className='navbar-brand-text ms-1'),
            ], href='/', className='d-flex align-items-center'),
            dbc.Nav([
                dbc.NavItem(
                    dbc.NavLink(p['name'], href=p['path'], active='exact')
                )
                for p in nav_pages
            ], navbar=True, className='ms-auto'),
        ], fluid=True),
        color='light',
        light=True,
        className='app-navbar',
        sticky='top',
    )

navbar = _navbar()

# ──────────────────────────── 布局 ──────────────────────────────

app.layout = html.Div([
    navbar,
    dbc.Container(
        dash.page_container,
        fluid=True,
        className='p-0',
    ),
], style={'minHeight': '100vh'})


# ──────────────────────────── PDF 文件路由 ──────────────────────

@app.server.route('/pdf/<int:paper_id>')
def serve_pdf(paper_id):
    paper = get_paper(paper_id)
    if not paper or not paper.pdf_path:
        abort(404)
    path = paper.pdf_path
    if not os.path.exists(path):
        abort(404)
    # If ?download=1, force download
    if request.args.get('download'):
        return send_file(path, mimetype='application/pdf',
                         as_attachment=True,
                         download_name=f'{paper.arxiv_id or paper_id}.pdf')
    return send_file(path, mimetype='application/pdf')


# ──────────────────────────── AI 精翻原图 ────────────────────────

@app.server.route('/figures/<int:paper_id>/<path:filename>')
def serve_translation_figure(paper_id, filename):
    """Serve a cropped original figure for an AI-translated deep-read paper."""
    if not get_paper(paper_id):
        abort(404)
    directory = os.path.join(FIGURE_DIR, f'paper_{paper_id}')
    if not os.path.isdir(directory):
        abort(404)
    return send_from_directory(directory, filename, max_age=3600)


# ──────────────────────────── 标注 API 路由 ─────────────────────────

@app.server.route('/annotations/<int:paper_id>', methods=['GET'])
def api_get_annotations(paper_id):
    paper = get_paper(paper_id)
    if not paper:
        abort(404)
    page = request.args.get('page', type=int)
    annotations = get_annotations(paper_id, page_number=page)
    return jsonify(annotations)


@app.server.route('/annotations/<int:paper_id>', methods=['POST'])
def api_create_annotation(paper_id):
    paper = get_paper(paper_id)
    if not paper:
        abort(404)
    data = request.get_json(silent=True) or {}
    page_number = data.get('page_number')
    rect = data.get('rect')
    if page_number is None or not rect:
        return jsonify({'error': 'page_number and rect are required'}), 400
    ann = add_annotation(
        paper_id,
        page_number=int(page_number),
        rect=rect,
        type=data.get('type', 'highlight'),
        color=data.get('color', '#ffeb3b'),
    )
    return jsonify(ann), 201


@app.server.route('/graph')
def graph_removed():
    return Response('Not Found', status=404)


@app.server.route('/annotations/<int:paper_id>/<int:ann_id>', methods=['DELETE'])
def api_delete_annotation(paper_id, ann_id):
    paper = get_paper(paper_id)
    if not paper:
        abort(404)
    anns = get_annotations(paper_id)
    if not any(a['id'] == ann_id for a in anns):
        abort(404)
    if delete_annotation(ann_id):
        return '', 204
    abort(404)


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=8052)
