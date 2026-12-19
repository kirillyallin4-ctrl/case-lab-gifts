import hashlib
import hmac
from urllib.parse import parse_qsl


def validate_init_data(init_data: str, bot_token: str) -> bool:
    """Validate Telegram Mini App initData using Telegram's WebAppData HMAC scheme."""
    if not init_data or not bot_token:
        return False

    try:
        data = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
        received_hash = data.pop("hash", None)
        if not received_hash:
            return False

        check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(data.items())
        )

        # Telegram: secret_key = HMAC_SHA256(key=bot_token, message="WebAppData")
        secret_key = hmac.new(
            bot_token.encode("utf-8"),
            b"WebAppData",
            hashlib.sha256,
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            check_string.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        return hmac.compare_digest(calculated_hash, received_hash)
    except (TypeError, ValueError, UnicodeError):
        return False
