"""VK community bot using the official VK Groups Long Poll API.

The community access token is read only from VK_GROUP_TOKEN. Never log it.
"""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
from typing import Any

import aiohttp

logger = logging.getLogger("zentrix.vk")
VK_API_BASE = "https://api.vk.com/method/"


class VKAPIError(RuntimeError):
    pass


class VKCommunityBot:
    def __init__(self) -> None:
        self.token = os.getenv("VK_GROUP_TOKEN", "").strip()
        self.group_id = os.getenv("VK_GROUP_ID", "").strip()
        self.api_version = os.getenv("VK_API_VERSION", "5.199").strip() or "5.199"
        self._session: aiohttp.ClientSession | None = None
        self._stopping = asyncio.Event()

    @property
    def configured(self) -> bool:
        return bool(self.token and self.group_id.isdigit())

    async def _api(self, method: str, **params: Any) -> dict[str, Any]:
        if self._session is None:
            raise RuntimeError("VK HTTP session is not initialized")
        payload = {
            **params,
            "access_token": self.token,
            "v": self.api_version,
        }
        async with self._session.post(VK_API_BASE + method, data=payload) as response:
            response.raise_for_status()
            data = await response.json(content_type=None)
        if "error" in data:
            error = data["error"]
            # Do not include request parameters: they contain the community token.
            raise VKAPIError(f"VK API {method} error {error.get('error_code')}: {error.get('error_msg')}")
        return data.get("response", {})

    async def _get_long_poll_server(self) -> dict[str, str]:
        result = await self._api("groups.getLongPollServer", group_id=int(self.group_id))
        required = ("server", "key", "ts")
        if not all(result.get(key) for key in required):
            raise VKAPIError("VK did not return a complete Long Poll server configuration")
        return {key: str(result[key]) for key in required}

    async def _send(self, peer_id: int, message: str) -> None:
        await self._api(
            "messages.send",
            peer_id=peer_id,
            random_id=secrets.randbelow(2_147_483_647) + 1,
            message=message,
        )

    async def _handle_message(self, update: dict[str, Any]) -> None:
        if update.get("type") != "message_new":
            return
        obj = update.get("object") or {}
        message = obj.get("message") if isinstance(obj, dict) else None
        if not isinstance(message, dict) or message.get("out"):
            return
        text = str(message.get("text") or "").strip()
        if not text or not message.get("peer_id"):
            return

        command = text.split(maxsplit=1)[0].lower()
        peer_id = int(message["peer_id"])
        if command in {"/start", "!start", "/help", "!help", "помощь"}:
            await self._send(
                peer_id,
                "ZENTRIX VK-бот запущен. Доступные команды:\n"
                "/help — помощь\n"
                "/ping — проверка связи",
            )
        elif command in {"/ping", "!ping", "пинг"}:
            await self._send(peer_id, "ZENTRIX VK работает. Связь есть.")
        # Other messages are intentionally ignored until moderation and support
        # workflows are explicitly configured.

    async def run(self) -> None:
        if not self.configured:
            logger.info("VK bot is not configured; set VK_GROUP_TOKEN and numeric VK_GROUP_ID.")
            return

        timeout = aiohttp.ClientTimeout(total=35, connect=10)
        async with aiohttp.ClientSession(timeout=timeout) as self._session:
            logger.info("VK community bot starting for group ID %s.", self.group_id)
            while not self._stopping.is_set():
                try:
                    server_data = await self._get_long_poll_server()
                    server = server_data["server"]
                    key = server_data["key"]
                    ts = server_data["ts"]
                    while not self._stopping.is_set():
                        if self._session is None:
                            return
                        params = {
                            "act": "a_check",
                            "key": key,
                            "ts": ts,
                            "wait": 25,
                            "version": 3,
                        }
                        async with self._session.get(server, params=params) as response:
                            response.raise_for_status()
                            result = await response.json(content_type=None)
                        if "failed" in result:
                            code = int(result["failed"])
                            if code == 1:
                                ts = str(result.get("ts", ts))
                                continue
                            if code in {2, 3}:
                                logger.info("VK Long Poll session expired; refreshing server details.")
                                break
                            raise VKAPIError(f"VK Long Poll returned failure code {code}")
                        ts = str(result.get("ts", ts))
                        for update in result.get("updates", []):
                            try:
                                await self._handle_message(update)
                            except Exception:
                                logger.exception("Failed to process a VK update.")
                except asyncio.CancelledError:
                    raise
                except (aiohttp.ClientError, asyncio.TimeoutError, VKAPIError, ValueError):
                    logger.exception("VK Long Poll connection failed; retrying in 5 seconds.")
                    try:
                        await asyncio.wait_for(self._stopping.wait(), timeout=5)
                    except asyncio.TimeoutError:
                        pass

    async def stop(self) -> None:
        self._stopping.set()


async def run_vk_bot() -> None:
    await VKCommunityBot().run()
