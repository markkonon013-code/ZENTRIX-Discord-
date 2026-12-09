from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Mapping
from urllib.parse import urlencode


SESSION_TTL_SECONDS = 900
LAUNCH_MAX_AGE_SECONDS = 900
FUTURE_CLOCK_SKEW_SECONDS = 60


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def verify_launch_params(
    params: Mapping[str, object],
    *,
    app_id: str,
    app_secret: str,
    now: int | None = None,
) -> int:
    """Verify VK Mini App launch parameters and return the trusted VK user ID."""
    if not app_id or not app_secret:
        raise ValueError("VK Mini App authentication is not configured.")

    sign = str(params.get("sign", ""))
    if not sign:
        raise ValueError("Missing VK launch signature.")

    signed_values: dict[str, str] = {}
    for key, value in params.items():
        if key.startswith("vk_"):
            if isinstance(value, (dict, list, tuple)):
                raise ValueError("Invalid VK launch parameter.")
            signed_values[key] = str(value)

    if not signed_values:
        raise ValueError("Missing VK launch parameters.")

    if signed_values.get("vk_app_id") != str(app_id):
        raise ValueError("VK application ID does not match.")

    try:
        user_id = int(signed_values["vk_user_id"])
        timestamp = int(signed_values["vk_ts"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Required VK launch parameters are missing.") from exc

    if user_id <= 0:
        raise ValueError("Invalid VK user ID.")

    current_time = int(time.time()) if now is None else int(now)
    age = current_time - timestamp
    if age > LAUNCH_MAX_AGE_SECONDS or age < -FUTURE_CLOCK_SKEW_SECONDS:
        raise ValueError("VK launch parameters have expired.")

    query = urlencode(sorted(signed_values.items()))
    digest = hmac.new(app_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).digest()
    expected = _b64url_encode(digest)
    if not hmac.compare_digest(sign, expected):
        raise ValueError("Invalid VK launch signature.")

    return user_id


def create_session_token(
    user_id: int,
    secret: str,
    *,
    now: int | None = None,
    ttl: int = SESSION_TTL_SECONDS,
) -> str:
    if user_id <= 0 or not secret or ttl <= 0:
        raise ValueError("Invalid session parameters.")
    issued_at = int(time.time()) if now is None else int(now)
    payload = {"sub": user_id, "iat": issued_at, "exp": issued_at + ttl, "iss": "zentrix-vk-mini-app"}
    encoded = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signature = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    return encoded + "." + _b64url_encode(signature)


def verify_session_token(token: str, secret: str, *, now: int | None = None) -> int:
    if not secret or not token or token.count(".") != 1:
        raise ValueError("Invalid session token.")
    encoded, supplied_signature = token.split(".", 1)
    expected_signature = _b64url_encode(
        hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(supplied_signature, expected_signature):
        raise ValueError("Invalid session token.")
    try:
        payload = json.loads(_b64url_decode(encoded))
        user_id = int(payload["sub"])
        issued_at = int(payload["iat"])
        expires_at = int(payload["exp"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid session token.") from exc

    current_time = int(time.time()) if now is None else int(now)
    if (
        payload.get("iss") != "zentrix-vk-mini-app"
        or user_id <= 0
        or issued_at > current_time + FUTURE_CLOCK_SKEW_SECONDS
        or expires_at <= current_time
        or expires_at <= issued_at
        or expires_at - issued_at > SESSION_TTL_SECONDS
    ):
        raise ValueError("Session token has expired or is invalid.")
    return user_id
