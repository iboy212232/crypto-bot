import unittest
from unittest import mock

from ml.ml_base import db


class PostgresConnectTests(unittest.TestCase):
    def test_schema_once_per_process_and_timeout(self):
        pg = mock.Mock()
        with mock.patch.object(db, "psycopg2", pg), \
                mock.patch.object(db, "database_url", return_value="postgres://x"), \
                mock.patch.object(db, "init_schema") as init, \
                mock.patch.object(db, "_SCHEMA_READY", set()):
            db.connect()
            db.connect()
        self.assertEqual(init.call_count, 1)
        pg.connect.assert_called_with("postgres://x", connect_timeout=5)


if __name__ == "__main__":
    unittest.main()
