"""
对话流式回复的进程内状态，仿 core/tasks.py：纯 thread + 内存，不引 Celery/Redis。

缓冲放内存而不是库：逐 token 落库会产生大量 SQLite 写；最终答案只落一次。
"""
import logging
import threading
from typing import Callable, Dict, Set

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_running: Set[int] = set()      # 正在生成的 session_id
_partials: Dict[int, str] = {}  # assistant message_id -> 已生成的文本


def is_generating(session_id: int) -> bool:
    with _lock:
        return session_id in _running


def append_partial(message_id: int, text: str) -> None:
    with _lock:
        _partials[message_id] = _partials.get(message_id, '') + text


def get_partial(message_id: int) -> str:
    with _lock:
        return _partials.get(message_id, '')


def clear_partial(message_id: int) -> None:
    with _lock:
        _partials.pop(message_id, None)


def _worker(session_id: int, func: Callable[[], None]) -> None:
    try:
        func()
    except Exception as exc:
        logger.error('Chat worker failed for session %s: %s', session_id, exc)
    finally:
        with _lock:
            _running.discard(session_id)


def submit(session_id: int, func: Callable[[], None]) -> bool:
    """提交后台生成。同一会话不并发；返回 False 表示已有任务在跑。"""
    with _lock:
        if session_id in _running:
            return False
        _running.add(session_id)

    thread = threading.Thread(target=_worker, args=(session_id, func), daemon=True)
    thread.start()
    return True
