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
