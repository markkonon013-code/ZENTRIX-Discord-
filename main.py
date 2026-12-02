import hmac
import logging
import os
from pathlib import Path
from typing import Annotated

from bot.database import connect
from bot.module_config import MODULES, get_module_states, set_module_enabled
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

app = FastAPI(
    title="ZENTRIX Discord API",
    version="0.3.0",
    description="Private owner dashboard backend for ZENTRIX.",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
security = HTTPBasic(auto_error=False)
logger = logging.getLogger(__name__)


def require_admin(credentials: Annotated[HTTPBasicCredentials | None, Depends(security)]):
    username = os.getenv("PANEL_ADMIN_USERNAME", "")
    password = os.getenv("PANEL_ADMIN_PASSWORD", "")
    if not username or not password:
        raise HTTPException(status_code=503, detail="Admin panel credentials are not configured.")
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required",
                            headers={"WWW-Authenticate": "Basic"})
    user_ok = hmac.compare_digest(credentials.username.encode(), username.encode())
    pass_ok = hmac.compare_digest(credentials.password.encode(), password.encode())
    if not (user_ok and pass_ok):
        raise HTTPException(status_code=401, detail="Invalid credentials",
                            headers={"WWW-Authenticate": "Basic"})
    return credentials.username


def panel_guild_id() -> int:
    raw = os.getenv("ZENTRIX_PANEL_GUILD_ID", "")
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=503, detail="ZENTRIX_PANEL_GUILD_ID is not configured.")


def read_rows(sql: str, params: tuple = ()):
    try:
        with connect() as db:
            return [dict(row) for row in db.execute(sql, params).fetchall()]
    except Exception as exc:
        logger.exception("Dashboard database query failed")
        raise HTTPException(status_code=503, detail="Dashboard data is temporarily unavailable.") from exc


class ModuleUpdate(BaseModel):
    module_key: str = Field(min_length=1, max_length=64)
    enabled: bool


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


@app.get("/api/admin/overview", include_in_schema=False)
async def admin_overview(_: Annotated[str, Depends(require_admin)]):
    guild_id = panel_guild_id()
    counts = {}
    for key, table in (("applications", "applications"), ("tests", "test_attempts"),
                       ("audit", "audit_events")):
        try:
            with connect() as db:
                row = db.execute(f"SELECT COUNT(*) AS total FROM {table} WHERE guild_id=?", (guild_id,)).fetchone()
                counts[key] = int(row["total"]) if row else 0
        except Exception:
            counts[key] = None
    return {"guild_id": str(guild_id), "counts": counts, "module_count": len(MODULES)}


@app.get("/api/admin/modules", include_in_schema=False)
async def admin_modules(_: Annotated[str, Depends(require_admin)]):
    guild_id = panel_guild_id()
    states = get_module_states(guild_id)
    return {"guild_id": str(guild_id), "items": [
        {"key": key, "name": meta[0], "description": meta[1], "enabled": states[key]}
        for key, meta in MODULES.items()
    ]}


@app.put("/api/admin/modules", include_in_schema=False)
async def admin_update_module(
    payload: ModuleUpdate,
    _: Annotated[str, Depends(require_admin)],
):
    if payload.module_key not in MODULES:
        raise HTTPException(status_code=404, detail="Unknown module")
    guild_id = panel_guild_id()
    raw_actor_id = os.getenv("PANEL_OWNER_DISCORD_ID", "").strip()
    try:
        actor_id = int(raw_actor_id) if raw_actor_id else None
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="PANEL_OWNER_DISCORD_ID must be a numeric Discord user ID.") from exc
    set_module_enabled(guild_id, payload.module_key, payload.enabled, actor_id)
    return {"ok": True, "module_key": payload.module_key, "enabled": payload.enabled}


@app.get("/api/admin/applications", include_in_schema=False)
async def admin_applications(
    _: Annotated[str, Depends(require_admin)],
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    guild_id = panel_guild_id()
    items = read_rows(
        "SELECT id,guild_id,user_id,position,experience,motivation,availability,status,reviewed_by,created_at "
        "FROM applications WHERE guild_id=? ORDER BY id DESC LIMIT ?",
        (guild_id, limit),
    )
    return {"items": items, "total": len(items)}


@app.get("/api/admin/tests", include_in_schema=False)
async def admin_tests(
    _: Annotated[str, Depends(require_admin)],
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    guild_id = panel_guild_id()
    items = read_rows(
        "SELECT id,guild_id,user_id,position,status,score,total,started_at,finished_at "
        "FROM test_attempts WHERE guild_id=? ORDER BY id DESC LIMIT ?",
        (guild_id, limit),
    )
    return {"items": items, "total": len(items)}


@app.get("/api/admin/audit", include_in_schema=False)
async def admin_audit(
    _: Annotated[str, Depends(require_admin)],
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    guild_id = panel_guild_id()
    items = read_rows(
        "SELECT id,guild_id,actor_id,subject_id,event_type,details,created_at "
        "FROM audit_events WHERE guild_id=? ORDER BY id DESC LIMIT ?",
        (guild_id, limit),
    )
    return {"items": items, "total": len(items)}
