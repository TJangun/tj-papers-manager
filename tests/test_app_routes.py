"""Application routes after papers.cool proxy removal."""
import importlib
import re

import dash

from core.db import add_paper


def test_proxy_routes_are_removed_and_pdf_route_remains():
    app_module = importlib.import_module('app')
    rules = {rule.rule for rule in app_module.app.server.url_map.iter_rules()}

    assert '/pdf/<int:paper_id>' in rules
    assert not any(rule.startswith('/proxy/papers.cool') for rule in rules)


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


def test_navbar_lists_static_pages_and_skips_template_routes():
    """动态路由页必须被排除在导航之外。

    reader 用 path_template 注册，Dash 2.15 的 _infer_path 会把 registry 的
    `path` 变成字面量 '/reader/none'，所以按 `'<' in path` 过滤永远不成立，
    导航栏会出现一条指向 /reader/none 的死链。
    """
    app_module = importlib.import_module('app')

    hrefs = [c.href for c in _walk(app_module._navbar())
             if getattr(c, 'href', None)]

    assert '/sessions' in hrefs            # 新增的一级入口在导航里
    assert '/reader/none' not in hrefs     # 动态路由页被排除
    assert not any(h.startswith('/reader/') for h in hrefs)


def test_every_page_layout_tolerates_query_parameters():
    """任何页面带查询串都必须能渲染。

    Dash 调用页面 layout 的方式是
    `layout(**path_variables, **query_parameters, **states)`（见 dash.py 的
    update()），所以 `?tab=chat&session=7` 会被当作关键字参数传进 layout()。
    签名里没有 **kwargs 的页面会直接报错 —— 这正是会话管理页「打开」那条深链
    报的 `TypeError: layout() got an unexpected keyword argument 'tab'`。
    这条测试按 registry 遍历所有页面，所以以后新增页面也会被覆盖。
    """
    app_module = importlib.import_module('app')
    paper = add_paper(title='P', level='browse', status='done')

    checked = []
    for module, page in dash.page_registry.items():
        layout = page.get('layout')
        if not callable(layout):
            continue
        # path_template 形如 '/reader/<paper_id>'（本仓库只有 reader 带变量）。
        path_vars = {name: str(paper.id) for name in
                     re.findall(r'<([^>]+)>', page.get('path_template') or '')}
        layout(**path_vars, tab='chat', session='7', arbitrary_state='x')
        checked.append(module.split('.')[-1])

    assert {'discover', 'library', 'reader', 'sessions', 'settings'} <= set(checked)
