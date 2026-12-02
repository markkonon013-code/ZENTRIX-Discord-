import hmac
import logging
import os
from pathlib import Path
from typing import Annotated

from bot.database import connect
from bot.module_config import MODULES, get_module_states, set_module_enabled
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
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


class SecurityUpdate(BaseModel):
    log_channel_id: int | None = Field(default=None, gt=0)
    mention_limit: int = Field(ge=3, le=20)
    block_invites: bool
    raid_join_threshold: int = Field(ge=4, le=30)


class TicketAction(BaseModel):
    action: str = Field(pattern="^(claim|close)$")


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

@app.get("/api/admin/tickets", include_in_schema=False)
async def admin_tickets(
    _: Annotated[str, Depends(require_admin)],
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    # Initialize the shared ticket schema in case the bot worker has not started yet.
    from bot.tickets import init_tickets
    init_tickets()
    guild_id = panel_guild_id()
    items = read_rows(
        "SELECT t.id,t.channel_id,t.opener_id,t.status,t.created_at,t.closed_at,t.closed_by,"
        "tc.claimed_by,tc.claimed_at FROM tickets t "
        "LEFT JOIN ticket_claims tc ON tc.ticket_id=t.id "
        "WHERE t.guild_id=? ORDER BY t.id DESC LIMIT ?",
        (guild_id, limit),
    )
    return {"items": items, "total": len(items)}


@app.get("/api/admin/backups", include_in_schema=False)
async def admin_backups(
    _: Annotated[str, Depends(require_admin)],
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    from bot.backups import init_backup_db
    init_backup_db()
    guild_id = panel_guild_id()
    items = read_rows(
        "SELECT id,created_by,created_at,LENGTH(snapshot_json) AS snapshot_bytes "
        "FROM server_backups WHERE guild_id=? ORDER BY id DESC LIMIT ?",
        (guild_id, limit),
    )
    return {"items": items, "total": len(items)}


@app.get("/api/admin/security", include_in_schema=False)
async def admin_security(_: Annotated[str, Depends(require_admin)]):
    from bot.security import init_security_db
    init_security_db()
    guild_id = panel_guild_id()
    rows = read_rows(
        "SELECT log_channel_id,mention_limit,block_invites,raid_join_threshold,updated_by,updated_at "
        "FROM security_config WHERE guild_id=? LIMIT 1",
        (guild_id,),
    )
    config = rows[0] if rows else {
        "log_channel_id": None,
        "mention_limit": 5,
        "block_invites": 1,
        "raid_join_threshold": 8,
        "updated_by": None,
        "updated_at": None,
    }
    states = get_module_states(guild_id)
    return {
        "guild_id": str(guild_id),
        "config": config,
        "modules": {
            key: states.get(key, False)
            for key in ("automod_pro", "antiraid", "antinuke", "notification_center")
        },
    }

@app.put("/api/admin/security", include_in_schema=False)
async def admin_update_security(
    payload: SecurityUpdate,
    _: Annotated[str, Depends(require_admin)],
):
    raw_actor_id = os.getenv("PANEL_OWNER_DISCORD_ID", "").strip()
    try:
        actor_id = int(raw_actor_id)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="PANEL_OWNER_DISCORD_ID is not configured correctly.") from exc
    from bot.security import save_security_config
    from bot.audit import record_event
    guild_id = panel_guild_id()
    save_security_config(
        guild_id, actor_id, payload.log_channel_id,
        payload.mention_limit, payload.block_invites,
        payload.raid_join_threshold,
    )
    record_event(
        guild_id, actor_id, None, "security_config_updated",
        f"Dashboard: log_channel={payload.log_channel_id}; mention_limit={payload.mention_limit}; "
        f"block_invites={payload.block_invites}; raid_threshold={payload.raid_join_threshold}",
    )
    return {"ok": True}


@app.get("/api/admin/backups/{backup_id}/export", include_in_schema=False)
async def admin_backup_export(
    backup_id: int,
    _: Annotated[str, Depends(require_admin)],
):
    guild_id = panel_guild_id()
    rows = read_rows(
        "SELECT snapshot_json FROM server_backups WHERE guild_id=? AND id=? LIMIT 1",
        (guild_id, backup_id),
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Backup not found")
    payload = rows[0]["snapshot_json"]
    return Response(
        content=payload,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="zentrix-backup-{guild_id}-{backup_id}.json"'},
    )


@app.post("/api/admin/tickets/{ticket_id}/action", include_in_schema=False)
async def admin_ticket_action(
    ticket_id: int,
    payload: TicketAction,
    _: Annotated[str, Depends(require_admin)],
):
    guild_id = panel_guild_id()
    rows = read_rows(
        "SELECT id,status FROM tickets WHERE guild_id=? AND id=? LIMIT 1",
        (guild_id, ticket_id),
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if rows[0]["status"] != "open":
        raise HTTPException(status_code=409, detail="Ticket is not open")
    raw_actor_id = os.getenv("PANEL_OWNER_DISCORD_ID", "").strip()
    try:
        actor_id = int(raw_actor_id)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="PANEL_OWNER_DISCORD_ID is not configured correctly.") from exc
    from bot.tickets import queue_ticket_action
    action_id = queue_ticket_action(guild_id, ticket_id, payload.action, actor_id)
    return {"ok": True, "queued": True, "action_id": action_id}

