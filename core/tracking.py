"""Date rules for the fixed papers.cool cs.IR tracking source."""
import datetime
from typing import List, Optional

from core.db import create_tracking_tasks_if_missing

SOURCE_KEY = 'papers_cool_cs_ir'
SOURCE_URL_TEMPLATE = 'https://papers.cool/arxiv/cs.IR?date={source_date}'
BACKFILL_LIMIT = 30


def recent_scheduled_dates(today: Optional[datetime.date] = None,
                           limit: int = BACKFILL_LIMIT) -> List[datetime.date]:
    if limit < 1:
        return []
    current = today or datetime.date.today()
    dates = []
    while len(dates) < limit:
        if current.weekday() < 5:
            dates.append(current)
        current -= datetime.timedelta(days=1)
    dates.reverse()
    return dates


def build_task_payload(scheduled_date: datetime.date) -> dict:
    source_date = scheduled_date - datetime.timedelta(days=7)
    return {
        'source_key': SOURCE_KEY,
        'scheduled_date': scheduled_date,
        'source_date': source_date,
        'source_url': SOURCE_URL_TEMPLATE.format(
            source_date=source_date.isoformat()
        ),
    }


def ensure_recent_tracking_tasks(today: Optional[datetime.date] = None,
                                 limit: int = BACKFILL_LIMIT) -> int:
    task_rows = [
        build_task_payload(day)
        for day in recent_scheduled_dates(today=today, limit=limit)
    ]
    return create_tracking_tasks_if_missing(task_rows)
