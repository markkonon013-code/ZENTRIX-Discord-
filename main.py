import hmac
import os
import sqlite3
from pathlib import Path\n\nfrom bot.database import connect
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

app = FastAPI(
    title="ZENTRIX Discord API",
    version="0.2.0",
    description="Private administration backend for the ZENTRIX Discord recruitment bot.",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
security = HTTPBasic(auto_error=False)


def require_admin(credentials: Annotated[HTTPBasicCredentials | None, Depends(security)]):
    username = os.getenv("PANEL_ADMIN_USERNAME", "")
    password = os.getenv("PANEL_ADMIN_PASSWORD", "")
    if not username or not password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin panel credentials are not configured.",
        )
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Basic"},
        )
    user_ok = hmac.compare_digest(credentials.username.encode(), username.encode())
    pass_ok = hmac.compare_digest(credentials.password.encode(), password.encode())
    if not (user_ok and pass_ok):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


def read_rows(sql: str, params: tuple = ()):
    try:
        with connect() as db:
            return [dict(row) for row in db.execute(sql, params).fetchall()]
    except Exception:
        # The bot may not have created its tables yet or DATABASE_URL may be unavailable.
        return []

