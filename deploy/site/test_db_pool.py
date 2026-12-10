import unittest
from unittest.mock import MagicMock, patch
import db_pool


class PoolTests(unittest.TestCase):
    def test_reuses_connection_and_rolls_back(self):
        db_pool._after_fork()
        raw = MagicMock()
        creator = MagicMock(return_value=raw)
        try:
            first = db_pool.checkout(creator)
            first.close()
            second = db_pool.checkout(creator)
            second.close()
            creator.assert_called_once()
            self.assertEqual(raw.rollback.call_count, 2)
            self.assertEqual(raw.ping.call_count, 2)
        finally:
            db_pool._pool.dispose()
            db_pool._after_fork()
