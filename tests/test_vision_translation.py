"""DeepSeek vision page translation: parser, validation, worker, retries, figures."""
import json
import os
import time

import pymupdf
import pytest

import core.db as db
import core.tasks as tasks
import core.vision_translation as vt


VALID_RAW = """[原文段落]
First paragraph line one.
First paragraph line two.
[中文翻译]
第一段第一行。
第一段第二行。

[原文公式]
\\( E = mc^2 \\)
[中文翻译]
公式 (1)：质能方程。
"""


def _make_pdf(tmp_path, pages=2):
    path = tmp_path / 'paper.pdf'
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 72), f'Test page {i + 1} text')
    doc.save(str(path))
    doc.close()
    return path


def _add_deep_read(tmp_path, pages=2):
    pdf = _make_pdf(tmp_path, pages)
    paper = db.add_paper(title='Vision Test', level='deep_read', status='done',
                         pdf_path=str(pdf))
    return paper.id, str(pdf)


def _create_job(paper_id, page_statuses, total_pages=None):
    with db.Session() as s:
        job = db.TranslationJob(
            paper_id=paper_id, status='pending',
            total_pages=total_pages or len(page_statuses),
        )
        job.pages = [
            db.TranslationPage(page_number=i + 1, status=status)
            for i, status in enumerate(page_statuses)
        ]
        s.add(job)
        s.commit()


def _success(page_no, blocks=None, prompt=100, completion=50):
    if blocks is None:
        blocks = [{
            'type': 'paragraph',
            'original': f'Page {page_no} original.',
            'translation': f'第 {page_no} 页译文。',
        }]
    return {
        'blocks': blocks,
        'usage': {
            'prompt_tokens': prompt * page_no,
            'completion_tokens': completion * page_no,
            'reasoning_tokens': 0,
            'api_calls': 1,
        },
        'attempts': 1,
        'elapsed_ms': 123 * page_no,
    }


# ──────────────────────────── parser / validation ────────────────────────────

def test_parse_valid_tags_normalizes_prose_paragraph_breaks():
    blocks = vt.parse_translated_page(VALID_RAW, finish_reason='stop')
    assert [b['type'] for b in blocks] == ['paragraph', 'formula']
    assert blocks[0]['original'] == (
        'First paragraph line one.\n\nFirst paragraph line two.'
    )
    assert blocks[0]['translation'] == '第一段第一行。\n\n第一段第二行。'
    assert blocks[1]['original'] == '\\( E = mc^2 \\)'
    assert blocks[1]['translation'] == '公式 (1)：质能方程。'


def test_parse_accepts_inline_tag_content_and_code_fence():
    raw = '```markdown\n[原文段落] Hello world.\n[中文翻译] 你好，世界。\n```'
    blocks = vt.parse_translated_page(raw, finish_reason='stop')
    assert blocks == [{
        'type': 'paragraph',
        'original': 'Hello world.',
        'translation': '你好，世界。',
    }]


@pytest.mark.parametrize('raw, fragment', [
    ('', '为空'),
    ('   \n\t', '为空'),
    ('下面开始翻译：\n[原文段落]\nHi\n[中文翻译]\n你好', '标签前'),
    ('[原文段落]\nOnly original\n', '缺少配对'),
    ('[原文段落]\nHi\n[原文段落]\nSecond\n[中文翻译]\n你好', '缺少配对'),
    ('[中文翻译]\n只有译文', '没有对应原文'),
    ('[原文段落]\nHi\n[中文翻译]\n   ', '译文为空'),
    ('[原文段落]\n   \n[中文翻译]\n你好', '原文为空'),
])
def test_parse_rejects_malformed_tag_structure(raw, fragment):
    with pytest.raises(vt.TranslationValidationError) as exc:
        vt.parse_translated_page(raw, finish_reason='stop')
    assert fragment in str(exc.value)


def test_parse_rejects_non_stop_finish_reason():
    with pytest.raises(vt.TranslationValidationError) as exc:
        vt.parse_translated_page(VALID_RAW, finish_reason='length')
    assert 'finish_reason=length' in str(exc.value)


def test_formula_translation_must_be_brief_formula_explanation_not_following_prose():
    # Model failure mode: it drops the English paragraph after a formula and
    # puts that paragraph's Chinese translation under the [原文公式] block.
    # It must be rejected so the page is retried.
    raw = r"""[原文公式]
\[ a^2 + b^2 = c^2. \]
[中文翻译]
其中 \(a\) 与 \(b\) 是两条直角边，\(c\) 是斜边；下面这句话其实是在翻译公式后面的解释段落，而不是对公式本身的简短说明。
"""
    with pytest.raises(vt.TranslationValidationError) as exc:
        vt.parse_translated_page(raw, finish_reason='stop')
    assert '公式' in str(exc.value)


def test_formula_translation_accepts_prefixed_brief_explanation_or_formula_repetition():
    prefixed = VALID_RAW
    blocks = vt.parse_translated_page(prefixed, finish_reason='stop')
    assert blocks[1]['translation'].startswith('公式 (1)：')
    repeated = r"""[原文公式]
\[ a^2+b^2=c^2 \quad (1) \]
[中文翻译]
\[ a^2+b^2=c^2 \quad (1) \]
"""
    blocks = vt.parse_translated_page(repeated, finish_reason='stop')
    assert blocks[0]['type'] == 'formula'


def test_reference_english_coverage_detects_omitted_paragraphs():
    words = ['alpha', 'beta', 'gamma', 'delta', 'epsilon', 'zeta', 'theta', 'kappa',
             'lambda', 'sigma', 'omega', 'model', 'training', 'graph', 'network',
             'input', 'output', 'feature', 'embedding', 'regularization', 'sample',
             'batch', 'gradient', 'weight', 'value', 'result', 'method', 'table']
    reference = ' '.join(words * 2)
    full = [{'type': 'paragraph', 'original': reference, 'translation': '完整'}]
    omitted = [{'type': 'paragraph', 'original': 'alpha beta gamma only', 'translation': '漏了'}]
    assert vt.reference_english_coverage(reference, full) == pytest.approx(1.0)
    assert vt.reference_english_coverage(reference, omitted) < 0.1
    assert vt.reference_english_coverage(reference, omitted) < vt.MIN_REFERENCE_COVERAGE
    # Very short/empty reference text or formula-only pages are not used to reject.
    assert vt.reference_english_coverage('only a few words', omitted) == 1.0


def test_reference_text_excludes_labels_drawn_inside_figures(tmp_path):
    """Figure-heavy appendix pages must not fail coverage because tiny plot labels
    (GPU/async/KV splits/kernel names) are intentionally not transcribed."""
    pdf = tmp_path / 'figure_heavy.pdf'
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    shape = page.new_shape()
    shape.draw_line((80, 200), (300, 200))
    shape.draw_line((80, 200), (80, 80))
    shape.draw_rect(pymupdf.Rect(140, 100, 260, 160))
    shape.finish(color=(0, 0, 0), fill=(0.8, 0.9, 1))
    shape.commit()
    # Labels inside the vector figure region: these are intentionally not translated.
    page.insert_text((100, 150), 'kernelmatmul elementwise', fontsize=8)
    page.insert_text((100, 180), 'ASYNCLABELS GPUasync', fontsize=8)
    # Caption and real body/table text must still be required by the coverage gate.
    page.insert_text((90, 220), 'Figure 1: Overview of latency traces.', fontsize=10)
    page.insert_text((80, 320), 'This paragraph explains the experimental results in detail.',
                     fontsize=10)
    page.insert_text((80, 380), 'Table benchmark accuracy values remain required.', fontsize=10)
    doc.save(str(pdf))
    doc.close()

    ref = vt.extract_page_reference_text(str(pdf), 1)
    assert 'kernelmatmul' not in ref
    assert 'elementwise' not in ref
    assert 'ASYNCLABELS' not in ref
    assert 'Overview of latency traces' in ref
    assert 'paragraph explains the experimental results' in ref
    assert 'benchmark accuracy values' in ref
    # A correct output that omits only the figure-internal labels has full coverage.
    correct = [{'original': ref, 'translation': 'x'}]
    assert vt.reference_english_coverage(ref, correct) == pytest.approx(1.0)


def test_translate_rejects_low_reference_coverage_and_retries(monkeypatch, fake_vision_config):
    calls = []
    reference = ' '.join(['alpha', 'beta', 'gamma', 'delta', 'epsilon', 'zeta'] * 12)

    def fake_request(image_png, cfg, prompt):
        calls.append(1)
        return {
            'content': VALID_RAW, 'finish_reason': 'stop',
            'usage': {'prompt_tokens': 1200, 'completion_tokens': 300,
                      'reasoning_tokens': 0, 'api_calls': 1},
        }

    monkeypatch.setattr(vt, '_request_vision', fake_request)
    with pytest.raises(vt.PageTranslationError) as exc:
        vt.translate_page_image(b'png', 5, max_attempts=2, reference_text=reference)
    assert len(calls) == 2
    assert '覆盖不足' in str(exc.value)
    assert exc.value.usage['api_calls'] == 2


def test_table_validation_handles_escaped_pipes_and_math_absolute_value():
    raw = r"""[原文表格]
Table 1: Demo.

| Metric | Formula |
|---|---|
| Novelty | Mean information \(-\log_2 ((n_i+1)/(|U|+1))\) |
| KL | \(\mathrm{KL}(p \,\|\, \hat{q})\) |

[中文翻译]
表 1：示例。

| 指标 | 公式 |
|---|---|
| 新颖性 | 平均信息 \(-\log_2 ((n_i+1)/(|U|+1))\) |
| KL | \(\mathrm{KL}(p \,\|\, \hat{q})\) |
"""
    blocks = vt.parse_translated_page(raw, finish_reason='stop')
    assert len(blocks) == 1 and blocks[0]['type'] == 'table'
    assert '\\|' in blocks[0]['original']
    # 每行都是 2 列，而不是被公式里的 |U| 或 \| 多切出列。
    rows = [ln for ln in blocks[0]['original'].splitlines() if ln.strip().startswith('|')]
    assert all(len(vt.split_markdown_row(r)) == 2 for r in rows)


def test_table_translation_without_markdown_table_is_rejected():
    raw = r"""[原文表格]
| Metric | Value |
|---|---|
| Accuracy | 0.9 |

[中文翻译]
只有一行表头摘要，没有翻译表格。
"""
    with pytest.raises(vt.TranslationValidationError) as exc:
        vt.parse_translated_page(raw, finish_reason='stop')
    assert '译文表' in str(exc.value)


def test_split_markdown_row_protects_math_after_normalization():
    from core.latex import normalize_math_delimiters
    normalized = normalize_math_delimiters(
        r'| Novelty | Mean \(-\log_2 ((n_i+1)/(|U|+1))\) |'
    )
    cells = vt.split_markdown_row(normalized)
    assert len(cells) == 2
    assert '$$' in cells[1] and '|U|' in cells[1]
    assert len(vt.split_markdown_row(r'| KL | \(\mathrm{KL}(p \,\|\, \hat q)\) |')) == 2


# ──────────────────────────── API call / retries ────────────────────────────

@pytest.fixture
def fake_vision_config(monkeypatch):
    cfg = {
        'provider': 'deepseek', 'api_key': 'test-key', 'model': 'deepseek-flash',
        'base_url': 'https://api.deepseek.com/v1', 'max_tokens': 32000,
    }
    monkeypatch.setattr(vt, 'get_llm_config', lambda: dict(cfg))
    monkeypatch.setattr(vt, 'RETRY_BACKOFF_SECONDS', 0.0)
    return cfg


def test_translate_retries_invalid_structure_and_accumulates_usage(monkeypatch, fake_vision_config):
    responses = [
        {
            'content': '这里没有标签', 'finish_reason': 'stop',
            'usage': {'prompt_tokens': 1200, 'completion_tokens': 300,
                      'reasoning_tokens': 0, 'api_calls': 1},
        },
        {
            'content': VALID_RAW, 'finish_reason': 'stop',
            'usage': {'prompt_tokens': 1200, 'completion_tokens': 500,
                      'reasoning_tokens': 0, 'api_calls': 1},
        },
    ]
    calls = []

    def fake_request(image_png, cfg, prompt):
        calls.append((image_png, cfg['model'], prompt))
        return responses.pop(0)

    monkeypatch.setattr(vt, '_request_vision', fake_request)
    result = vt.translate_page_image(b'fake-png-bytes', 7, max_attempts=2)
    assert len(calls) == 2
    assert calls[0][0] == b'fake-png-bytes' and calls[0][1] == 'deepseek-flash'
    assert result['attempts'] == 2
    assert len(result['blocks']) == 2
    assert result['usage'] == {
        'prompt_tokens': 2400, 'completion_tokens': 800,
        'reasoning_tokens': 0, 'api_calls': 2,
    }
    assert result['elapsed_ms'] >= 0


def test_translate_truncation_triggers_retry_and_then_raises_with_usage(monkeypatch, fake_vision_config):
    calls = []

    def fake_request(image_png, cfg, prompt):
        calls.append(1)
        return {
            'content': VALID_RAW, 'finish_reason': 'length',
            'usage': {'prompt_tokens': 1236, 'completion_tokens': 9000,
                      'reasoning_tokens': 0, 'api_calls': 1},
        }

    monkeypatch.setattr(vt, '_request_vision', fake_request)
    with pytest.raises(vt.PageTranslationError) as exc:
        vt.translate_page_image(b'png', 3, max_attempts=2)
    err = exc.value
    assert len(calls) == 2
    assert err.attempts == 2 and err.fatal is False
    assert err.usage['api_calls'] == 2
    assert err.usage['completion_tokens'] == 18000
    assert 'finish_reason=length' in str(err)


def test_translate_fatal_error_is_not_retried(monkeypatch, fake_vision_config):
    calls = []

    def fake_request(image_png, cfg, prompt):
        calls.append(1)
        raise vt._RequestError('DeepSeek HTTP 401: invalid key', fatal=True)

    monkeypatch.setattr(vt, '_request_vision', fake_request)
    with pytest.raises(vt.PageTranslationError) as exc:
        vt.translate_page_image(b'png', 1, max_attempts=2)
    assert len(calls) == 1
    assert exc.value.fatal is True and exc.value.attempts == 1
    assert exc.value.usage['api_calls'] == 1


def test_vision_config_requires_deepseek_and_key(monkeypatch):
    monkeypatch.setattr(vt, 'get_llm_config', lambda: {'provider': 'openai', 'api_key': 'x'})
    with pytest.raises(vt.PageTranslationError) as exc:
        vt._get_vision_config()
    assert exc.value.fatal and 'DeepSeek' in str(exc.value)
    monkeypatch.setattr(vt, 'get_llm_config', lambda: {'provider': 'deepseek', 'api_key': ''})
    with pytest.raises(vt.PageTranslationError) as exc:
        vt._get_vision_config()
    assert 'API Key' in str(exc.value)


# ──────────────────────────── worker / persistence / resume ────────────────────────────

def test_run_job_translates_pages_persists_usage_and_attaches_figure(tmp_path, monkeypatch):
    paper_id, pdf_path = _add_deep_read(tmp_path, pages=2)
    _create_job(paper_id, ['pending', 'pending'])
    render_calls, translate_calls = [], []

    monkeypatch.setattr(vt, 'render_page_png', lambda pdf, n: b'png' + bytes([n]))

    def fake_translate(png, page_no=None, **kwargs):
        translate_calls.append((png, page_no))
        if page_no == 1:
            blocks = [{
                'type': 'figure_caption',
                'original': 'Figure 1: Demo caption.',
                'translation': '图1：示例图注。',
            }]
        else:
            blocks = [{
                'type': 'paragraph',
                'original': 'Page 2 original.',
                'translation': '第2页译文。',
            }]
        return _success(page_no, blocks=blocks)

    monkeypatch.setattr(vt, 'translate_page_image', fake_translate)
    monkeypatch.setattr(
        vt, 'extract_page_figure_assets',
        lambda pdf, pid, page: {1: f'/figures/{pid}/page1_figure1.png'} if page == 1 else {},
    )
    vt.run_translation_job(paper_id)

    assert translate_calls == [(b'png\x01', 1), (b'png\x02', 2)]
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'done'
    assert state['completed_pages'] == 2 and state['failed_pages'] == 0
    assert state['current_page'] is None and state['is_active'] is False
    p1, p2 = state['pages']
    assert p1['status'] == 'done'
    assert p1['blocks'][0]['image_url'] == f'/figures/{paper_id}/page1_figure1.png'
    assert p1['prompt_tokens'] == 100 and p1['completion_tokens'] == 50
    assert p1['api_calls'] == 1 and p1['attempts'] == 1 and p1['elapsed_ms'] == 123
    assert p2['status'] == 'done' and 'image_url' not in p2['blocks'][0]
    assert p2['prompt_tokens'] == 200 and p2['completion_tokens'] == 100
    assert state['prompt_tokens'] == 300 and state['completion_tokens'] == 150
    assert vt.translation_job_active(paper_id) is False


def test_failed_page_marks_partial_then_resume_only_retries_failed_page(tmp_path, monkeypatch):
    paper_id, _ = _add_deep_read(tmp_path, pages=2)
    _create_job(paper_id, ['pending', 'pending'])
    calls = []

    monkeypatch.setattr(vt, 'render_page_png', lambda pdf, n: b'png')
    monkeypatch.setattr(vt, 'extract_page_figure_assets', lambda *a, **k: {})
    failing = {'page2': True}

    def fake_translate(png, page_no=None, **kwargs):
        calls.append(page_no)
        if page_no == 2 and failing['page2']:
            raise vt.PageTranslationError(
                '模型输出格式错误', attempts=2,
                usage={'prompt_tokens': 30, 'completion_tokens': 5,
                       'reasoning_tokens': 0, 'api_calls': 2},
                elapsed_ms=50, fatal=False,
            )
        return _success(page_no)

    monkeypatch.setattr(vt, 'translate_page_image', fake_translate)
    vt.run_translation_job(paper_id)
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'partial'
    assert state['completed_pages'] == 1 and state['failed_pages'] == 1
    assert '1 页失败' in state['error_msg'] and '模型输出格式错误' in state['error_msg']
    p1, p2 = state['pages']
    assert p1['status'] == 'done' and p1['blocks'][0]['translation'] == '第 1 页译文。'
    assert p2['status'] == 'error' and p2['error_msg'] == '模型输出格式错误'
    assert p2['attempts'] == 2 and p2['api_calls'] == 2
    assert p2['prompt_tokens'] == 30 and p2['completion_tokens'] == 5

    # Resume: only page 2 should be queued; page 1's finished blocks stay intact.
    submitted = []
    monkeypatch.setattr(vt, '_get_vision_config', lambda: {'model': 'deepseek-flash'})
    monkeypatch.setattr(tasks, 'is_running', lambda pid: False)
    monkeypatch.setattr(tasks, 'submit', lambda pid, func: submitted.append((pid, func)) or True)
    ok, msg = vt.start_translation_job(paper_id)
    assert ok is True and '已完成 1/2 页保留' in msg
    assert submitted == [(paper_id, vt.run_translation_job)]
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'pending'
    assert state['pages'][0]['status'] == 'done'
    assert state['pages'][0]['blocks'][0]['translation'] == '第 1 页译文。'
    assert state['pages'][1]['status'] == 'pending' and state['pages'][1]['blocks'] == []

    # Simulate the submitted worker: only page 2 is called again and succeeds.
    calls.clear()
    failing['page2'] = False
    submitted[0][1](paper_id)
    assert calls == [2]
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'done' and state['completed_pages'] == 2
    assert state['pages'][1]['status'] == 'done'


def test_cancel_after_current_page_preserves_done_and_leaves_pending(tmp_path, monkeypatch):
    paper_id, _ = _add_deep_read(tmp_path, pages=2)
    _create_job(paper_id, ['pending', 'pending'])
    monkeypatch.setattr(vt, 'render_page_png', lambda pdf, n: b'png')
    monkeypatch.setattr(vt, 'extract_page_figure_assets', lambda *a, **k: {})

    def fake_translate(png, page_no=None, **kwargs):
        if page_no == 1:
            ok, _ = vt.request_cancel_translation(paper_id)
            assert ok is True
        return _success(page_no)

    monkeypatch.setattr(vt, 'translate_page_image', fake_translate)
    vt.run_translation_job(paper_id)
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'cancelled'
    assert state['completed_pages'] == 1 and state['failed_pages'] == 0
    assert state['pages'][0]['status'] == 'done'
    assert state['pages'][1]['status'] == 'pending'
    assert '已取消' in state['error_msg']
    assert vt.translation_job_active(paper_id) is False


def test_start_job_persists_pending_targets_and_can_force_restart(tmp_path, monkeypatch):
    paper_id, _ = _add_deep_read(tmp_path, pages=2)
    monkeypatch.setattr(vt, '_get_vision_config', lambda: {'model': 'deepseek-flash'})
    monkeypatch.setattr(tasks, 'is_running', lambda pid: False)
    submitted = []
    monkeypatch.setattr(tasks, 'submit', lambda pid, func: submitted.append((pid, func)) or True)

    ok, msg = vt.start_translation_job(paper_id)
    assert ok and '共 2 页' in msg
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'pending' and state['total_pages'] == 2
    assert [p['status'] for p in state['pages']] == ['pending', 'pending']

    # Pretend both are done, then restart all: blocks are cleared and targets reset.
    with db.Session() as s:
        job = s.query(db.TranslationJob).filter_by(paper_id=paper_id).one()
        for p in job.pages:
            p.status = 'done'
            p.blocks_json = json.dumps([{'type': 'paragraph', 'original': 'a', 'translation': 'b'}])
        job.status = 'done'
        job.completed_pages = 2
        s.commit()
    ok, msg = vt.start_translation_job(paper_id)
    assert ok is False and '都已翻译完成' in msg

    ok, msg = vt.start_translation_job(paper_id, force_all=True)
    assert ok and '重新翻译全部 2 页' in msg
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'pending'
    assert [p['status'] for p in state['pages']] == ['pending', 'pending']
    assert all(p['blocks'] == [] for p in state['pages'])
    assert len(submitted) == 2

    # Only one page requested (per-page retry path).
    with db.Session() as s:
        job = s.query(db.TranslationJob).filter_by(paper_id=paper_id).one()
        job.status = 'partial'
        job.pages[1].status = 'error'
        job.pages[1].error_msg = 'boom'
        s.commit()
    ok, msg = vt.start_translation_job(paper_id, only_pages=[2])
    assert ok and '第 2 页' in msg
    state = vt.get_translation_state(paper_id)
    assert state['pages'][0]['status'] == 'pending'   # was reset by previous force restart, not touched
    assert state['pages'][1]['status'] == 'pending' and state['pages'][1]['error_msg'] is None


def test_start_job_validates_level_pdf_config_and_busy(tmp_path, monkeypatch):
    paper = db.add_paper(title='Overview', level='overview', status='done')
    ok, msg = vt.start_translation_job(paper.id)
    assert not ok and '仅精读级' in msg

    paper2 = db.add_paper(title='No PDF', level='deep_read', status='done')
    ok, msg = vt.start_translation_job(paper2.id)
    assert not ok and '找不到论文 PDF' in msg

    paper_id, _ = _add_deep_read(tmp_path, pages=1)
    monkeypatch.setattr(vt, '_get_vision_config', lambda: {'model': 'deepseek-flash'})
    monkeypatch.setattr(tasks, 'is_running', lambda pid: True)
    ok, msg = vt.start_translation_job(paper_id)
    assert not ok and '后台任务在运行' in msg

    monkeypatch.setattr(tasks, 'is_running', lambda pid: False)
    monkeypatch.setattr(tasks, 'submit', lambda pid, func: True)
    ok, msg = vt.start_translation_job(paper_id, only_pages=[2])
    assert not ok and '超出范围' in msg


def test_stale_jobs_roll_back_after_restart_and_keep_done_pages(tmp_path):
    paper_id, _ = _add_deep_read(tmp_path, pages=3)
    with db.Session() as s:
        job = db.TranslationJob(paper_id=paper_id, status='running', total_pages=3,
                                current_page=2)
        p1 = db.TranslationPage(page_number=1, status='done',
                                blocks_json=json.dumps([{'type': 'paragraph',
                                                         'original': 'a', 'translation': 'b'}]))
        p2 = db.TranslationPage(page_number=2, status='processing')
        p3 = db.TranslationPage(page_number=3, status='pending')
        job.pages = [p1, p2, p3]
        s.add(job)
        s.commit()
    db._reset_stale_translation_jobs()
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'interrupted'
    assert state['current_page'] is None and state['is_active'] is False
    assert '服务重启' in state['error_msg']
    assert state['completed_pages'] == 1 and state['failed_pages'] == 1
    p1, p2, p3 = state['pages']
    assert p1['status'] == 'done' and p1['blocks'][0]['original'] == 'a'
    assert p2['status'] == 'error' and '翻译中断' in p2['error_msg']
    assert p3['status'] == 'pending'


# ──────────────────────────── cross-page seam repair ────────────────────────────

_LONG_INCOMPLETE = (
    'Base model obtains a fixed-length representation vector of user interests by '
    'pooling all the embedding vectors over the user behavior feature group, as '
    'Eq.(1). Apart from the two input embedding vectors, a(·) adds the out'
)


def test_needs_cross_page_repair_detection_is_conservative():
    prev_ok = {'type': 'paragraph', 'original': _LONG_INCOMPLETE}
    curr_ok = {'type': 'paragraph', 'original': 'product of them to feed into the next layer.'}
    assert vt.needs_cross_page_repair(prev_ok, curr_ok) is True
    # Continuation punctuation or hyphen split is accepted.
    assert vt.needs_cross_page_repair(prev_ok, {'type': 'paragraph', 'original': ', and then...'})
    # Complete previous sentence: don't merge.
    complete = dict(prev_ok, original=_LONG_INCOMPLETE + '.')
    assert vt.needs_cross_page_repair(complete, curr_ok) is False
    complete_quote = dict(prev_ok, original=_LONG_INCOMPLETE + '.”')
    assert vt.needs_cross_page_repair(complete_quote, curr_ok) is False
    # Short headings / non-paragraphs / uppercase new paragraph / already repaired.
    assert vt.needs_cross_page_repair(
        {'type': 'paragraph', 'original': '4.3 The structure of Deep Interest Network'},
        curr_ok,
    ) is False
    assert vt.needs_cross_page_repair(
        {'type': 'formula', 'original': _LONG_INCOMPLETE}, curr_ok
    ) is False
    assert vt.needs_cross_page_repair(
        prev_ok, {'type': 'paragraph', 'original': 'Product of them starts a new sentence.'}
    ) is False
    assert vt.needs_cross_page_repair(
        dict(prev_ok, cross_page=True), curr_ok
    ) is False
    assert vt.needs_cross_page_repair(None, curr_ok) is False


def test_repair_cross_page_boundary_sends_two_images_and_validates_single_block(monkeypatch, fake_vision_config):
    requested = []
    response = {
        'content': '[原文段落]\nApart from the two input vectors, a(·) adds the ' \
                   'out product of them to the next layer.\n[中文翻译]\n' \
                   '除了两个输入向量外，a(·)还加入它们乘积送入下一层。',
        'finish_reason': 'stop',
        'usage': {'prompt_tokens': 2103, 'completion_tokens': 78,
                  'reasoning_tokens': 0, 'api_calls': 1},
    }

    def fake_multi(images, cfg, prompt):
        requested.append((images, prompt))
        return response

    monkeypatch.setattr(vt, 'render_page_png', lambda pdf, n: f'png-{n}'.encode())
    monkeypatch.setattr(vt, '_request_vision_multi', fake_multi)
    result = vt.repair_cross_page_boundary('/tmp/x.pdf', 4, 5)
    assert requested[0][0] == [b'png-4', b'png-5']
    assert '只输出这一个跨页段落' in requested[0][1]
    assert result['attempts'] == 1
    assert result['usage']['api_calls'] == 1
    assert result['usage']['prompt_tokens'] == 2103
    block = result['block']
    assert block['type'] == 'paragraph'
    assert block['cross_page'] is True and block['pages'] == [4, 5]
    assert 'out product' in block['original'] and '还加入' in block['translation']


def test_repair_uses_given_fragments_and_rejects_trimmed_rewrite(monkeypatch, fake_vision_config):
    prev_fragment = _LONG_INCOMPLETE
    curr_fragment = ('product of them to feed into the subsequent network, which is '
                     'an explicit knowledge to help relevance modeling.')
    good = '[原文段落]\n' + prev_fragment + ' ' + curr_fragment + '\n[中文翻译]\n' \
           '完整且保留全部前页内容的中文译文。'
    # This is the real regression observed once: the model started at "In this way"
    # and silently dropped the earlier "where {e...}" part of the boundary paragraph.
    trimmed = '[原文段落]\nApart from the two input embedding vectors, a(·) adds the ' \
              'out product of them to feed into the subsequent network, which is an ' \
              'explicit knowledge to help relevance modeling.\n[中文翻译]\n被截短的中文译文。'
    responses = [
        {'content': trimmed, 'finish_reason': 'stop',
         'usage': {'prompt_tokens': 2500, 'completion_tokens': 80,
                   'reasoning_tokens': 0, 'api_calls': 1}},
        {'content': good, 'finish_reason': 'stop',
         'usage': {'prompt_tokens': 2500, 'completion_tokens': 90,
                   'reasoning_tokens': 0, 'api_calls': 1}},
    ]
    prompts = []

    def fake_multi(images, cfg, prompt):
        prompts.append(prompt)
        return responses.pop(0)

    monkeypatch.setattr(vt, 'render_page_png', lambda pdf, n: b'png')
    monkeypatch.setattr(vt, '_request_vision_multi', fake_multi)
    result = vt.repair_cross_page_boundary(
        '/tmp/x.pdf', 1, 2, prev_fragment=prev_fragment,
        curr_fragment=curr_fragment, max_attempts=2,
    )
    assert len(prompts) == 2
    assert prev_fragment in prompts[0] and curr_fragment in prompts[0]
    assert '不得截掉开头' in prompts[0]
    assert result['attempts'] == 2
    assert result['usage']['api_calls'] == 2
    assert result['usage']['completion_tokens'] == 170
    assert result['block']['original'].startswith('Base model obtains')
    assert result['block']['original'].endswith('relevance modeling.')
    assert result['block']['cross_page'] is True


def test_worker_repairs_boundary_merges_into_previous_page_and_records_usage(tmp_path, monkeypatch):
    paper_id, _ = _add_deep_read(tmp_path, pages=2)
    _create_job(paper_id, ['pending', 'pending'])
    monkeypatch.setattr(vt, 'render_page_png', lambda pdf, n: f'png-{n}'.encode())
    monkeypatch.setattr(vt, 'extract_page_figure_assets', lambda *a, **k: {})

    def fake_translate(png, page_no=None, **kwargs):
        if page_no == 1:
            blocks = [
                {'type': 'paragraph', 'original': 'Complete intro paragraph.',
                 'translation': '完整开头段。'},
                {'type': 'paragraph', 'original': _LONG_INCOMPLETE,
                 'translation': '这是被分页截断的段落前半部分，句子停在 the out'},
            ]
        else:
            blocks = [
                {'type': 'paragraph',
                 'original': 'product of them to feed into the subsequent network.',
                 'translation': '它们的乘积，送入后续网络。'},
                {'type': 'paragraph', 'original': 'Another complete paragraph.',
                 'translation': '另一个完整段落。'},
            ]
        return _success(page_no, blocks=blocks)

    monkeypatch.setattr(vt, 'translate_page_image', fake_translate)
    repair_calls = []

    def fake_repair(pdf, prev_no, page_no, **kwargs):
        repair_calls.append((prev_no, page_no))
        assert kwargs['prev_fragment'] == _LONG_INCOMPLETE
        assert kwargs['curr_fragment'].startswith('product of them')
        block = {
            'type': 'paragraph',
            'original': 'Apart from the two input embedding vectors, a(·) adds the '
                        'out product of them to feed into the subsequent network.',
            'translation': '除了两个输入嵌入向量外，a(·)还加入它们的乘积并送入后续网络。',
            'cross_page': True, 'pages': [prev_no, page_no],
        }
        return {
            'block': block,
            'usage': {'prompt_tokens': 2000, 'completion_tokens': 80,
                      'reasoning_tokens': 0, 'api_calls': 1},
            'attempts': 1, 'elapsed_ms': 500,
        }

    monkeypatch.setattr(vt, 'repair_cross_page_boundary', fake_repair)
    vt.run_translation_job(paper_id)
    assert repair_calls == [(1, 2)]
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'done' and state['completed_pages'] == 2
    p1, p2 = state['pages']
    # Page 1 keeps its intro and now ends with the merged, full cross-page paragraph.
    assert len(p1['blocks']) == 2
    assert p1['blocks'][0]['original'] == 'Complete intro paragraph.'
    merged = p1['blocks'][1]
    assert merged['cross_page'] is True and merged['pages'] == [1, 2]
    assert 'out product' in merged['original'] and '还加入' in merged['translation']
    # Page 2's first fragment was absorbed into page 1; only its second paragraph remains.
    assert len(p2['blocks']) == 1
    assert p2['blocks'][0]['original'] == 'Another complete paragraph.'
    # Repair cost is accounted on the page that triggered it.
    assert p2['api_calls'] == 1 + 1
    assert p2['attempts'] == 1 + 1
    assert p2['prompt_tokens'] == 200 + 2000
    assert p2['completion_tokens'] == 100 + 80
    assert p2['elapsed_ms'] == 246 + 500
    assert state['prompt_tokens'] == 100 + 2200


def test_worker_keeps_fragments_when_boundary_repair_fails(tmp_path, monkeypatch):
    paper_id, _ = _add_deep_read(tmp_path, pages=2)
    _create_job(paper_id, ['pending', 'pending'])
    monkeypatch.setattr(vt, 'render_page_png', lambda pdf, n: b'png')
    monkeypatch.setattr(vt, 'extract_page_figure_assets', lambda *a, **k: {})

    def fake_translate(png, page_no=None, **kwargs):
        if page_no == 1:
            blocks = [{'type': 'paragraph', 'original': _LONG_INCOMPLETE,
                       'translation': '前半段停在 out'}]
        else:
            blocks = [{'type': 'paragraph', 'original': 'product of them to continue.',
                       'translation': '它们的乘积继续。'}]
        return _success(page_no, blocks=blocks)

    monkeypatch.setattr(vt, 'translate_page_image', fake_translate)

    def failing_repair(pdf, prev_no, page_no, **kwargs):
        raise vt.PageTranslationError(
            '跨页修复格式错误', attempts=2,
            usage={'prompt_tokens': 2100, 'completion_tokens': 60,
                   'reasoning_tokens': 0, 'api_calls': 2},
            elapsed_ms=800, fatal=False,
        )

    monkeypatch.setattr(vt, 'repair_cross_page_boundary', failing_repair)
    vt.run_translation_job(paper_id)
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'done' and state['completed_pages'] == 2
    p1, p2 = state['pages']
    assert p1['blocks'][0]['original'] == _LONG_INCOMPLETE
    assert p2['blocks'][0]['original'] == 'product of them to continue.'
    assert p2['api_calls'] == 3              # 1 page call + 2 failed repair attempts
    assert p2['prompt_tokens'] == 200 + 2100
    assert p2['completion_tokens'] == 100 + 60


def test_retrying_failed_middle_page_repairs_seam_with_already_done_next_page(tmp_path, monkeypatch):
    """If page 2 failed earlier, page 3 may already be done. Retrying only page 2
    must also repair the 2→3 boundary instead of leaving that paragraph split."""
    paper_id, _ = _add_deep_read(tmp_path, pages=3)
    page1_blocks = [{'type': 'paragraph', 'original': 'Page one ends with a complete sentence.',
                     'translation': '第一页完整结束。'}]
    page3_blocks = [
        {'type': 'paragraph',
         'original': 'product of them to feed into the subsequent network.',
         'translation': '它们的乘积送入后续网络。'},
        {'type': 'paragraph', 'original': 'Final complete paragraph.',
         'translation': '最后的完整段落。'},
    ]
    with db.Session() as s:
        job = db.TranslationJob(paper_id=paper_id, status='pending', total_pages=3)
        job.pages = [
            db.TranslationPage(page_number=1, status='done',
                               blocks_json=json.dumps(page1_blocks, ensure_ascii=False)),
            db.TranslationPage(page_number=2, status='pending'),
            db.TranslationPage(page_number=3, status='done',
                               blocks_json=json.dumps(page3_blocks, ensure_ascii=False)),
        ]
        s.add(job)
        s.commit()

    monkeypatch.setattr(vt, 'render_page_png', lambda pdf, n: b'png')
    monkeypatch.setattr(vt, 'extract_page_figure_assets', lambda *a, **k: {})
    translated_pages = []

    def fake_translate(png, page_no=None, **kwargs):
        translated_pages.append(page_no)
        return _success(page_no, blocks=[
            {'type': 'paragraph', 'original': 'Page two starts a fresh paragraph.',
             'translation': '第二页开始一个新段落。'},
            {'type': 'paragraph', 'original': _LONG_INCOMPLETE,
             'translation': '第二页末尾被截断，停在 the out'},
        ])

    monkeypatch.setattr(vt, 'translate_page_image', fake_translate)
    repair_calls = []

    def fake_repair(pdf, prev_no, page_no, **kwargs):
        repair_calls.append((prev_no, page_no, kwargs))
        return {
            'block': {
                'type': 'paragraph',
                'original': _LONG_INCOMPLETE + ' product of them to feed into the subsequent network.',
                'translation': '合并后的完整跨页段落，补全了 the out 与后续内容。',
                'cross_page': True, 'pages': [prev_no, page_no],
            },
            'usage': {'prompt_tokens': 2000, 'completion_tokens': 80,
                      'reasoning_tokens': 0, 'api_calls': 1},
            'attempts': 1, 'elapsed_ms': 500,
        }

    monkeypatch.setattr(vt, 'repair_cross_page_boundary', fake_repair)
    vt.run_translation_job(paper_id)
    assert translated_pages == [2]                    # only the failed page is re-translated
    assert len(repair_calls) == 1
    prev_no, next_no, kwargs = repair_calls[0]
    assert (prev_no, next_no) == (2, 3)
    assert kwargs['prev_fragment'] == _LONG_INCOMPLETE
    assert kwargs['curr_fragment'].startswith('product of them')
    state = vt.get_translation_state(paper_id)
    assert state['status'] == 'done' and state['completed_pages'] == 3
    p1, p2, p3 = state['pages']
    assert p1['blocks'] == page1_blocks
    assert p2['blocks'][0]['original'] == 'Page two starts a fresh paragraph.'
    assert p2['blocks'][1]['cross_page'] is True and p2['blocks'][1]['pages'] == [2, 3]
    assert len(p3['blocks']) == 1 and p3['blocks'][0]['original'] == 'Final complete paragraph.'
    assert p2['api_calls'] == 2                         # page call + seam repair
    assert p2['prompt_tokens'] == 200 + 2000 and p2['completion_tokens'] == 100 + 80


# ──────────────────────────── figure extraction / cleanup ────────────────────────────

def test_extract_vector_figure_crops_graphics_labels_not_caption(tmp_path):
    pdf = tmp_path / 'vector.pdf'
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    shape = page.new_shape()
    shape.draw_line((80, 180), (300, 180))
    shape.draw_line((80, 180), (80, 80))
    shape.draw_rect(pymupdf.Rect(140, 100, 220, 150))
    shape.finish(color=(0, 0, 0), fill=(0.8, 0.8, 1))
    shape.commit()
    page.insert_text((100, 210), 'Figure 1: Demo vector caption.', fontsize=10)
    # Table caption must not be treated as a figure.
    page.insert_text((80, 500), 'Table 1: Demo table caption.', fontsize=10)
    doc.save(str(pdf))
    doc.close()

    out_dir = tmp_path / 'assets'
    result = vt.extract_page_figure_assets(str(pdf), 999, 1, out_dir=str(out_dir))
    assert result == {1: '/figures/999/page1_figure1.png'}
    file = out_dir / 'page1_figure1.png'
    assert file.exists() and file.read_bytes().startswith(b'\x89PNG')
    pix = pymupdf.Pixmap(str(file))
    assert pix.width > 300 and pix.height > 100


def test_attach_figures_only_matches_figure_captions():
    blocks = [
        {'type': 'figure_caption', 'original': 'Figure 2: Arch.', 'translation': '图2'},
        {'type': 'figure_caption', 'original': 'Table 1: Metrics.', 'translation': '表1'},
        {'type': 'paragraph', 'original': 'Figure 2 shows...', 'translation': '...'},
        {'type': 'figure_caption', 'original': 'Fig. 1: Scatter.', 'translation': '图1'},
    ]
    vt.attach_figures_to_blocks(blocks, {1: '/figures/9/a.png', 2: '/figures/9/b.png'})
    assert blocks[0]['image_url'] == '/figures/9/b.png'
    assert 'image_url' not in blocks[1]
    assert 'image_url' not in blocks[2]
    assert blocks[3]['image_url'] == '/figures/9/a.png'


def test_delete_paper_removes_translation_job_pages_and_assets(tmp_path, monkeypatch):
    paper_id, _ = _add_deep_read(tmp_path, pages=1)
    _create_job(paper_id, ['done'])
    monkeypatch.setattr(db, 'FIGURE_DIR', str(tmp_path / 'figures'))
    asset_dir = vt._paper_figure_dir(paper_id)
    os.makedirs(asset_dir, exist_ok=True)
    open(os.path.join(asset_dir, 'page1_figure1.png'), 'wb').write(b'png')
    assert db.delete_paper(paper_id) is True
    assert vt.get_translation_state(paper_id) is None
    assert not os.path.exists(asset_dir)
    with db.Session() as s:
        assert s.query(db.TranslationPage).count() == 0
