import unittest
from unittest.mock import patch

from app.commerce import configured_admin_ids


class AdminConfigurationTests(unittest.TestCase):
    def test_primary_and_extra_admin_ids_are_combined(self):
        with patch.dict("os.environ", {"ADMIN_IDS": "123, 456", "EXTRA_ADMIN_IDS": "789"}, clear=False):
            self.assertEqual(configured_admin_ids(), {123, 456, 789})

    def test_invalid_and_empty_values_are_ignored(self):
        with patch.dict("os.environ", {"ADMIN_IDS": "abc,,123", "EXTRA_ADMIN_IDS": "nope"}, clear=False):
            self.assertEqual(configured_admin_ids(), {123})


if __name__ == "__main__":
    unittest.main()


import unittest
from unittest.mock import patch

from app import database


class DatabaseConnectionOptionsTests(unittest.TestCase):
    def test_local_postgres_does_not_force_tls(self):
        with patch.object(database, "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/test"):
            _, ssl = database._database_connection_options()
        self.assertIsNone(ssl)

    def test_remote_postgres_uses_tls(self):
        with patch.object(database, "DATABASE_URL", "postgresql://user:pass@db.example.com:5432/test"):
            _, ssl = database._database_connection_options()
        self.assertEqual(ssl, "require")
