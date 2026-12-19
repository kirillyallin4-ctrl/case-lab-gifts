import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


def parse_and_validate_init_data(init_data: str, bot_token: str, max_age_seconds: int = 86400):
    """Validate Telegram Mini App initData signature and freshness."""
    if not init_data or not bot_token:
        return None
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
        data = dict(pairs)
        if len(data) != len(pairs):
            return None
        received_hash = data.pop("hash", "")
        # Telegram may include an Ed25519 `signature` field in initData.
        # It is not part of the bot-token HMAC data-check-string.
        data.pop("signature", None)
        if not received_hash:
            return None
        data_check_string = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        calculated_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated_hash, received_hash):
            return None
        auth_date = int(data.get("auth_date", "0"))
        now = int(time.time())
        if auth_date <= 0 or auth_date > now + 60 or now - auth_date > max_age_seconds:
            return None
        user_raw = data.get("user", "")
        user = json.loads(user_raw) if user_raw else {}
        if not isinstance(user, dict) or not isinstance(user.get("id"), int):
            return None
        return {"user": user, "auth_date": auth_date, "query_id": data.get("query_id")}
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def validate_init_data(init_data: str, bot_token: str) -> bool:
    return parse_and_validate_init_data(init_data, bot_token) is not None
