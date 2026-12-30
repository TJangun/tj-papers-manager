"""Tracking task persistence and terminal state transitions."""
import datetime

from core.db import (
    create_tracking_tasks_if_missing,
    list_tracking_tasks,
    tracking_task_stats,
    transition_tracking_task,
)

SOURCE_KEY = 'papers_cool_cs_ir'


def _row(day):
    source_day = day - datetime.timedelta(days=7)
    return {
        'source_key': SOURCE_KEY,
        'scheduled_date': day,
        'source_date': source_day,
        'source_url': (
            'https://papers.cool/arxiv/cs.IR?date=' + source_day.isoformat()
        ),
    }


def test_create_tracking_tasks_if_missing_is_idempotent():
    rows = [_row(datetime.date(2026, 7, 17)), _row(datetime.date(2026, 7, 20))]

    assert create_tracking_tasks_if_missing(rows) == 2
    assert create_tracking_tasks_if_missing(rows) == 0

    tasks = list_tracking_tasks(statuses=['pending'], source_key=SOURCE_KEY)
    assert [task['scheduled_date'] for task in tasks] == [
        '2026-07-17', '2026-07-20'
    ]
    assert all(task['status'] == 'pending' for task in tasks)


def test_pending_task_can_be_completed_once():
    create_tracking_tasks_if_missing([_row(datetime.date(2026, 7, 20))])
    task = list_tracking_tasks(statuses=['pending'])[0]

    assert transition_tracking_task(task['id'], 'completed') is True
    assert transition_tracking_task(task['id'], 'skipped') is False

    history = list_tracking_tasks(statuses=['completed', 'skipped'])
    assert history[0]['status'] == 'completed'
    assert history[0]['handled_at']


def test_pending_task_can_be_skipped_and_invalid_state_is_rejected():
    create_tracking_tasks_if_missing([_row(datetime.date(2026, 7, 20))])
    task_id = list_tracking_tasks(statuses=['pending'])[0]['id']

    assert transition_tracking_task(task_id, 'processing') is False
    assert transition_tracking_task(task_id, 'skipped') is True


def test_batch_creation_forces_pending_status():
    row = _row(datetime.date(2026, 7, 20))
    row['status'] = 'processing'
    create_tracking_tasks_if_missing([row])
    assert list_tracking_tasks()[0]['status'] == 'pending'


def test_stats_count_pending_and_overdue_only():
    create_tracking_tasks_if_missing([
        _row(datetime.date(2026, 7, 17)),
        _row(datetime.date(2026, 7, 20)),
    ])
    today_id = list_tracking_tasks(statuses=['pending'])[-1]['id']
    assert transition_tracking_task(today_id, 'completed') is True

    result = tracking_task_stats(
        today=datetime.date(2026, 7, 20), source_key=SOURCE_KEY
    )

    assert result == {'pending': 1, 'overdue': 1}
