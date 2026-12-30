"""Fixed cs.IR tracking schedule and idempotent backfill."""
import datetime

from core.db import list_tracking_tasks, transition_tracking_task
from core.tracking import (
    SOURCE_KEY,
    build_task_payload,
    ensure_recent_tracking_tasks,
    recent_scheduled_dates,
)


def test_weekday_includes_today_and_returns_chronological_dates():
    dates = recent_scheduled_dates(datetime.date(2026, 7, 20), limit=3)
    assert dates == [
        datetime.date(2026, 7, 16),
        datetime.date(2026, 7, 17),
        datetime.date(2026, 7, 20),
    ]


def test_weekend_uses_friday_as_latest_occurrence():
    saturday = recent_scheduled_dates(datetime.date(2026, 7, 18), limit=2)
    sunday = recent_scheduled_dates(datetime.date(2026, 7, 19), limit=2)
    expected = [datetime.date(2026, 7, 16), datetime.date(2026, 7, 17)]
    assert saturday == expected
    assert sunday == expected


def test_payload_uses_seven_natural_days_earlier():
    payload = build_task_payload(datetime.date(2026, 7, 20))
    assert payload == {
        'source_key': SOURCE_KEY,
        'scheduled_date': datetime.date(2026, 7, 20),
        'source_date': datetime.date(2026, 7, 13),
        'source_url': 'https://papers.cool/arxiv/cs.IR?date=2026-07-13',
    }


def test_backfill_creates_latest_thirty_occurrences_once():
    assert ensure_recent_tracking_tasks(
        datetime.date(2026, 7, 20)
    ) == 30
    assert ensure_recent_tracking_tasks(
        datetime.date(2026, 7, 20)
    ) == 0

    tasks = list_tracking_tasks(statuses=['pending'], source_key=SOURCE_KEY)
    assert len(tasks) == 30
    assert tasks[-1]['scheduled_date'] == '2026-07-20'
    assert all(
        datetime.date.fromisoformat(task['scheduled_date']).weekday() < 5
        for task in tasks
    )


def test_backfill_custom_limit_creates_exactly_n_pending_tasks():
    assert ensure_recent_tracking_tasks(
        datetime.date(2026, 7, 20), limit=5
    ) == 5
    tasks = list_tracking_tasks(statuses=['pending'], source_key=SOURCE_KEY)
    assert len(tasks) == 5


def test_backfill_custom_limit_is_idempotent():
    assert ensure_recent_tracking_tasks(
        datetime.date(2026, 7, 20), limit=5
    ) == 5
    assert ensure_recent_tracking_tasks(
        datetime.date(2026, 7, 20), limit=5
    ) == 0
    assert ensure_recent_tracking_tasks(
        datetime.date(2026, 7, 20), limit=9
    ) == 4


def test_backfill_does_not_modify_completed_or_skipped_tasks():
    ensure_recent_tracking_tasks(datetime.date(2026, 7, 20), limit=3)
    tasks = list_tracking_tasks(statuses=['pending'], source_key=SOURCE_KEY)
    completed_id = tasks[0]['id']
    skipped_id = tasks[1]['id']

    assert transition_tracking_task(completed_id, 'completed') is True
    assert transition_tracking_task(skipped_id, 'skipped') is True

    # 再次回刷同一窗口不得复活或改写已完成/跳过
    assert ensure_recent_tracking_tasks(
        datetime.date(2026, 7, 20), limit=3
    ) == 0

    terminal = list_tracking_tasks(
        statuses=['completed', 'skipped'], source_key=SOURCE_KEY
    )
    status_by_id = {t['id']: t['status'] for t in terminal}
    assert status_by_id[completed_id] == 'completed'
    assert status_by_id[skipped_id] == 'skipped'
    assert len(list_tracking_tasks(statuses=['pending'], source_key=SOURCE_KEY)) == 1
