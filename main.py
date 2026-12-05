from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from vk_bot.longpoll import create_vk_bot_from_env

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("zentrix.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    vk_bot = create_vk_bot_from_env()
    app.state.vk_bot_configured = vk_bot is not None
    app.state.vk_bot_task = (
        asyncio.create_task(vk_bot.run(), name="zentrix-vk-longpoll")
        if vk_bot is not None
        else None
    )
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
    title="ZENTRIX VK Bot",
    version="1.0.0",
    description="VK community bot powered by Bots Long Poll API.",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.get("/", tags=["status"])
async def home() -> dict[str, str]:
    return {"service": "ZENTRIX VK Bot", "status": "online"}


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
