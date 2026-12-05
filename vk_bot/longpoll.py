from __future__ import annotations

import asyncio
import logging
import os
import secrets
from collections import deque
from dataclasses import dataclass
from typing import Any

import aiohttp

logger = logging.getLogger("zentrix.vk")
VK_API_URL = "https://api.vk.ru/method/"


class VKAPIError(RuntimeError):
    """A VK API request failed without exposing credentials in the message."""


@dataclass
class LongPollConnection:
    server: str
    key: str
    ts: str


class VKLongPollBot:
    """Small VK community bot using Bots Long Poll API."""

    def __init__(self, token: str, group_id: int, api_version: str = "5.199") -> None:
        if not token.strip():
            raise ValueError("VK community token is empty")
        if group_id <= 0:
            raise ValueError("VK community ID must be a positive integer")
        self._token = token.strip()
        self.group_id = group_id
        self.api_version = api_version.strip() or "5.199"
        self._session: aiohttp.ClientSession | None = None
        self._seen: set[tuple[int, int]] = set()
        self._seen_order: deque[tuple[int, int]] = deque(maxlen=1000)

    async def run(self) -> None:
        timeout = aiohttp.ClientTimeout(total=40, connect=10, sock_read=35)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            self._session = session
            logger.info("VK community bot started (community_id=%s).", self.group_id)
            while True:
                try:
                    connection = await self._get_long_poll_connection()
                    await self._poll(connection)
                except asyncio.CancelledError:
                    raise
                except (aiohttp.ClientError, asyncio.TimeoutError, VKAPIError, ValueError):
                    logger.exception("VK Long Poll connection failed; reconnecting in 5 seconds.")
                    await asyncio.sleep(5)
                except Exception:
                    logger.exception("Unexpected VK bot error; reconnecting in 5 seconds.")
                    await asyncio.sleep(5)
            # ClientSession is closed by the async context manager.

    async def _api(self, method: str, **params: Any) -> Any:
        if self._session is None:
            raise RuntimeError("VK HTTP session is not initialized")
        payload = {
            **params,
            "access_token": self._token,
            "v": self.api_version,
        }
        async with self._session.post(f"{VK_API_URL}{method}", data=payload) as response:
            try:
                data = await response.json(content_type=None)
            except (ValueError, aiohttp.ContentTypeError) as exc:
                raise VKAPIError(f"{method}: VK returned an unreadable response") from exc
            if response.status >= 500:
                raise VKAPIError(f"{method}: VK server returned HTTP {response.status}")
            if response.status >= 400:
                raise VKAPIError(f"{method}: VK returned HTTP {response.status}")
        if isinstance(data, dict) and data.get("error"):
            error = data["error"]
            code = error.get("error_code", "unknown")
            message = str(error.get("error_msg", "unknown error"))[:180]
            raise VKAPIError(f"{method}: error {code}: {message}")
        if not isinstance(data, dict) or "response" not in data:
            raise VKAPIError(f"{method}: VK response has no result")
        return data["response"]

    async def _get_long_poll_connection(self) -> LongPollConnection:
        data = await self._api("groups.getLongPollServer", group_id=self.group_id)
        if not all(data.get(key) for key in ("server", "key", "ts")):
            raise VKAPIError("groups.getLongPollServer returned incomplete connection data")
        return LongPollConnection(
            server=str(data["server"]),
            key=str(data["key"]),
            ts=str(data["ts"]),
        )

    async def _poll(self, connection: LongPollConnection) -> None:
        if self._session is None:
            raise RuntimeError("VK HTTP session is not initialized")
        while True:
            params = {
                "act": "a_check",
                "key": connection.key,
                "ts": connection.ts,
                "wait": 25,
                "version": 3,
            }
            async with self._session.get(connection.server, params=params) as response:
                data = await response.json(content_type=None)
                if response.status >= 500:
                    raise VKAPIError(f"Long Poll server returned HTTP {response.status}")
                if response.status >= 400:
                    raise VKAPIError(f"Long Poll server returned HTTP {response.status}")

            if not isinstance(data, dict):
                raise VKAPIError("Long Poll server returned an invalid payload")

            failed = data.get("failed")
            if failed == 1:
                if data.get("ts") is not None:
                    connection.ts = str(data["ts"])
                continue
            if failed in (2, 3):
                # The key or event cursor expired. Obtain a fresh server/key/ts.
                return
            if failed:
                raise VKAPIError(f"Long Poll server failure code {failed}")

            if data.get("ts") is not None:
                connection.ts = str(data["ts"])

            for update in data.get("updates", []):
                await self._handle_update(update)

    async def _handle_update(self, update: dict[str, Any]) -> None:
        if update.get("type") != "message_new":
            return

        event_object = update.get("object") or {}
        message = event_object.get("message") or event_object
        if not isinstance(message, dict):
            return

        try:
            peer_id = int(message.get("peer_id", 0))
            sender_id = int(message.get("from_id", 0))
            message_id = int(message.get("id", 0))
        except (TypeError, ValueError):
            return

        # Ignore messages sent by communities, including the bot's own replies.
        try:
            is_outgoing = int(message.get("out", 0) or 0) != 0
        except (TypeError, ValueError):
            is_outgoing = True
        if peer_id <= 0 or sender_id <= 0 or is_outgoing:
            return

        if message_id:
            event_key = (peer_id, message_id)
            if event_key in self._seen:
                return
            if len(self._seen_order) == self._seen_order.maxlen:
                oldest = self._seen_order.popleft()
                self._seen.discard(oldest)
            self._seen_order.append(event_key)
            self._seen.add(event_key)

        text = str(message.get("text") or "").strip()
        reply = self._build_reply(text)
        if reply:
            await self._send_message(peer_id, reply)

    @staticmethod
    def _build_reply(text: str) -> str | None:
        command = text.strip().casefold()
        command = command.split(maxsplit=1)[0] if command else ""

        if command in {"/start", "start", "!start", "начать"}:
            return (
                "Здравствуйте! Это ZENTRIX — бот сообщества. "
                "Напишите «помощь», чтобы посмотреть доступные команды."
            )
        if command in {"/help", "help", "!help", "помощь", "команды"}:
            return (
                "Команды ZENTRIX:\n"
                "• помощь — список команд\n"
                "• ping — проверить, работает ли бот"
            )
        if command in {"/ping", "ping", "!ping", "пинг"}:
            return "ZENTRIX VK работает."
        return None

    async def _send_message(self, peer_id: int, text: str) -> None:
        await self._api(
            "messages.send",
            peer_id=peer_id,
            random_id=secrets.randbelow(2_147_483_647) + 1,
            message=text[:3500],
        )


def create_vk_bot_from_env() -> VKLongPollBot | None:
    token = os.getenv("VK_GROUP_TOKEN", "").strip()
    raw_group_id = os.getenv("VK_GROUP_ID", "").strip()
    api_version = os.getenv("VK_API_VERSION", "5.199").strip()

    if not token and not raw_group_id:
        logger.info("VK bot is not configured; set VK_GROUP_TOKEN and VK_GROUP_ID to enable it.")
        return None
    if not token or not raw_group_id:
        logger.error("VK bot requires both VK_GROUP_TOKEN and VK_GROUP_ID; integration stays disabled.")
        return None
    try:
        group_id = int(raw_group_id)
    except ValueError:
        logger.error("VK_GROUP_ID must be a positive integer; VK bot integration stays disabled.")
        return None
    if group_id <= 0:
        logger.error("VK_GROUP_ID must be a positive integer; VK bot integration stays disabled.")
        return None
    return VKLongPollBot(token, group_id, api_version)
