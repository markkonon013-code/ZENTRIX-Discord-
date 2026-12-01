import hmac
import os
import sqlite3
from pathlib import Path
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


def db_connect():
    path = Path(os.getenv("DATABASE_PATH", "./data/zentrix.sqlite3"))
    if not path.exists():
        return None
    return sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)


def read_rows(sql: str, params: tuple = ()):
    db = db_connect()
    if db is None:
        return []
    try:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, params).fetchall()]
    except sqlite3.OperationalError:
        # The bot may not have created its tables yet.
        return []
    finally:
        db.close()


@app.get("/", tags=["status"])
async def home() -> dict[str, str]:
    return {"service": "ZENTRIX Discord API", "status": "online"}


@app.get("/health", tags=["status"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/admin", include_in_schema=False)
async def admin_panel(_: Annotated[str, Depends(require_admin)]):
    panel = Path(__file__).parent / "web" / "admin.html"
    if not panel.is_file():
        raise HTTPException(status_code=404, detail="Admin panel not found")
    return FileResponse(panel, media_type="text/html")


@app.get("/api/admin/applications", include_in_schema=False)
async def admin_applications(
    _: Annotated[str, Depends(require_admin)],
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    items = read_rows(
        "SELECT id,guild_id,user_id,position,experience,motivation,availability,status,reviewed_by,created_at "
        "FROM applications ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    return {"items": items, "total": len(items)}


@app.get("/api/admin/tests", include_in_schema=False)
async def admin_tests(
    _: Annotated[str, Depends(require_admin)],
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    items = read_rows(
        "SELECT id,guild_id,user_id,position,status,score,total,started_at,finished_at "
        "FROM test_attempts ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    return {"items": items, "total": len(items)}


@app.get("/api/admin/audit", include_in_schema=False)
async def admin_audit(
    _: Annotated[str, Depends(require_admin)],
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    items = read_rows(
        "SELECT id,guild_id,actor_id,subject_id,event_type,details,created_at "
        "FROM audit_events ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    return {"items": items, "total": len(items)}
