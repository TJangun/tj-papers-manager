"""PDF 原文 tab 改为嵌入浏览器原生 PDF 阅读器（`<iframe src="/pdf/<id>">`）。

回归点：以前这里挂的是 assets/pdfViewer.js 自绘 canvas 阅读器（一次一页、
没有文本选择、运行时从 cdnjs 拉 pdf.js）。换回原生阅读器后不能又长出
`data-pdf-url` 这类只给自绘 viewer 用的挂载点。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dash
from dash import dcc, html


def _reader_module():
    """导入 pages.reader；它顶部会执行 dash.get_app()，所以先保证有全局 app。

    这里故意不 import 项目的 app 模块 —— 那是完整应用（会 init_db、注册全部
    回调），而本文件只测纯函数式的组件构造。单独跑这个文件也必须能过。
    """
    try:
        dash.get_app()
    except Exception:
        dash.Dash(__name__)
    from pages import reader
    return reader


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


def test_pdf_panel_embeds_the_browser_viewer():
    panel = _reader_module()._build_pdf_panel({'id': 42, 'title': 'A Paper'})
    iframes = [c for c in _walk(panel) if isinstance(c, html.Iframe)]

    assert len(iframes) == 1
    assert iframes[0].src == '/pdf/42'


def test_pdf_panel_falls_back_to_a_download_link():
    """没有内置 PDF 阅读器的浏览器会显示 iframe 的 children，不能是一片空白。"""
    panel = _reader_module()._build_pdf_panel({'id': 42, 'title': 'A Paper'})
    hrefs = [getattr(c, 'href', None) for c in _walk(panel)]

    assert '/pdf/42?download=1' in hrefs


def test_pdf_panel_keeps_the_paper_sheet_container():
    """custom.css 的 #pdf-viewer 负责「摊开的纸」外观，容器 id 不能丢。"""
    panel = _reader_module()._build_pdf_panel({'id': 7, 'title': 'T'})

    assert panel.id == 'pdf-viewer'
    assert panel.style['height'] == 'calc(100vh - 120px)'


def test_pdf_panel_has_no_custom_viewer_hooks():
    """自绘 viewer 靠 data-pdf-url 定位 pdf.js；换成原生阅读器就不该再有它。"""
    panel = _reader_module()._build_pdf_panel({'id': 9, 'title': 'T'})
    iframe = [c for c in _walk(panel) if isinstance(c, html.Iframe)][0]

    assert iframe.src == '/pdf/9'
    assert 'data-pdf-url' not in panel.to_plotly_json()['props']
    assert 'data-pdf-url' not in iframe.to_plotly_json()['props']


def test_layout_drops_the_dead_current_page_store():
    """reader-current-page 从没有回调消费过，随自绘 viewer 一起下线。"""
    store_ids = {c.id for c in _walk(_reader_module().layout(paper_id='388'))
                 if isinstance(c, dcc.Store)}

    assert 'reader-current-page' not in store_ids
    assert 'reader-paper-id' in store_ids
    assert 'reader-refresh' in store_ids


def test_custom_canvas_viewer_asset_is_gone():
    """assets/* 会被 Dash 自动注入到每个页面，自绘 viewer 不该留在那里。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    assert not os.path.exists(os.path.join(root, 'assets', 'pdfViewer.js'))
