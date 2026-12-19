import hashlib
import hmac
import json
import time
import unittest
from urllib.parse import urlencode

from app.security import parse_and_validate_init_data

TOKEN = "123456:unit-test-token"


def signed_data(auth_date=None, user_id=12345):
    data = {
        "auth_date": str(auth_date or int(time.time())),
        "user": json.dumps({"id": user_id, "first_name": "Test"}, separators=(",", ":")),
        "query_id": "test-query",
    }
    check = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
    secret = hmac.new(TOKEN.encode(), b"WebAppData", hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


class TelegramInitDataTests(unittest.TestCase):
    def test_valid_data_returns_user(self):
        result = parse_and_validate_init_data(signed_data(), TOKEN)
        self.assertIsNotNone(result)
        self.assertEqual(result["user"]["id"], 12345)

    def test_telegram_ed25519_signature_field_does_not_break_hmac_validation(self):
        data = signed_data() + "&signature=telegram-ed25519-signature"
        result = parse_and_validate_init_data(data, TOKEN)
        self.assertIsNotNone(result)
        self.assertEqual(result["user"]["id"], 12345)

    def test_expired_data_is_rejected(self):
        result = parse_and_validate_init_data(signed_data(int(time.time()) - 90000), TOKEN)
        self.assertIsNone(result)

    def test_tampered_data_is_rejected(self):
        data = signed_data().replace("Test", "Attacker")
        self.assertIsNone(parse_and_validate_init_data(data, TOKEN))

    def test_missing_user_is_rejected(self):
        data = {"auth_date": str(int(time.time()))}
        check = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
        secret = hmac.new(TOKEN.encode(), b"WebAppData", hashlib.sha256).digest()
        data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        self.assertIsNone(parse_and_validate_init_data(urlencode(data), TOKEN))


if __name__ == "__main__":
    unittest.main()
