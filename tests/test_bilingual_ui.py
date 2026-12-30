"""Bilingual title wiring in library grid and reader header."""
import importlib


def _text_values(component):
    if component is None:
        return []
    if isinstance(component, str):
        return [component]
    values = []
    children = getattr(component, 'children', None)
    if isinstance(children, (list, tuple)):
        for child in children:
            values.extend(_text_values(child))
    elif children is not None:
        values.extend(_text_values(children))
    return values


def test_library_title_column_uses_bilingual_renderer():
    importlib.import_module('app')
    library = importlib.import_module('pages.library')
    title_column = next(
        column for column in library.COLUMN_DEFS if column.get('field') == 'title'
    )
    assert title_column['cellRenderer'] == 'BilingualTitle'


def test_reader_title_bar_shows_english_then_optional_chinese():
    importlib.import_module('app')
    reader = importlib.import_module('pages.reader')
    paper = {
        'title': 'Official English Title',
        'title_zh': '中文副标题',
        'level': 'overview',
        'status': 'idle',
        'rating': 0,
    }

    values = _text_values(reader._build_title_bar(paper))

    assert values.index('Official English Title') < values.index('中文副标题')


def test_reader_omits_empty_chinese_subtitle():
    importlib.import_module('app')
    reader = importlib.import_module('pages.reader')
    paper = {
        'title': 'English Only',
        'title_zh': None,
        'level': 'overview',
        'status': 'idle',
        'rating': 0,
    }

    values = _text_values(reader._build_title_bar(paper))

    assert values.count('English Only') == 1
    assert '' not in values
