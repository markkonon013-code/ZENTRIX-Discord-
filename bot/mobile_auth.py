"""Mobile account authentication for ZENTRIX.

Uses the existing bot.database adapter and the same DATABASE_URL/DATABASE_PATH
configuration as the rest of the application. Tokens are short-lived HMAC
bearer tokens; no administrator credentials are stored in the mobile client.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone

from fastapi import HTTPException

PASSWORD_ITERATIONS = 310_000
TOKEN_TTL_SECONDS = 60 * 60


def _auth_secret() -> bytes:
    value = os.getenv("MOBILE_AUTH_SECRET", "")
    if len(value) < 32:
        raise HTTPException(
            status_code=503,
            detail="Mobile authentication is not configured.",
        )
    return value.encode("utf-8")


def init_mobile_auth() -> None:
    from bot.database import connect

    with connect() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS mobile_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL
            )
            """
        )


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS
    )
    salt_text = base64.urlsafe_b64encode(salt).decode("ascii")
    digest_text = base64.urlsafe_b64encode(digest).decode("ascii")
    return "pbkdf2_sha256$" + salt_text + "$" + digest_text


def _verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, salt_text, digest_text = stored.split("$", 2)
        if algorithm != "pbkdf2_sha256":
            return False
        salt = base64.urlsafe_b64decode(salt_text)
        expected = base64.urlsafe_b64decode(digest_text)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _role_for_email(email: str) -> str:
    # Public registration must never grant privileged roles based on an
    # unverified email address. Owner/admin promotion is added after email
    # verification and an explicit trusted bootstrap flow.
    return "user"


def _public_user(row: dict) -> dict:
    return {
        "id": int(row["id"]),
        "email": row["email"],
        "name": row["display_name"],
        "display_name": row["display_name"],
        "role": row["role"],
    }


def create_access_token(user: dict) -> str:
    now = int(time.time())
    payload = {
        "sub": int(user["id"]),
        "role": user["role"],
        "iat": now,
        "exp": now + TOKEN_TTL_SECONDS,
        "jti": secrets.token_urlsafe(12),
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    signature = hmac.new(
        _auth_secret(), encoded.encode("ascii"), hashlib.sha256
    ).digest()
    signed = base64.urlsafe_b64encode(signature).decode("ascii").rstrip("=")
    return encoded + "." + signed


def verify_access_token(token: str) -> dict:
    try:
        encoded, supplied_signature = token.split(".", 1)
        expected_signature = base64.urlsafe_b64encode(
            hmac.new(
                _auth_secret(), encoded.encode("ascii"), hashlib.sha256
            ).digest()
        ).decode("ascii").rstrip("=")
        if not hmac.compare_digest(supplied_signature, expected_signature):
            raise ValueError("Invalid signature")

        raw = base64.urlsafe_b64decode(
            encoded + "=" * (-len(encoded) % 4)
        )
        payload = json.loads(raw.decode("utf-8"))
        if int(payload["exp"]) <= int(time.time()):
            raise ValueError("Expired token")
        if not isinstance(payload["sub"], int):
            raise ValueError("Invalid subject")
        if payload["role"] not in ("user", "admin", "owner"):
            raise ValueError("Invalid role")
        return payload
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=401, detail="Invalid or expired access token."
        ) from exc


def register_user(email: str, name: str, password: str) -> dict:
    from bot.database import connect

    # Fail before creating an account if token signing is not configured.
    _auth_secret()

    normalized_email = email.strip().lower()
    display_name = name.strip()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", normalized_email):
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    if not display_name or len(display_name) > 60:
        raise HTTPException(status_code=422, detail="Name must be 1–60 characters.")
    if len(password) < 10:
        raise HTTPException(
            status_code=422,
            detail="Password must contain at least 10 characters.",
        )

    init_mobile_auth()
    user = {
        "email": normalized_email,
        "display_name": display_name,
        "password_hash": _hash_password(password),
        "role": _role_for_email(normalized_email),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        with connect() as db:
            insert_sql = """
                INSERT INTO mobile_users
                    (email, display_name, password_hash, role, created_at)
                VALUES (?, ?, ?, ?, ?)
                """
            if db.is_postgres:
                insert_sql += " RETURNING id"
            cursor = db.execute(
                insert_sql,
                (
                    user["email"],
                    user["display_name"],
                    user["password_hash"],
                    user["role"],
                    user["created_at"],
                ),
            )
            user["id"] = (
                cursor.fetchone()["id"] if db.is_postgres else cursor.lastrowid
            )
    except Exception as exc:
        message = str(exc).lower()
        if "unique" in message or "duplicate" in message:
            raise HTTPException(
                status_code=409, detail="An account with this email already exists."
            ) from exc
        raise HTTPException(
            status_code=503, detail="Account could not be created."
        ) from exc

    return _public_user(user)


def login_user(email: str, password: str) -> dict:
    from bot.database import connect

    init_mobile_auth()
    with connect() as db:
        row = db.execute(
            """
            SELECT id, email, display_name, password_hash, role
            FROM mobile_users WHERE email = ?
            """,
            (email.strip().lower(),),
        ).fetchone()

    if row is None or not _verify_password(password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    user = _public_user(dict(row))
    return {
        "access_token": create_access_token(user),
        "token_type": "bearer",
        "user": user,
    }


def get_user_from_token(token: str) -> dict:
    from bot.database import connect

    payload = verify_access_token(token)
    init_mobile_auth()
    with connect() as db:
        row = db.execute(
            """
            SELECT id, email, display_name, role
            FROM mobile_users WHERE id = ?
            """,
            (payload["sub"],),
        ).fetchone()

    if row is None:
        raise HTTPException(status_code=401, detail="Account no longer exists.")

    user = _public_user(dict(row))
    if user["role"] != payload["role"]:
        raise HTTPException(status_code=401, detail="Account permissions changed. Sign in again.")
    return user
