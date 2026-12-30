"""Batch add papers by arXiv ID.

Every identifier is handed to ``core.quick_add.confirm_quick_add()`` -- the same
entry point behind the discover page's 「识别并获取英文原文后写入数据库」 button --
so a batch-added row is indistinguishable from a singly added one: official
English metadata in the English columns, ``level='overview'``, ``status='idle'``,
no PDF download and no background task.

The loop runs in a daemon thread and publishes an in-memory job snapshot that
the library page polls for per-identifier progress. Jobs are not persisted:
after a server restart the report is lost, but rows already written stay.
"""
import logging
import threading
import time
import uuid
from typing import Dict, List, Optional

from core.arxiv import normalize_arxiv_id
from core.db import get_paper_by_arxiv_id
from core.quick_add import confirm_quick_add

logger = logging.getLogger(__name__)

MAX_BATCH_SIZE = 100
INTER_REQUEST_DELAY = 0.5  # seconds between arXiv requests
RETRY_BACKOFF = 3.0        # seconds to wait before retrying one identifier

_jobs: Dict[str, dict] = {}
_lock = threading.Lock()


def _clean_ids(raw_ids) -> List[str]:
    """Normalise and de-duplicate identifiers, preserving first-seen order."""
    ids: List[str] = []
    seen = set()
    for raw in raw_ids or []:
        clean = normalize_arxiv_id(raw or '')
        if clean and clean not in seen:
            seen.add(clean)
            ids.append(clean)
    return ids


def _new_job(ids: List[str], job_id: Optional[str] = None) -> dict:
    return {
        'job_id': job_id or uuid.uuid4().hex,
        'total': len(ids),
        'done': 0,
        'current_id': None,
        'results': [],
        'created': 0,
        'duplicate': 0,
        'failed': 0,
        'finished': False,
    }


def _store(job: dict) -> None:
    with _lock:
        _jobs[job['job_id']] = job


def get_batch_job(job_id: str) -> Optional[dict]:
    """A snapshot of the job, safe to hand to the UI."""
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return None
        return {**job, 'results': [dict(row) for row in job['results']]}


def _title_for(arxiv_id: str) -> Optional[str]:
    try:
        paper = get_paper_by_arxiv_id(arxiv_id)
    except Exception:
        return None
    return paper['title'] if paper else None


def _add_one(arxiv_id: str) -> dict:
    """Write one paper through the single-add path, retrying once on failure."""
    result = confirm_quick_add(arxiv_id, None, None)
    if result.get('status') == 'error':
        # arXiv rate limits and transient network errors both surface here as a
        # generic error, so retry once unconditionally rather than pattern
        # matching on message text.
        time.sleep(RETRY_BACKOFF)
        result = confirm_quick_add(arxiv_id, None, None)
    return result


def run_batch_add(raw_ids, job_id: Optional[str] = None) -> dict:
    """Run the batch synchronously and return the final job snapshot.

    A failing identifier is recorded and the loop continues, so one bad ID
    never costs the rest of the batch.
    """
    ids = _clean_ids(raw_ids)
    job = _new_job(ids, job_id)
    _store(job)

    for index, arxiv_id in enumerate(ids):
        if index:
            time.sleep(INTER_REQUEST_DELAY)
        with _lock:
            job['current_id'] = arxiv_id

        try:
            result = _add_one(arxiv_id)
        except Exception as exc:  # confirm_quick_add handles its own errors
            logger.exception('批量子任务异常: %s', arxiv_id)
            result = {'status': 'error', 'message': str(exc)}

        status = result.get('status') or 'error'
        row = {
            'arxiv_id': arxiv_id,
            'status': status,
            'paper_id': result.get('paper_id'),
            'title': _title_for(arxiv_id),
            'message': result.get('message'),
        }

        with _lock:
            job['results'].append(row)
            job['done'] = len(job['results'])
            job['current_id'] = None
            if status == 'created':
                job['created'] += 1
            elif status == 'duplicate':
                job['duplicate'] += 1
            else:
                job['failed'] += 1

    with _lock:
        job['finished'] = True
    return get_batch_job(job['job_id'])


def start_batch_add(raw_ids) -> dict:
    """Validate the identifier list and run it in a background daemon thread."""
    ids = _clean_ids(raw_ids)
    if not ids:
        return {'status': 'error', 'total': 0, 'job_id': None,
                'message': '未识别到任何有效的 arXiv ID'}
    if len(ids) > MAX_BATCH_SIZE:
        return {'status': 'error', 'total': len(ids), 'job_id': None,
                'message': '单次最多 {} 个 arXiv ID，本次收到 {} 个'.format(
                    MAX_BATCH_SIZE, len(ids))}

    job = _new_job(ids)
    _store(job)
    threading.Thread(
        target=run_batch_add, args=(ids, job['job_id']), daemon=True,
    ).start()
    return {'status': 'started', 'job_id': job['job_id'], 'total': len(ids),
            'message': None}
