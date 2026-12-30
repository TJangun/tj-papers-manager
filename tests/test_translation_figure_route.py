"""Serving cropped original figures for AI-translated deep-read papers."""
import importlib

import core.db as db


def test_translation_figure_route_serves_only_existing_paper_assets(tmp_path, monkeypatch):
    app_module = importlib.import_module('app')
    paper = db.add_paper(title='Figure Route', level='deep_read', status='done')
    monkeypatch.setattr(app_module, 'FIGURE_DIR', str(tmp_path))
    folder = tmp_path / f'paper_{paper.id}'
    folder.mkdir()
    png = b'\x89PNG\r\n\x1a\n' + b'fake-png-body'
    (folder / 'page1_figure1.png').write_bytes(png)

    client = app_module.app.server.test_client()
    ok = client.get(f'/figures/{paper.id}/page1_figure1.png')
    assert ok.status_code == 200
    assert ok.data == png
    assert ok.headers['Content-Type'].startswith('image/png')
    assert client.get(f'/figures/{paper.id}/missing.png').status_code == 404
    assert client.get('/figures/999999/page1_figure1.png').status_code == 404
    assert client.get(f'/figures/{paper.id}/../{paper.id}/x.png').status_code == 404
