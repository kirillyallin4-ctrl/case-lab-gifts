import unittest

from app.engagement import _order_contains_product


class OrderProductMatchingTests(unittest.TestCase):
    def test_matches_exact_product_line(self):
        self.assertTrue(_order_contains_product("Чехол × 2, Брелок × 1", "Чехол"))

    def test_does_not_match_product_name_substring(self):
        self.assertFalse(_order_contains_product("Чехол премиум × 1", "Чехол"))

    def test_supports_punctuation_in_product_title(self):
        self.assertTrue(_order_contains_product("Набор, большой × 1, Брелок × 1", "Набор, большой"))

    def test_rejects_empty_values(self):
        self.assertFalse(_order_contains_product("", "Чехол"))
        self.assertFalse(_order_contains_product("Чехол × 1", ""))


if __name__ == "__main__":
    unittest.main()
