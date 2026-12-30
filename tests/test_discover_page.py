"""Discover workbench layout and external-link behavior."""
import importlib
from unittest.mock import patch

from dash import html, no_update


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


def test_discover_layout_is_workbench_without_iframe():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')

    components = _walk(discover.layout())
    ids = {getattr(component, 'id', None) for component in components}

    assert 'discover-task-list' in ids
    assert 'discover-share-input' in ids
    assert 'discover-quick-alert' in ids
    assert 'discover-official-add-btn' in ids
    assert 'discover-direct-write-btn' in ids
    assert not any(isinstance(component, html.Iframe) for component in components)


def test_task_link_opens_papers_cool_directly_in_new_tab():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')
    task = {
        'id': 1,
        'scheduled_date': '2026-07-20',
        'source_date': '2026-07-13',
        'source_url': 'https://papers.cool/arxiv/cs.IR?date=2026-07-13',
        'status': 'pending',
        'handled_at': '',
    }

    components = _walk(discover._build_task_item(task))
    links = [component for component in components if isinstance(component, html.A)]

    assert links[0].href == task['source_url']
    assert links[0].target == '_blank'
    assert links[0].rel == 'noopener noreferrer'
    assert any(
        getattr(component, 'children', None) == task['source_url']
        for component in components
    )


def test_preview_contains_visible_share_url_region():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')
    components = _walk(discover.layout())
    assert any(
        getattr(component, 'id', None) == 'discover-quick-alert'
        for component in components
    )


def test_task_action_ignores_initial_render_without_trigger_value():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')

    with patch.object(discover, 'transition_tracking_task') as transition:
        result = discover._apply_task_action({'type': 'discover-task-complete', 'index': 1}, 0, 7)

    assert result == (no_update, no_update)
    transition.assert_not_called()


def test_task_action_advances_only_on_real_clicks():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')

    with patch.object(discover, 'transition_tracking_task', return_value=True) as transition:
        result = discover._apply_task_action({'type': 'discover-task-complete', 'index': 1}, 1, 7)

    assert result == (8, None)
    transition.assert_called_once_with(1, 'completed')


def test_quick_add_buttons_route_to_correct_actions():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')

    with patch.object(
        discover,
        'direct_quick_add_official',
        return_value={'status': 'created', 'paper_id': 1},
    ) as official, patch.object(
        discover,
        'direct_quick_add',
        return_value={'status': 'created', 'paper_id': 2},
    ) as direct:
        official_result = discover._apply_quick_add_action('discover-official-add-btn', 'RAW OFFICIAL')
        direct_result = discover._apply_quick_add_action('discover-direct-write-btn', 'RAW DIRECT')

    official.assert_called_once_with('RAW OFFICIAL')
    direct.assert_called_once_with('RAW DIRECT')
    assert official_result[0].color == 'success'
    assert direct_result[0].color == 'success'


def test_apply_backfill_rejects_invalid_days():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')

    with patch.object(discover, 'ensure_recent_tracking_tasks') as backfill:
        result = discover._apply_backfill(None, 0)
        assert result[0] is no_update
        assert result[1].color == 'warning'
        backfill.assert_not_called()

    with patch.object(discover, 'ensure_recent_tracking_tasks') as backfill:
        result = discover._apply_backfill(0, 0)
        assert result[0] is no_update
        assert result[1].color == 'warning'
        backfill.assert_not_called()


def test_apply_backfill_adds_tasks_and_refreshes():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')

    with patch.object(discover, 'ensure_recent_tracking_tasks', return_value=5) as backfill:
        next_refresh, alert = discover._apply_backfill(90, 0)

    assert next_refresh == 1
    assert alert.color == 'success'
    backfill.assert_called_once_with(limit=90)


def test_apply_backfill_reports_no_new_tasks():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')

    with patch.object(discover, 'ensure_recent_tracking_tasks', return_value=0) as backfill:
        next_refresh, alert = discover._apply_backfill(90, 3)

    assert next_refresh == 4
    assert alert.color == 'info'


from core.tracking import SOURCE_KEY


def test_discover_layout_has_history_grid_and_backfill():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')

    ids = {getattr(c, 'id', None) for c in _walk(discover.layout())}
    assert 'discover-history-grid' in ids
    assert 'discover-backfill-btn' in ids
    assert 'discover-backfill-days' in ids
    assert 'discover-backfill-alert' in ids


def test_refresh_history_view_populates_grid_and_hides_cards():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')
    rows = [{'id': 1, 'status': 'completed', 'scheduled_date': '2026-07-20',
             'source_date': '2026-07-13', 'source_url': 'https://x', 'handled_at': ''}]

    with patch.object(discover, 'tracking_task_stats',
                      return_value={'pending': 0, 'overdue': 0}), \
         patch.object(discover, 'list_tracking_tasks', return_value=rows) as lt:
        stats_children, list_children, list_style, row_data, grid_style = \
            discover.refresh_dashboard(0, 'history')

    assert list_style == {'display': 'none'}
    assert grid_style == {'height': '60vh', 'display': 'block'}
    assert row_data == rows
    lt.assert_called_once_with(
        statuses=['completed', 'skipped'], source_key=SOURCE_KEY, limit=None
    )


def test_refresh_pending_view_keeps_cards_and_hides_grid():
    importlib.import_module('app')
    discover = importlib.import_module('pages.discover')

    with patch.object(discover, 'tracking_task_stats',
                      return_value={'pending': 0, 'overdue': 0}), \
         patch.object(discover, 'list_tracking_tasks', return_value=[]) as lt:
        stats_children, list_children, list_style, row_data, grid_style = \
            discover.refresh_dashboard(0, 'pending')

    assert list_style == {'display': 'block'}
    assert grid_style == {'height': '60vh', 'display': 'none'}
    assert row_data == []
    lt.assert_called_once_with(
        statuses=['pending'], source_key=SOURCE_KEY, limit=None
    )
