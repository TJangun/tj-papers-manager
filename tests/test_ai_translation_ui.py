"""Reader translation tab: AI vision translation UI states + manual fallback."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dash
import dash_bootstrap_components as dbc
from dash import dcc, html

import core.db as db


def _reader_module():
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


def _ids(panel):
    result = []
    for c in _walk(panel):
        if getattr(c, 'id', None) is not None:
            result.append(c.id)
    return result


def _deep_read_paper(**kwargs):
    paper = db.add_paper(
        title='Deep Read Vision', level='deep_read', status='done',
        pdf_path='/tmp/does-not-matter-for-ui.pdf', **kwargs
    )
    return paper.id, db.get_paper_detail(paper.id)


def _create_job(paper_id, status, page_rows, total=None):
    with db.Session() as s:
        current_page = next(
            (p['page'] for p in page_rows if p['status'] == 'processing'), None
        )
        job = db.TranslationJob(
            paper_id=paper_id, status=status, total_pages=total or len(page_rows),
            completed_pages=sum(1 for p in page_rows if p['status'] == 'done'),
            failed_pages=sum(1 for p in page_rows if p['status'] == 'error'),
            error_msg=(page_rows[0].get('job_error') if page_rows else None),
            current_page=current_page,
        )
        job.pages = [
            db.TranslationPage(
                page_number=p['page'],
                status=p['status'],
                blocks_json=json.dumps(p.get('blocks'), ensure_ascii=False)
                if p.get('blocks') is not None else None,
                error_msg=p.get('error_msg'),
                prompt_tokens=p.get('prompt_tokens', 0),
                completion_tokens=p.get('completion_tokens', 0),
                api_calls=p.get('api_calls', 0),
            )
            for p in page_rows
        ]
        s.add(job)
        s.commit()


def test_no_ai_job_shows_start_button_and_keeps_manual_paste_ui():
    reader = _reader_module()
    _, paper = _deep_read_paper()
    panel = reader._build_translation_panel(paper)
    ids = _ids(panel)
    assert 'translation-ai-card' in ids
    assert 'translation-start-btn' in ids
    # Legacy Doubao paste/import is still available before the first AI run.
    assert 'save-translation-btn' in ids
    assert 'translation-input' in ids
    assert 'translation-restart-btn' not in ids


def test_render_md_table_handles_spaced_alignment_delimiters_as_one_table():
    """Regression: a model emitted ``| :--- | :---: | ---: |`` with a leading space.

    The old renderer only recognized separators starting exactly ``|---`` or
    ``|:---``; a space after the first pipe leaked the raw delimiter row into a
    paragraph and made the first data row look like a second table's header.
    """
    reader = _reader_module()
    markdown = (
        '| 类别 | 方法 | 指标 A ↓ | 指标 B ↑ |\n'
        '| :--- | --- | :---: | ---: |\n'
        '| 基线 | 方法一 | 10.1 | 0.51 |\n'
        '| 改进 | 方法二 | 9.8 | 0.56 |\n'
        '| 本文 | 方法三 | 9.5 | 0.60 |'
    )
    rendered = reader._render_md_table(markdown)
    components = _walk(rendered)
    tables = [c for c in components if isinstance(c, html.Table)]
    assert len(tables) == 1
    table = tables[0]
    headers = [c.children for c in _walk(table) if isinstance(c, html.Th)]
    cells = [c.children for c in _walk(table) if isinstance(c, html.Td)]
    assert headers == ['类别', '方法', '指标 A ↓', '指标 B ↑']
    # Three data rows × four columns, all rendered as normal body cells (not headers).
    assert len(cells) == 12
    assert cells[:4] == ['基线', '方法一', '10.1', '0.51']
    assert cells[-4:] == ['本文', '方法三', '9.5', '0.60']
    # The delimiter row is consumed, not leaked as raw Markdown text.
    md_texts = [c.children for c in components if isinstance(c, dcc.Markdown)]
    assert not any('---' in (t or '') for t in md_texts)
    assert not any(':---' in str(c.children) for c in components if isinstance(c, html.Div))


def test_md_table_separator_detection_tolerates_spaces_and_alignment():
    reader = _reader_module()
    for line in ['|---|', '| --- | --- |', '| :--- | :---: | ---: |', '  |:-:|:-:|  ']:
        assert reader._is_md_table_separator(line) is True
    for line in ['| 类别 | 方法 |', '| 基线 | - | 9.9 |', 'not a table row', '| a | --- |']:
        assert reader._is_md_table_separator(line) is False


def test_non_deep_read_keeps_upgrade_placeholder_only():
    reader = _reader_module()
    paper = db.add_paper(title='Overview Only', level='overview', status='done')
    p = db.get_paper_detail(paper.id)
    panel = reader._build_translation_panel(p)
    ids = _ids(panel)
    assert 'translation-start-btn' not in ids
    # Placeholder has reader-upgrade-btn, not AI controls.
    assert 'reader-upgrade-btn' in ids


def test_done_job_renders_images_before_caption_tables_and_keeps_manual_section():
    reader = _reader_module()
    paper_id, paper = _deep_read_paper(translation_text='手动保存的旧翻译')
    blocks = [
        {
            'type': 'figure_caption',
            'original': 'Figure 1: Scatter demo.',
            'translation': '图1：散点图示例。',
            'image_url': f'/figures/{paper_id}/page1_figure1.png',
        },
        {'type': 'paragraph', 'original': 'Hello world.', 'translation': '你好，世界。'},
    ]
    table_orig = '| Metric | Value |\n|---|---|\n| Acc | 0.9 |'
    table_zh = '| 指标 | 数值 |\n|---|---|\n| 准确率 | 0.9 |'
    _create_job(paper_id, 'done', [
        {'page': 1, 'status': 'done', 'blocks': blocks,
         'prompt_tokens': 1210, 'completion_tokens': 1500, 'api_calls': 1},
        {'page': 2, 'status': 'done', 'blocks': [
            {'type': 'table', 'original': table_orig, 'translation': table_zh},
        ], 'prompt_tokens': 1200, 'completion_tokens': 800, 'api_calls': 1},
    ])
    panel = reader._build_translation_panel(paper)
    components = _walk(panel)
    ids = _ids(panel)
    assert 'translation-restart-btn' in ids
    assert 'translation-start-btn' not in ids
    assert 'retranslate-btn' in ids          # legacy saved manual translation remains
    assert 'translation-cancel-btn' not in ids

    imgs = [c for c in components if isinstance(c, html.Img)]
    assert len(imgs) == 1
    assert imgs[0].src == f'/figures/{paper_id}/page1_figure1.png'
    md_texts = [c.children for c in components if isinstance(c, dcc.Markdown)]
    assert any('Figure 1: Scatter demo.' in t for t in md_texts)
    assert any('图1：散点图示例。' in t for t in md_texts)
    assert any('你好，世界。' in t for t in md_texts)
    # Image is before its original caption; Chinese translation comes after original.
    image_i = next(i for i, c in enumerate(components) if isinstance(c, html.Img))
    orig_i = next(i for i, c in enumerate(components)
                  if isinstance(c, dcc.Markdown) and 'Figure 1: Scatter demo.' in (c.children or ''))
    zh_i = next(i for i, c in enumerate(components)
                if isinstance(c, dcc.Markdown) and '图1：散点图示例。' in (c.children or ''))
    assert image_i < orig_i < zh_i
    # Both original and translated Markdown tables are rendered as actual tables.
    tables = [c for c in components if isinstance(c, html.Table)]
    assert len(tables) >= 2
    assert any('AI 逐页精翻完成' in t for t in md_texts) is False  # alert is not Markdown
    alerts = [c for c in components if isinstance(c, dbc.Alert)]
    assert any('AI 逐页精翻完成' in str(a.children) for a in alerts)
    assert any('累计用量' in str(getattr(c, 'children', '')) for c in components)


def test_partial_job_shows_resume_restart_and_per_page_retry_ids():
    reader = _reader_module()
    paper_id, paper = _deep_read_paper()
    _create_job(paper_id, 'partial', [
        {'page': 1, 'status': 'done', 'blocks': [
            {'type': 'paragraph', 'original': 'Done.', 'translation': '已完成。'},
        ], 'prompt_tokens': 100, 'completion_tokens': 50, 'api_calls': 1},
        {'page': 2, 'status': 'error', 'error_msg': '模型输出格式错误'},
        {'page': 3, 'status': 'pending'},
        {'page': 4, 'status': 'error', 'error_msg': '坏页', 'prompt_tokens': 30, 'api_calls': 2},
    ])
    panel = reader._build_translation_panel(paper)
    ids = _ids(panel)
    assert 'translation-resume-btn' in ids
    assert 'translation-restart-btn' in ids
    assert {'type': 'translation-page-retry', 'page': 2} in ids
    assert {'type': 'translation-page-retry', 'page': 4} in ids
    assert {'type': 'translation-page-retry', 'page': 1} not in ids
    # Manual paste area is still available even after an AI job exists,
    # but collapsed inside the accordion (its controls remain registered).
    assert 'save-translation-btn' in ids
    text = str([getattr(c, 'children', '') for c in _walk(panel)])
    assert '已完成。' in text
    assert '模型输出格式错误' in text
    alerts = [c for c in _walk(panel) if isinstance(c, dbc.Alert)]
    assert any('已完成 1/4 页' in str(a.children) or '2 页失败' in str(a.children) for a in alerts)


def test_running_job_shows_progress_and_cancel_only():
    reader = _reader_module()
    paper_id, paper = _deep_read_paper()
    _create_job(paper_id, 'running', [
        {'page': 1, 'status': 'done', 'blocks': [
            {'type': 'paragraph', 'original': 'One.', 'translation': '一。'},
        ], 'prompt_tokens': 100, 'completion_tokens': 50, 'api_calls': 1},
        {'page': 2, 'status': 'processing'},
        {'page': 3, 'status': 'pending'},
    ])
    panel = reader._build_translation_panel(paper)
    components = _walk(panel)
    ids = _ids(panel)
    assert 'translation-cancel-btn' in ids
    assert 'translation-restart-btn' not in ids
    assert 'translation-resume-btn' not in ids
    assert any(isinstance(c, dbc.Progress) for c in components)
    text = str([getattr(c, 'children', '') for c in components])
    assert '正在逐页精翻：已完成 1/3 页' in text
    assert '当前第 2 页' in text
    assert '一。' in text


def test_callback_actions_report_feedback_and_refresh(monkeypatch):
    reader = _reader_module()
    calls = []

    def fake_start(paper_id, **kwargs):
        calls.append((paper_id, kwargs))
        return True, '已开始'

    monkeypatch.setattr(reader, 'start_translation_job', fake_start)
    refresh, alert = reader.start_ai_translation(1, '51', 7)
    assert refresh == 8 and isinstance(alert, dbc.Alert)
    refresh, alert = reader.resume_ai_translation(1, '51', 8)
    assert refresh == 9
    refresh, alert = reader.restart_ai_translation(1, '51', 9)
    assert refresh == 10
    assert calls == [
        (51, {}),
        (51, {}),
        (51, {'force_all': True}),
    ]
    assert reader.start_ai_translation(0, '51', 1) == (dash.no_update, dash.no_update)

    monkeypatch.setattr(reader, 'request_cancel_translation', lambda pid: (True, '取消中'))
    refresh, alert = reader.cancel_ai_translation(1, '51', 10)
    assert refresh == 11 and '取消中' in alert.children

    # Failure keeps the current UI mounted and shows a warning message.
    monkeypatch.setattr(reader, 'start_translation_job', lambda pid, **kw: (False, '后台任务繁忙'))
    refresh, alert = reader.start_ai_translation(1, '51', 11)
    assert refresh is dash.no_update and alert.color == 'warning'
    assert '后台任务繁忙' in alert.children
