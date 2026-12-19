import unittest

from app.commerce import STATUSES


class OrderStatusTests(unittest.TestCase):
    def test_customer_status_workflow_is_complete(self):
        self.assertEqual(
            STATUSES,
            {"Новый", "Подтверждён", "Готовится", "Готов к выдаче", "Передан клиенту", "Отменён"},
        )


if __name__ == "__main__":
    unittest.main()
