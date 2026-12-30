"""
后台任务队列：基于 threading，不依赖 Celery/Redis
同一论文不会重复提交；UI 通过 DB status 轮询进度。
"""
import threading
import logging
from typing import Callable, Dict, Optional, Set

logger = logging.getLogger(__name__)

# 正在运行的 paper_id 集合
_running: Set[int] = set()
_lock = threading.Lock()

# 翻译进度：{paper_id: {current, total, step}}
_progress: Dict[int, dict] = {}
_prog_lock = threading.Lock()


def set_progress(paper_id: int, current: int, total: int, step: str) -> None:
    with _prog_lock:
        _progress[paper_id] = {'current': current, 'total': total, 'step': step}


def get_progress(paper_id: int) -> Optional[dict]:
    with _prog_lock:
        return _progress.get(paper_id)


def clear_progress(paper_id: int) -> None:
    with _prog_lock:
        _progress.pop(paper_id, None)


def _worker(paper_id: int, func: Callable) -> None:
    try:
        func(paper_id)
    except Exception as e:
        logger.error(f'Task worker error for paper {paper_id}: {e}')
    finally:
        with _lock:
            _running.discard(paper_id)
        clear_progress(paper_id)


def submit(paper_id: int, func: Callable) -> bool:
    """
    提交后台任务。
    返回 True 表示已提交，False 表示该论文已有任务在运行。
    """
    with _lock:
        if paper_id in _running:
            return False
        _running.add(paper_id)

    t = threading.Thread(target=_worker, args=(paper_id, func), daemon=True)
    t.start()
    logger.info(f'Task submitted for paper {paper_id}')
    return True


def is_running(paper_id: int) -> bool:
    with _lock:
        return paper_id in _running


def running_count() -> int:
    with _lock:
        return len(_running)


def _extract_all_for_browse(paper_id: int) -> None:
    """Lazy import of the card pipeline.

    ``core.extractor`` pulls in PyMuPDF, which is heavy and must not be imported
    at app boot. Keeping it behind this thin wrapper also gives callers a seam
    to patch without importing PyMuPDF themselves.
    """
    from core.extractor import extract_all_for_browse

    extract_all_for_browse(paper_id)


def _run_browse_pipeline(paper_id: int, obtain_pdf: Callable[[int], None]) -> None:
    """Shared browse pipeline: obtain the PDF, generate the card, mark browse."""
    from core.db import update_paper

    update_paper(paper_id, status='processing')

    try:
        obtain_pdf(paper_id)

        # Knowledge card generation
        _extract_all_for_browse(paper_id)

        # Mark complete
        update_paper(paper_id, level='browse', status='done', error_msg=None)
        set_progress(paper_id, 2, 2, 'Browse upgrade complete')

    except Exception as e:
        logger.error(f'Browse upgrade failed for paper {paper_id}: {e}')
        update_paper(paper_id, status='error', error_msg=str(e))
        set_progress(paper_id, 0, 0, f'Error: {e}')


def _download_pdf_step(paper_id: int) -> None:
    """Phase 1 for arXiv/DOI papers: fetch the PDF over the network."""
    from core.downloader import download_pdf_for_paper

    set_progress(paper_id, 0, 2, 'Downloading PDF...')
    download_pdf_for_paper(paper_id)
    set_progress(paper_id, 1, 2, 'PDF downloaded')


def _local_pdf_step(paper_id: int) -> None:
    """Phase 1 for manually uploaded PDFs: the file is already on disk."""
    set_progress(paper_id, 1, 2, 'PDF uploaded')


def upgrade_to_browse(paper_id: int) -> None:
    """
    Browse-level upgrade pipeline (runs in background thread):
    1. Download PDF persistently
    2. Generate knowledge card
    """
    _run_browse_pipeline(paper_id, _download_pdf_step)


def browse_from_local_pdf(paper_id: int) -> None:
    """Browse-level upgrade for a PDF already saved locally (manual upload).

    Same card pipeline as :func:`upgrade_to_browse`, minus the download — this
    is the escape hatch for paywalled papers (e.g. ACM DOIs) that have no
    open-access PDF the app can fetch.
    """
    _run_browse_pipeline(paper_id, _local_pdf_step)
