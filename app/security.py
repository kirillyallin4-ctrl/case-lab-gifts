import hashlib
import hmac
from urllib.parse import parse_qsl


def validate_init_data(init_data: str, bot_token: str) -> bool:
    """Validate Telegram Mini App initData using Telegram's documented HMAC scheme."""
    if not init_data or not bot_token:
        return False

    try:
        data = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
        received_hash = data.pop("hash", "")
        if not received_hash:
            return False

        data_check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(data.items())
        )

        # Telegram: secret_key = HMAC_SHA256(key="WebAppData", message=bot_token)
        # In Python, hmac.new() takes (key, message, digest).
        secret_key = hmac.new(
            key=b"WebAppData",
            msg=bot_token.encode("utf-8"),
            digestmod=hashlib.sha256,
        ).digest()

        calculated_hash = hmac.new(
            key=secret_key,
            msg=data_check_string.encode("utf-8"),
            digestmod=hashlib.sha256,
        ).hexdigest()

        return hmac.compare_digest(calculated_hash, received_hash)
    except (TypeError, ValueError):
        return False
