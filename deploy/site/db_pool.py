"""Lazy, process-local pool; bootstrap connections remain unpooled."""
import os
from threading import Lock
from sqlalchemy.pool import QueuePool

_pool = None
_pid = None
_lock = Lock()


def _after_fork():
    global _pool, _pid, _lock
    _pool = None
    _pid = None
    _lock = Lock()


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_after_fork)


def checkout(creator):
    global _pool, _pid
    with _lock:
        if _pool is None or _pid != os.getpid():
            _pool = QueuePool(creator, pool_size=3, max_overflow=2,
                              timeout=10, recycle=300, reset_on_return='rollback')
            _pid = os.getpid()
        pool = _pool
    connection = pool.connect()
    try:
        connection.ping(reconnect=False)
    except Exception:
        connection.invalidate()
        connection.close()
        connection = pool.connect()
        try:
            connection.ping(reconnect=False)
        except Exception:
            connection.invalidate()
            connection.close()
            raise
    return connection
