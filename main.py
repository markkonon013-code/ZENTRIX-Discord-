from __future__ import annotations

import asyncio
import hmac
import os
import logging
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from vk_bot.longpoll import create_vk_bot_from_env
from vk_bot.mini_app_auth import (
    SESSION_TTL_SECONDS,
    create_session_token,
    verify_launch_params,
    verify_session_token,
)

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("zentrix.api")
dashboard_security = HTTPBasic(auto_error=False)


@asynccontextmanager
async def lifespan(app: FastAPI):
    vk_bot = create_vk_bot_from_env()
    app.state.vk_bot = vk_bot
    app.state.vk_bot_configured = vk_bot is not None
    # In split deployments the dedicated Worker owns VK Long Poll. The Web
    # Service still creates the bot facade so its authenticated Callback API
    # handlers can process events against the same shared PostgreSQL database.
    run_bot = os.getenv("ZENTRIX_RUN_BOT", "true").strip().casefold() not in {
        "0", "false", "no", "off"
    }
    app.state.vk_bot_task = (
        asyncio.create_task(vk_bot.run(), name="zentrix-vk-longpoll")
        if vk_bot is not None and run_bot
        else None
    )
    if vk_bot is not None and not run_bot:
        logger.info("VK Long Poll is disabled in this Web Service; the dedicated Worker owns it.")
    try:
        yield
    finally:
        task = app.state.vk_bot_task
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(
    title="ZENTRIX VK Manager",
    version="1.1.0",
    description="VK community manager powered by Bots Long Poll API.",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

mini_app_origins = [
    origin.strip()
    for origin in os.getenv(
        "VK_MINI_APP_ORIGINS",
        "https://zentrix-vk-mini-app.onrender.com",
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=mini_app_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
    allow_credentials=False,
)
mini_app_bearer = HTTPBearer(auto_error=False)


def require_mini_app_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(mini_app_bearer),
) -> int:
    secret = os.getenv("VK_APP_SECRET", "")
    if not secret:
        raise HTTPException(status_code=503, detail="VK Mini App authentication is not configured.")
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="VK Mini App session required.")
    try:
        return verify_session_token(credentials.credentials, secret)
    except ValueError:
        raise HTTPException(status_code=401, detail="VK Mini App session is invalid or expired.")


def require_dashboard_auth(
    credentials: HTTPBasicCredentials | None = Depends(dashboard_security),
) -> bool:
    expected_user = os.getenv("DASHBOARD_USERNAME", "")
    expected_password = os.getenv("DASHBOARD_PASSWORD", "")
    if not expected_user or not expected_password:
        raise HTTPException(status_code=503, detail="Dashboard authentication is not configured.")
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Basic"},
        )
    valid_user = secrets.compare_digest(credentials.username, expected_user)
    valid_password = secrets.compare_digest(credentials.password, expected_password)
    if not (valid_user and valid_password):
        raise HTTPException(
            status_code=401,
            detail="Invalid credentials.",
            headers={"WWW-Authenticate": "Basic"},
        )
    return True


DASHBOARD_HTML = r"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ZENTRIX Dashboard</title>
  <style>
    :root{color-scheme:dark;font-family:Inter,system-ui,sans-serif;background:#0b1020;color:#e8eefc}
    body{margin:0;padding:28px;max-width:1100px;margin-inline:auto}
    h1{margin-bottom:6px}.muted{color:#93a4c7}
    input,button{border:1px solid #293653;background:#111a30;color:#fff;border-radius:10px;padding:12px}
    button{cursor:pointer;background:#315bd6;border:0;font-weight:600}
    .bar{display:flex;gap:10px;flex-wrap:wrap;margin:22px 0}
    .bar input{min-width:230px;flex:1}
    .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}
    .card{background:#121c33;border:1px solid #263653;border-radius:14px;padding:18px}
    .value{font-size:28px;font-weight:700;margin-top:8px}
    section{margin-top:24px}.list{display:grid;gap:8px}
    .item{background:#121c33;border-radius:10px;padding:12px;overflow-wrap:anywhere}
    #status{min-height:24px;color:#a8c4ff}
  </style>
</head>
<body>
  <h1>ZENTRIX Dashboard</h1>
  <div class="muted">Панель статистики и состояния модулей сообщества</div>
  <div class="bar">
    <input id="peer" inputmode="numeric" placeholder="Peer ID беседы (2000000000 + ID)">
    <button id="load">Загрузить статистику</button>
  </div>
  <div id="status">Введите peer ID беседы.</div>
  <div id="metrics" class="grid"></div>
  <section><h2>Настройки AutoMod</h2><div id="settings" class="item muted">Нет данных</div></section>
  <section><h2>Топ участников</h2><div id="top" class="list"></div></section>
  <section><h2>Последние действия</h2><div id="audit" class="list"></div></section>
  <script>
    const statusNode=document.getElementById("status");
    function addItems(target,items){
      target.replaceChildren();
      for(const value of items){
        const node=document.createElement("div");
        node.className="item";
        node.textContent=value;
        target.appendChild(node);
      }
    }
    document.getElementById("load").addEventListener("click",async()=>{
      const peer=document.getElementById("peer").value.trim();
      if(!/^\d+$/.test(peer)||Number(peer)<2000000000){
        statusNode.textContent="Укажите корректный peer ID беседы.";
        return;
      }
      statusNode.textContent="Загрузка…";
      try{
        const response=await fetch("/api/dashboard/summary?peer_id="+encodeURIComponent(peer));
        if(!response.ok) throw new Error(response.status===503?"Бот ещё не запущен.":"Не удалось получить данные.");
        const data=await response.json();
        const cards=[
          ["Участников",data.users_tracked],
          ["Сообщений",data.messages_tracked],
          ["Предупреждений",data.warnings_total],
          ["Открытых обращений",data.open_tickets]
        ];
        const metricNodes=cards.map(([label,value])=>{
          const card=document.createElement("div");card.className="card";
          const caption=document.createElement("div");caption.className="muted";caption.textContent=label;
          const number=document.createElement("div");number.className="value";number.textContent=String(value);
          card.append(caption,number);return card;
        });
        document.getElementById("metrics").replaceChildren(...metricNodes);
        document.getElementById("settings").textContent=
          "AutoMod: "+(data.automod_enabled?"включён":"выключен")+
          " · Ссылки: "+(data.links_enabled?"фильтруются":"разрешены")+
          " · CAPS: "+(data.caps_enabled?"фильтруется":"разрешён")+
          " · Запрещённых слов: "+data.blocked_words_count;
        addItems(document.getElementById("top"),data.top_users.map((u,i)=>(i+1)+". ID "+u.user_id+" — "+u.message_count+" сообщений"));
        addItems(document.getElementById("audit"),data.recent_audit.map(a=>a.action+" · ID "+a.actor_id+" · цель "+(a.target_id??"—")));
        statusNode.textContent="Данные загружены.";
      }catch(error){statusNode.textContent=error.message||"Ошибка загрузки.";}
    });
  </script>
</body>
</html>
"""


@app.get("/", tags=["status"])
async def home() -> dict[str, str]:
    return {"service": "ZENTRIX VK Manager", "status": "online"}


@app.get("/health", tags=["status"])
async def health() -> dict[str, object]:
    task = getattr(app.state, "vk_bot_task", None)
    configured = bool(getattr(app.state, "vk_bot_configured", False))
    running = bool(task and not task.done())
    return {
        "status": "ok",
        "vk_bot_configured": configured,
        "vk_bot_running": running,
    }



@app.post("/vk/donut/callback", include_in_schema=False)
async def vk_donut_callback(request: Request):
    """Receive VK Donut subscription lifecycle events through Callback API."""
    configured_secret = os.getenv("VK_DONUT_CALLBACK_SECRET", "")
    if not configured_secret:
        raise HTTPException(status_code=503, detail="VK Donut callback is not configured.")

    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid callback payload.")

    supplied_secret = str(payload.get("secret", ""))
    if not hmac.compare_digest(supplied_secret, configured_secret):
        raise HTTPException(status_code=403, detail="Invalid callback secret.")

    event = str(payload.get("type", ""))
    if event == "confirmation":
        confirmation = os.getenv("VK_DONUT_CONFIRMATION", "")
        if not confirmation:
            raise HTTPException(status_code=503, detail="VK callback confirmation is not configured.")
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse(confirmation)

    vk_bot = getattr(request.app.state, "vk_bot", None)
    if vk_bot is None:
        raise HTTPException(status_code=503, detail="VK bot is not running.")

    result = vk_bot.features.subscriptions.apply_event(payload)
    if not result.get("handled"):
        logger.warning("Ignored VK Donut event %s: %s", event, result.get("reason"))
    else:
        logger.info(
            "VK Donut subscription event processed: event=%s user_id=%s tier=%s",
            event, result.get("user_id"), result.get("tier"),
        )
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse("ok")

@app.post("/vk/recruitment/callback", include_in_schema=False)
async def vk_recruitment_callback(request: Request):
    """Receive VK Callback API discussion comments and invite applicants to DMs."""
    configured_secret = os.getenv("VK_RECRUITMENT_CALLBACK_SECRET", "")
    if not configured_secret:
        raise HTTPException(status_code=503, detail="Recruitment callback is not configured.")

    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid callback payload.")
    event = str(payload.get("type", ""))
    from fastapi.responses import PlainTextResponse
    if event == "confirmation":
        # VK's initial confirmation request contains group_id but no callback secret.
        # Validate the community ID, then return the exact confirmation string.
        expected_group_id = os.getenv("VK_GROUP_ID", "").strip()
        supplied_group_id = str(payload.get("group_id", "")).strip()
        if expected_group_id and supplied_group_id != expected_group_id:
            raise HTTPException(status_code=403, detail="Invalid callback group.")
        confirmation = os.getenv("VK_RECRUITMENT_CONFIRMATION", "")
        if not confirmation:
            raise HTTPException(status_code=503, detail="Recruitment confirmation is not configured.")
        return PlainTextResponse(confirmation)

    if not hmac.compare_digest(str(payload.get("secret", "")), configured_secret):
        raise HTTPException(status_code=403, detail="Invalid callback secret.")
    if event != "board_post_new":
        return PlainTextResponse("ok")

    vk_bot = getattr(request.app.state, "vk_bot", None)
    if vk_bot is None:
        raise HTTPException(status_code=503, detail="VK bot is not running.")
    obj = payload.get("object") or {}
    try:
        topic_id = int(obj.get("topic_id", 0))
        post_id = int(obj.get("id", 0))
        user_id = int(obj.get("from_id", 0))
    except (TypeError, ValueError):
        return PlainTextResponse("ok")
    topic_routes = {
        int(os.getenv("TOPIC_ID_SUPPORT", "0") or 0): "support",
        int(os.getenv("TOPIC_ID_CHATS", "0") or 0): "chats",
    }
    department = topic_routes.get(topic_id)
    if not department or user_id <= 0 or post_id <= 0:
        return PlainTextResponse("ok")

    candidate_id, created = await vk_bot.create_recruitment_invitation(
        user_id, topic_id, post_id, department
    )
    if not created:
        return PlainTextResponse("ok")
    invite_text = (
        "Здравствуйте! Вы оставили сообщение в обсуждении ZENTRIX. "
        "Если хотите пройти отбор в команду, нажмите кнопку ниже и заполните анкету."
    )
    try:
        await vk_bot._send_message(
            user_id,
            invite_text,
            {"one_time": True, "buttons": [[{
                "action": {"type": "text", "label": f"Начать регистрацию {candidate_id}"},
                "color": "primary",
            }]]},
        )
    except Exception as exc:
        # VK error 901 means the community cannot initiate this user's private conversation.
        if "901" not in str(exc):
            logger.warning("Recruitment DM failed for candidate_id=%s: %s", candidate_id, exc)
        try:
            await vk_bot.reply_to_discussion(
                topic_id,
                f"@id{user_id}, чтобы получить приглашение в отдел ZENTRIX, "
                "откройте личные сообщения сообщества и отправьте любое сообщение. "
                f"После этого напишите в обсуждении «Повторить» — мы повторим приглашение. "
                f"Номер заявки: #{candidate_id}.",
            )
        except Exception:
            logger.exception("Could not post recruitment DM fallback in topic_id=%s.", topic_id)
    return PlainTextResponse("ok")


@app.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
async def dashboard(_: bool = Depends(require_dashboard_auth)) -> HTMLResponse:
    return HTMLResponse(DASHBOARD_HTML)


@app.post("/api/mini-app/session", include_in_schema=False)
async def create_mini_app_session(request: Request) -> dict[str, object]:
    """Exchange VK's signed launch parameters for a short-lived API session."""
    app_id = os.getenv("VK_APP_ID", "")
    app_secret = os.getenv("VK_APP_SECRET", "")
    if not app_id or not app_secret:
        raise HTTPException(status_code=503, detail="VK Mini App authentication is not configured.")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid request body.")
    if not isinstance(payload, dict) or not isinstance(payload.get("launch_params"), dict):
        raise HTTPException(status_code=400, detail="VK launch parameters are required.")
    try:
        user_id = verify_launch_params(
            payload["launch_params"],
            app_id=app_id,
            app_secret=app_secret,
        )
        token = create_session_token(user_id, app_secret)
    except ValueError:
        raise HTTPException(status_code=401, detail="VK launch parameters are invalid or expired.")
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": SESSION_TTL_SECONDS,
        "user_id": user_id,
    }


@app.get("/api/mini-app/me", include_in_schema=False)
async def mini_app_me(user_id: int = Depends(require_mini_app_user)) -> dict[str, object]:
    vk_bot = getattr(app.state, "vk_bot", None)
    roles = []
    if vk_bot is not None:
        roles = vk_bot.features.system_roles.user_roles(user_id)
    return {"user_id": user_id, "roles": roles}


@app.get("/api/mini-app/chats/{peer_id}/summary", include_in_schema=False)
async def mini_app_chat_summary(
    peer_id: int,
    user_id: int = Depends(require_mini_app_user),
) -> dict[str, object]:
    if peer_id < 2_000_000_000:
        raise HTTPException(status_code=422, detail="Invalid conversation ID.")
    vk_bot = getattr(app.state, "vk_bot", None)
    if vk_bot is None:
        raise HTTPException(status_code=503, detail="VK bot is not running.")
    # Read-only statistics are available only to verified conversation admins
    # or trusted IDs configured in VK_ADMIN_IDS on the server.
    if not await vk_bot.is_chat_admin(peer_id, user_id):
        raise HTTPException(status_code=403, detail="You do not have access to this conversation.")
    return vk_bot.features.store.dashboard_summary(peer_id)


@app.get("/api/dashboard/summary", include_in_schema=False)
async def dashboard_summary(
    peer_id: int = Query(..., ge=2_000_000_000),
    _: bool = Depends(require_dashboard_auth),
) -> dict[str, object]:
    vk_bot = getattr(app.state, "vk_bot", None)
    if vk_bot is None:
        raise HTTPException(status_code=503, detail="VK bot is not running.")
    return vk_bot.features.store.dashboard_summary(peer_id)
