"""The Unpaywall contact address must be configurable from the settings page."""
import importlib

import pytest

from core.config import get_unpaywall_email, save_config


def _walk(component):
    if component is None:
        return []
    items = [component]
    children = getattr(component, 'children', None)
    if isinstance(children, (list, tuple)):
        for child in children:
            items.extend(_walk(child))
    elif children is not None:
        items.extend(_walk(children))
    return items


@pytest.fixture
def settings():
    importlib.import_module('app')
    return importlib.import_module('pages.settings')


def test_settings_layout_exposes_the_unpaywall_email_field(settings):
    ids = {getattr(component, 'id', None) for component in _walk(settings.layout())}

    assert 'cfg-unpaywall-email' in ids
    assert 'cfg-unpaywall-save-btn' in ids


def test_saving_trims_and_stores_the_email(settings, monkeypatch):
    saved = {}
    monkeypatch.setattr(settings, 'load_config', lambda: {'llm': {}})
    monkeypatch.setattr(settings, 'save_config', lambda cfg: saved.update(cfg))

    settings.save_unpaywall_email(1, '  me@example.org  ')

    assert saved['unpaywall_email'] == 'me@example.org'


def test_saving_a_blank_email_clears_it(settings, monkeypatch):
    saved = {}
    monkeypatch.setattr(settings, 'load_config',
                        lambda: {'unpaywall_email': 'old@example.org'})
    monkeypatch.setattr(settings, 'save_config', lambda cfg: saved.update(cfg))

    settings.save_unpaywall_email(1, '   ')

    assert saved['unpaywall_email'] == ''


def test_get_unpaywall_email_reads_the_config_file(tmp_path, monkeypatch):
    monkeypatch.setattr('core.config.CONFIG_PATH', str(tmp_path / 'config.json'))

    assert get_unpaywall_email() is None

    save_config({'unpaywall_email': 'me@example.org'})
    assert get_unpaywall_email() == 'me@example.org'

    save_config({'unpaywall_email': '   '})
    assert get_unpaywall_email() is None
