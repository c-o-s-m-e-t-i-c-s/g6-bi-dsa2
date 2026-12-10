import logging
import os
from time import perf_counter
from contextlib import contextmanager

logger = logging.getLogger("kc.performance")


@contextmanager
def measure(label):
    if os.getenv("KC_PROFILE_SQL") != "1":
        yield
        return

    started = perf_counter()

    try:
        yield
    finally:
        elapsed = (perf_counter() - started) * 1000

        logger.warning(
            "[PERF] %s: %.2f ms",
            label,
            elapsed
        )
