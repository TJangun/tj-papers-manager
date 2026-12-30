"""Regression tests for s.query(Paper) NameError fixes in discover.py and reader.py.

These tests exercise the specific callback helpers that contained bare `Paper`
references after the Session-alias-to-module-qualified conversion. They will
raise NameError if `s.query(Paper)` is ever re-introduced in the covered code paths.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _allow_pages_import(monkeypatch):
    """Mock dash.register_page so pages modules can be imported without a Dash app."""
    monkeypatch.setattr('dash.register_page', lambda *a, **kw: None)


class TestReaderAddTag:
    """Verify add_tag callback uses db.Paper, not bare Paper."""

    def test_add_tag_does_not_raise_nameerror(self, monkeypatch):
        _allow_pages_import(monkeypatch)

        from core.db import add_paper, get_paper_detail
        from pages.reader import add_tag

        paper = add_paper(
            title='Test Paper For Tags',
            level='overview',
            status='idle',
            tags=json.dumps([], ensure_ascii=False),
        )
        paper_id_int = paper.id

        # Calling add_tag directly exercises s.query(db.Paper).get(paper_id)
        result = add_tag(1, 0, 'machine-learning', paper_id_int, 0)

        # Should return (new_refresh, '') tuple
        assert result is not None
        assert isinstance(result, tuple)
        assert len(result) == 2

        # Verify the tag was actually added
        detail = get_paper_detail(paper_id_int)
        assert 'machine-learning' in detail['tags']


class TestReaderDelTag:
    """Verify del_tag callback uses db.Paper, not bare Paper."""

    def test_del_tag_does_not_raise_nameerror(self, monkeypatch):
        _allow_pages_import(monkeypatch)

        # Set the Dash callback context so ctx.triggered_id is available.
        # dash.ctx reads triggered_id from a contextvars.ContextVar via
        # the triggered_inputs key (must be an AttributeDict for getattr access).
        from dash._callback_context import context_value
        from dash._utils import AttributeDict

        ctx_obj = AttributeDict(triggered_inputs=[
            {
                'prop_id': '{"type":"tag-del","index":"ml"}.n_clicks',
                'value': 1,
            }
        ])
        token = context_value.set(ctx_obj)

        from core.db import add_paper, get_paper_detail
        from pages.reader import del_tag

        paper = add_paper(
            title='Test Paper For Tag Del',
            level='overview',
            status='idle',
            tags=json.dumps(['ml', 'ir'], ensure_ascii=False),
        )
        paper_id_int = paper.id

        # n_clicks_list must have at least one truthy element to pass the guard
        result = del_tag([1], paper_id_int, 0)

        # Should return new refresh value (int), not NameError
        assert result is not None

        # Verify the tag was actually removed
        detail = get_paper_detail(paper_id_int)
        assert 'ml' not in detail['tags']

        # Restore context (best-effort cleanup)
        context_value.reset(token)


class TestSourceLevelVerifyDbPaper:
    """Belt-and-suspenders: assert no bare s.query(Paper) in discover or reader."""

    @pytest.mark.parametrize('file_path', [
        os.path.join(os.path.dirname(os.path.dirname(__file__)), 'pages', 'discover.py'),
        os.path.join(os.path.dirname(os.path.dirname(__file__)), 'pages', 'reader.py'),
    ])
    def test_no_bare_paper_in_session_query(self, file_path):
        """Ensure neither file contains s.query(Paper) (without db. prefix)."""
        import re
        with open(file_path, 'r') as f:
            source = f.read()

        # Match s.query(Paper) that is NOT s.query(db.Paper)
        bare_pattern = re.findall(r's\.query\(Paper\)', source)
        assert len(bare_pattern) == 0, (
            f'{os.path.basename(file_path)} still contains bare '
            f's.query(Paper): {bare_pattern}'
        )
