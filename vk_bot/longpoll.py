from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timezone
from collections import deque
from dataclasses import dataclass
from typing import Any

import aiohttp

from vk_bot.features import VKCommunityFeatures
from vk_bot.antiraid import AntiRaidGuard
from vk_bot.ui import card, main_keyboard, response, success, warning
from vk_bot.recruitment import RecruitmentManager
from vk_bot.service_chats import ServiceChatRegistry, owner_ids, is_ceo
from vk_bot.targeting import parse_target_reference, rebuild_command, target_argument_index
from vk_bot.ceo_admin import CEOAdminStore, is_private_ceo_confirmation_context
from vk_bot.promo_codes import PromoManager
from vk_bot.giveaways import GiveawayManager
from vk_bot.winter_event import WinterEventManager

logger = logging.getLogger("zentrix.vk")
VK_API_URL = "https://api.vk.ru/method/"

def _normalize_giveaway_comment(value: Any) -> str:
    """Normalize a wall comment for exact giveaway keyword matching."""
    return re.sub(r"[\s.!?,]+$", "", str(value or "").casefold().strip()).strip()


WELCOME_TEXT = success(
    "ZENTRIX подключён",
    "Бот готов к настройке и управлению беседой.\n\n"
    "▸ Выдайте ZENTRIX права администратора в настройках беседы.\n"
    "▸ Откройте /help, чтобы посмотреть доступные команды.\n"
    "▸ Проверьте отклик системы командой /ping.",
    "ZENTRIX · управление сообществом",
)


class VKAPIError(RuntimeError):
    """A VK API request failed without exposing credentials in the message."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SupportDeliveryResult:
    """Outcome of forwarding a ticket to the configured support conversation."""

    delivered: bool
    reason: str

    def __bool__(self) -> bool:
        return self.delivered


@dataclass
class LongPollConnection:
    server: str
    key: str
    ts: str


class VKLongPollBot:
    """VK community manager using Bots Long Poll API."""

    def __init__(self, token: str, group_id: int, api_version: str = "5.199") -> None:
        if not token.strip():
            raise ValueError("VK community token is empty")
        if group_id <= 0:
            raise ValueError("VK community ID must be a positive integer")
        self._token = token.strip()
        self.group_id = group_id
        self.api_version = api_version.strip() or "5.199"
        self._session: aiohttp.ClientSession | None = None
        self._started_at = time.monotonic()
        self.instance_id = secrets.token_hex(4)
        self._seen: set[tuple[int, int]] = set()
        self._seen_order: deque[tuple[int, int]] = deque(maxlen=1000)
        self._admin_cache: dict[int, tuple[float, set[int]]] = {}
        self.features = VKCommunityFeatures()
        self.antiraid = AntiRaidGuard(self.features.store.path)
        self.recruitment = RecruitmentManager(self.features.store.path)
        self.service_chats = ServiceChatRegistry(self.features.store.path)
        self.ceo_admin = CEOAdminStore(self.features.store.path)
        self.promos = PromoManager(self.features.store.path)
        self.giveaways = GiveawayManager(self.features.store)
        self.winter_event = WinterEventManager(self.features.store)
        self._pending_bot_leaves: dict[int, tuple[int, int, float]] = {}
        self._pending_demotions: dict[int, tuple[int, str, float]] = {}
        # Pending broadcasts are intentionally ephemeral and scoped to the owner ID.
        self._pending_system_broadcasts: dict[int, tuple[str, float]] = {}
        self._pending_ticket_replies: dict[int, tuple[int, float, int]] = {}

    async def run(self) -> None:
        timeout = aiohttp.ClientTimeout(total=40, connect=10, sock_read=35)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            self._session = session
            logger.info(
                "VK community bot started pid=%s instance_id=%s community_id=%s.",
                os.getpid(), self.instance_id, self.group_id,
            )
            sla_task = asyncio.create_task(
                self._support_sla_monitor(), name="zentrix-support-sla-monitor"
            )
            try:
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
            finally:
                sla_task.cancel()
                try:
                    await sla_task
                except asyncio.CancelledError:
                    pass
                self._session = None

    async def _support_sla_monitor(self) -> None:
        """Periodically escalate unanswered SLA breaches and notify support leadership."""
        try:
            interval = int(os.getenv("ZENTRIX_SUPPORT_SLA_INTERVAL_SECONDS", "300"))
        except ValueError:
            interval = 300
        interval = max(30, min(interval, 3600))
        while True:
            try:
                leadership = self.features.system_roles.group_members("Поддержка")
                recipients = sorted({
                    int(item["user_id"])
                    for item in leadership
                    if item.get("role_key") in {"support_lead", "senior_support"}
                    and int(item.get("user_id", 0)) > 0
                })
                if recipients:
                    escalated = self.features.store.auto_escalate_overdue_support_tickets()
                    for ticket in escalated:
                        priority = str(ticket.get("support_priority") or "normal").upper()
                        overdue_hours = max(1, int(ticket["overdue_seconds"]) // 3600)
                        title = f"Нарушение SLA · обращение #{ticket['id']}"
                        body = (
                            f"Обращение #{ticket['id']} не получило первого ответа в установленный срок.\n"
                            f"Пользователь: VK ID {ticket['user_id']}\n"
                            f"Приоритет: {priority}\n"
                            f"Просрочка: {overdue_hours} ч.\n"
                            f"Текст: {str(ticket['message'])[:500]}\n\n"
                            "Обращение автоматически отмечено как эскалированное. "
                            f"Откройте /support view {ticket['id']} для проверки."
                        )
                        for recipient_id in recipients:
                            try:
                                notification_id = self.features.notifications.add(
                                    title=title,
                                    body=body,
                                    kind="support_sla_escalation",
                                    peer_id=recipient_id,
                                    user_id=recipient_id,
                                )
                            except Exception:
                                logger.exception(
                                    "Could not persist SLA escalation notification: ticket_id=%s recipient_id=%s",
                                    ticket["id"], recipient_id,
                                )
                                continue
                            try:
                                await self._send_message(recipient_id, f"{title}\n\n{body}")
                            except Exception:
                                # Keep the persistent notification pending when VK DM is unavailable.
                                logger.warning(
                                    "SLA escalation DM failed; notification remains pending: ticket_id=%s recipient_id=%s",
                                    ticket["id"], recipient_id,
                                )
                            else:
                                self.features.notifications.mark_delivered(notification_id)
                    if escalated:
                        logger.info(
                            "Automatically escalated %s overdue support tickets.",
                            len(escalated),
                        )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Support SLA monitoring cycle failed.")
            await asyncio.sleep(interval)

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
            try:
                numeric_code = int(code)
            except (TypeError, ValueError):
                numeric_code = None
            raise VKAPIError(f"{method}: error {code}: {message}", code=numeric_code)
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
        retry_delay = 1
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
                return
            if failed:
                raise VKAPIError(f"Long Poll server failure code {failed}")

            # Do not acknowledge a batch until every update has been handled.
            # If a handler fails, reconnecting with the previous ts replays the batch.
            next_ts = str(data["ts"]) if data.get("ts") is not None else connection.ts
            try:
                for update in data.get("updates", []):
                    await self._handle_update(update)
            except asyncio.CancelledError:
                raise
            except Exception:
                # Keep the old cursor and retry this batch on the same connection.
                # Successful earlier events are skipped by the in-memory dedupe cache.
                logger.exception(
                    "VK Long Poll update failed; retrying the unacknowledged batch in %s seconds.",
                    retry_delay,
                )
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, 30)
                continue
            connection.ts = next_ts
            retry_delay = 1

    async def _notify_antiraid_spike(self, peer_id: int, raid: dict[str, Any]) -> None:
        """Persist an AntiRaid detection and attempt delivery without breaking join handling."""
        try:
            self.features.store.audit(
                peer_id, 0, "antiraid_spike_detected", None,
                f"joins={raid['count']};window={raid['window_seconds']}",
            )
        except Exception:
            logger.exception(
                "Could not persist AntiRaid alert audit for peer_id=%s", peer_id
            )
        try:
            await self._send_message(
                peer_id,
                card(
                    "Защита · Обнаружен всплеск вступлений",
                    f"▸ Интервал: {raid['window_seconds']} сек.\n"
                    f"▸ Новых участников: {raid['count']}\n"
                    "▸ Событие записано в журнал. Автоматическое исключение не выполняется.",
                    "ZENTRIX · AntiRaid",
                    "▴",
                ),
            )
        except Exception:
            logger.exception(
                "Could not deliver AntiRaid alert for peer_id=%s", peer_id
            )

    async def _handle_update(self, update: dict[str, Any]) -> None:
        """Process one update and remember it only after successful handling."""
        if update.get("type") != "message_new":
            logger.info(
                "VK non-message update received pid=%s instance_id=%s event_type=%s",
                os.getpid(), self.instance_id, str(update.get("type") or "<unknown>"),
            )
            await self._process_update(update)
            return

        event_object = update.get("object") or {}
        message = event_object.get("message") or event_object
        if not isinstance(message, dict):
            await self._process_update(update)
            return
        try:
            peer_id = int(message.get("peer_id", 0))
            message_id = int(message.get("id", 0) or 0)
            conversation_message_id = int(message.get("conversation_message_id", 0) or 0)
        except (TypeError, ValueError):
            await self._process_update(update)
            return

        # Some legacy tests and integrations construct the bot without __init__.
        if not hasattr(self, "_seen"):
            self._seen = set()
        if not hasattr(self, "_seen_order"):
            self._seen_order = deque(maxlen=1000)

        # VK payloads may omit "id" (or send it as 0) while still providing
        # conversation_message_id. Prefer the globally unique message id when present.
        dedupe_id = message_id if message_id > 0 else conversation_message_id
        event_key = (peer_id, dedupe_id) if peer_id > 0 and dedupe_id > 0 else None
        raw_text = str(message.get("text") or "").strip()
        command_name = raw_text.split(maxsplit=1)[0][:40] if raw_text else "<empty>"
        logger.info(
            "VK update received pid=%s peer_id=%s message_id=%s conversation_message_id=%s command=%r",
            os.getpid(), peer_id, message_id, conversation_message_id, command_name,
        )
        if event_key and event_key in self._seen:
            logger.warning(
                "VK duplicate update skipped pid=%s peer_id=%s dedupe_id=%s",
                os.getpid(), peer_id, dedupe_id,
            )
            return
        if event_key is None:
            logger.warning(
                "VK update has no usable dedupe key pid=%s peer_id=%s message_id=%s conversation_message_id=%s",
                os.getpid(), peer_id, message_id, conversation_message_id,
            )

        await self._process_update(update)
        logger.info(
            "VK update processed pid=%s peer_id=%s message_id=%s",
            os.getpid(), peer_id, message_id,
        )

        if event_key:
            if len(self._seen_order) == self._seen_order.maxlen:
                oldest = self._seen_order.popleft()
                self._seen.discard(oldest)
            self._seen_order.append(event_key)
            self._seen.add(event_key)

    async def _process_wall_reply(self, update: dict[str, Any]) -> None:
        """Handle free-entry giveaway comments on the community's wall."""
        obj = update.get("object") or {}
        if not isinstance(obj, dict):
            return
        try:
            post_id = int(obj.get("post_id", 0))
            comment_id = int(obj.get("id", 0))
            user_id = int(obj.get("from_id", 0))
            owner_id = int(obj.get("owner_id", -self.group_id))
        except (TypeError, ValueError):
            return
        logger.info(
            "VK wall reply parsed pid=%s instance_id=%s post_id=%s comment_id=%s user_id=%s owner_id=%s",
            os.getpid(), self.instance_id, post_id, comment_id, user_id, owner_id,
        )
        if (
            post_id <= 0 or comment_id <= 0 or user_id <= 0
            or owner_id not in {-self.group_id, self.group_id}
            or user_id == self.group_id
        ):
            if user_id <= 0:
                identity_fields = {
                    key: obj.get(key)
                    for key in (
                        "from_id", "user_id", "created_by", "signer_id",
                        "owner_id", "post_id", "id", "reply_to_user",
                        "reply_to_comment",
                    )
                    if key in obj
                }
                comment_text = str(obj.get("text") or "")
                logger.warning(
                    "VK wall reply author diagnostic pid=%s instance_id=%s object_keys=%s identity_fields=%s text_length=%s giveaway_keyword_match=%s",
                    os.getpid(), self.instance_id, sorted(obj.keys()),
                    identity_fields, len(comment_text),
                    _normalize_giveaway_comment(comment_text) == "участвую",
                )
            logger.warning(
                "VK wall reply ignored because identifiers are invalid pid=%s post_id=%s comment_id=%s user_id=%s owner_id=%s",
                os.getpid(), post_id, comment_id, user_id, owner_id,
            )
            return
        comment = _normalize_giveaway_comment(obj.get("text"))
        if comment != "участвую":
            logger.info(
                "VK wall reply ignored: giveaway keyword did not match pid=%s post_id=%s comment_id=%s",
                os.getpid(), post_id, comment_id,
            )
            return
        logger.info(
            "VK giveaway keyword matched pid=%s post_id=%s comment_id=%s user_id=%s",
            os.getpid(), post_id, comment_id, user_id,
        )
        if self.giveaways.comment_was_replied(comment_id):
            return

        giveaway = self.giveaways.active_for_post(-self.group_id, post_id)
        if giveaway:
            added = self.giveaways.register_entry(int(giveaway["id"]), user_id, comment_id)
            reply_text = (
                "✦ Вы приняты в розыгрыш! Ваше участие зарегистрировано."
                if added else
                "✦ Вы уже участвуете в этом розыгрыше. Повторная запись не требуется."
            )
        else:
            reply_text = "❌ На данный момент розыгрыш не проводится"

        await self._api(
            "wall.createComment",
            owner_id=-self.group_id,
            post_id=post_id,
            from_group=self.group_id,
            reply_to_comment=comment_id,
            message=reply_text,
            guid=f"zentrix-giveaway-reply-{comment_id}",
        )
        self.giveaways.mark_comment_replied(comment_id, post_id)

    async def _process_update(self, update: dict[str, Any]) -> None:
        if update.get("type") == "wall_reply_new":
            await self._process_wall_reply(update)
            return
        if update.get("type") != "message_new":
            return

        event_object = update.get("object") or {}
        message = event_object.get("message") or event_object
        if not isinstance(message, dict):
            return

        try:
            peer_id = int(message.get("peer_id", 0))
        except (TypeError, ValueError):
            return
        if peer_id <= 0:
            return
        if self.ceo_admin.is_blacklisted("chat", peer_id):
            return

        # VK reports adding a community to a chat as a service action in message_new.
        action = message.get("action") or {}
        if (
            peer_id >= 2_000_000_000
            and action.get("type") == "chat_invite_user"
        ):
            try:
                invited_member = int(action.get("member_id", 0))
            except (TypeError, ValueError):
                invited_member = 0
            if invited_member in {-self.group_id, self.group_id}:
                await self._send_message(peer_id, WELCOME_TEXT)
                logger.info("Bot was added to conversation peer_id=%s.", peer_id)
                return
            if invited_member > 0:
                global_ban = self.ceo_admin.is_blacklisted("user", invited_member)
                if global_ban and not is_ceo(invited_member):
                    removed, removal_error = await self.remove_chat_member(peer_id, invited_member)
                    self.service_chats.admin_log(0, "global_blacklist_join", invited_member,
                        f"peer_id={peer_id};removed={removed};reason={global_ban.get('reason', '')}")
                    if not removed:
                        logger.warning("Global blacklist user %s could not be removed from %s: %s", invited_member, peer_id, removal_error)
                    return
                service_chat = self.service_chats.get(peer_id)
                if service_chat and not is_ceo(invited_member):
                    staff = self.service_chats.staff_access(invited_member)
                    if not staff["active"] or staff["rank"] < int(service_chat["min_role_level"]):
                        removed, removal_error = await self.remove_service_chat_member(peer_id, invited_member)
                        full_name = f"ID {invited_member}"
                        try:
                            profiles = await self._api("users.get", user_ids=invited_member)
                            if isinstance(profiles, list) and profiles:
                                profile = profiles[0]
                                full_name = " ".join(
                                    part for part in (
                                        str(profile.get("first_name") or "").strip(),
                                        str(profile.get("last_name") or "").strip(),
                                    ) if part
                                ) or full_name
                        except Exception as exc:
                            logger.info("Could not resolve service-chat entrant ID %s: %s", invited_member, exc)
                        if removed:
                            await self._notify_service_security(
                                f"🚨 Попытка входа постороннего [id{invited_member}|{full_name}] "
                                f"в служебный чат «{service_chat['title']}». Пользователь исключен."
                            )
                            self.service_chats.admin_log(
                                0, "service_chat_unauthorized_join", invited_member,
                                f"peer_id={peer_id};title={service_chat['title']};rank={staff['rank']};required={service_chat['min_role_level']}"
                            )
                        else:
                            logger.warning(
                                "Could not remove unauthorized user %s from service chat %s: %s",
                                invited_member, peer_id, removal_error,
                            )
                            await self._notify_service_security(
                                f"⚠️ Не удалось исключить ID {invited_member} из служебного чата "
                                f"«{service_chat['title']}». Проверьте права ZENTRIX. Ошибка: {removal_error}"
                            )
                        return
                ban = self.features.store.active_ban(peer_id, invited_member)
                if ban:
                    removed, result = await self.remove_chat_member(peer_id, invited_member)
                    if removed:
                        self.features.store.audit(
                            peer_id, 0, "banned_member_rejected", invited_member,
                            str(ban.get("reason", "")),
                        )
                        logger.info(
                            "Blocked re-entry for banned member_id=%s in peer_id=%s.",
                            invited_member, peer_id,
                        )
                    else:
                        logger.warning(
                            "Could not remove banned member_id=%s from peer_id=%s: %s",
                            invited_member, peer_id, result,
                        )
                        await self._send_message(
                            peer_id,
                            card(
                                "Защита · Повторный вход заблокирован",
                                f"▸ Пользователь: ID {invited_member}\n"
                                "▸ VK не разрешил автоматически исключить участника.\n"
                                "▸ Проверьте права администратора у ZENTRIX.",
                                icon="▴",
                            ),
                        )
                    return
                raid = self.antiraid.record_join(peer_id, invited_member)
                if raid["triggered"]:
                    await self._notify_antiraid_spike(peer_id, raid)
                await self._send_message(
                    peer_id,
                    card(
                        "Добро пожаловать",
                        f"Рады видеть вас в беседе.\n\n▸ Участник: ID {invited_member}\n"
                        "▸ Правила беседы: /rules\n▸ Навигация и команды: /help",
                        icon="✦",
                    ),
                )
                return

        try:
            sender_id = int(message.get("from_id", 0))
            message_id = int(message.get("id", 0))
        except (TypeError, ValueError):
            return

        try:
            is_outgoing = int(message.get("out", 0) or 0) != 0
        except (TypeError, ValueError):
            is_outgoing = True
        if sender_id <= 0 or is_outgoing:
            return

        # A globally blocked user must not reach recruitment, commands, or moderation handlers.
        # CEO immunity is enforced by CEOAdminStore and is_ceo, not by mutable database roles.
        if self.ceo_admin.is_user_blocked(sender_id):
            return

        if self.ceo_admin.maintenance_enabled() and not is_ceo(sender_id):
            await self._send_message(
                peer_id,
                card(
                    "Техническое обслуживание",
                    "ZENTRIX временно находится на техническом обслуживании.\n"
                    "Выполнение команд ограничено. Попробуйте повторить запрос позднее.",
                    icon="▴",
                ),
            )
            return
        if self.ceo_admin.is_blacklisted("chat", peer_id):
            return

        text = str(message.get("text") or "").strip()
        ticket_payload_action = False
        raw_payload = message.get("payload")
        if raw_payload:
            try:
                payload = json.loads(raw_payload) if isinstance(raw_payload, str) else raw_payload
            except (TypeError, ValueError):
                payload = {}
            if isinstance(payload, dict) and payload.get("zentrix_action") in {
                "ticket_take", "ticket_reply_hint", "ticket_close"
            }:
                ticket_id_value = payload.get("ticket_id")
                if str(ticket_id_value).isdigit():
                    ticket_id = int(ticket_id_value)
                    action = payload["zentrix_action"]
                    if action == "ticket_reply_hint":
                        self._pending_ticket_replies[sender_id] = (
                            ticket_id, time.monotonic() + 600, peer_id
                        )
                    text = {
                        "ticket_take": f"/support take {ticket_id}",
                        "ticket_reply_hint": f"/ticketreply {ticket_id}",
                        "ticket_close": f"/ticketclose {ticket_id}",
                    }[action]
                    ticket_payload_action = True

        if not ticket_payload_action and text:
            pending_reply = self._consume_ticket_reply_draft(sender_id, peer_id, text)
            if pending_reply:
                text = pending_reply
                ticket_payload_action = True

        # Registration is tied to the VK account ID. Existing users are migrated
        # from the legacy users table; new users must start the community DM.
        if not is_ceo(sender_id) and not self.features.store.is_registered(sender_id):
            is_private = peer_id == sender_id
            normalized_text = text.casefold().strip()
            parsed_start = self.features.parse_command(text)
            starts_registration = (
                normalized_text in {"начать", "старт", "start", "начать регистрацию"}
                or bool(parsed_start and parsed_start[0] in {"start", "начать", "старт"})
            )
            if is_private and starts_registration:
                self.features.store.register_user(sender_id, source="dm_start")
                self.features.economy.ensure_account(sender_id)
                await self._send_message(
                    peer_id,
                    "✦ Регистрация ZENTRIX завершена. Ваш VK ID сохранён, доступ к командам открыт.\n"
                    "Используйте /help, чтобы посмотреть возможности бота.",
                    main_keyboard(),
                )
                return

            if is_private:
                parsed_private = self.features.parse_command(text)
                if parsed_private:
                    prompt_claimed_at = time.time()
                    if self.features.store.claim_registration_prompt(
                        peer_id, sender_id, now=prompt_claimed_at
                    ):
                        keyboard = {
                            "one_time": True,
                            "buttons": [[{
                                "action": {"type": "text", "label": "Начать"},
                                "color": "primary",
                            }]],
                        }
                        try:
                            await self._send_message(
                                peer_id,
                                "◈ Перед использованием команд ZENTRIX необходимо зарегистрироваться. "
                                "Нажмите «Начать» или отправьте /start.",
                                keyboard,
                            )
                        except Exception:
                            self.features.store.release_registration_prompt(peer_id, sender_id, prompt_claimed_at)
                            logger.exception(
                                "Could not send private registration prompt to user_id=%s.",
                                sender_id,
                            )
                    return
                # Unregistered private-message users must not reach any bot feature,
                # including text-triggered recruitment or non-command handlers.
                return
            elif peer_id >= 2_000_000_000:
                prompt_claimed_at = time.time()
                if self.features.store.claim_registration_prompt(
                    peer_id, sender_id, now=prompt_claimed_at
                ):
                    registration_url = f"https://vk.me/club{self.group_id}"
                    keyboard = {
                        "one_time": True,
                        "buttons": [[{
                            "action": {
                                "type": "open_link",
                                "link": registration_url,
                                "label": "Пройти регистрацию",
                            },
                            "color": "primary",
                        }]],
                    }
                    try:
                        await self._send_message(
                            peer_id,
                            "◈ Для использования команд ZENTRIX сначала пройдите регистрацию.\n"
                            "Откройте личные сообщения сообщества по кнопке ниже и отправьте /start.\n"
                            "Обычное общение в беседе не ограничивается.",
                            keyboard,
                        )
                    except Exception:
                        self.features.store.release_registration_prompt(peer_id, sender_id, prompt_claimed_at)
                        logger.exception(
                            "Could not send conversation registration prompt to peer_id=%s user_id=%s.",
                            peer_id,
                            sender_id,
                        )
                return

        text, target_error = await self._normalize_target_command(text, message, peer_id)
        if target_error:
            await self._send_message(peer_id, response(target_error))
            return

        # Project-wide announcements are accepted only in the community's private messages.
        if peer_id == sender_id and sender_id in owner_ids():
            normalized = text.casefold()
            if normalized in {"/sysmsg", "!sysmsg", "+sysmsg", "-sysmsg"} or normalized.startswith(("/sysmsg ", "!sysmsg ", "+sysmsg ", "-sysmsg ")):
                parts = text.split(maxsplit=1)
                announcement = parts[1].strip() if len(parts) > 1 else ""
                if not announcement:
                    await self._send_message(peer_id, "Использование: /sysmsg текст уведомления")
                    return
                if len(announcement) > 2700:
                    await self._send_message(peer_id, "Текст уведомления слишком длинный. Максимум — 2700 символов, чтобы поместился официальный шаблон.")
                    return
                self._pending_system_broadcasts[sender_id] = (announcement, asyncio.get_running_loop().time() + 300)
                keyboard = {
                    "one_time": True,
                    "inline": False,
                    "buttons": [
                        [{"action": {"type": "text", "label": "Подтвердить рассылку"}, "color": "positive"}],
                        [{"action": {"type": "text", "label": "Отменить"}, "color": "negative"}],
                    ],
                }
                chats = self.features.store.active_chat_peer_ids()
                await self._send_message(
                    peer_id,
                    "📢 ПРЕДПРОСМОТР СИСТЕМНОГО УВЕДОМЛЕНИЯ\n\n"
                    "Уважаемые участники и администрация конференции!\n\n"
                    + announcement
                    + f"\n\n» Отправитель: [id{sender_id}|Руководство проекта]\n"
                    "» Тип оповещения: Официальная рассылка\n"
                    f"» Дата: {datetime.now(timezone.utc).strftime('%d.%m.%Y')}\n\n"
                    "Отвечать на данное сообщение не требуется. Желаем приятного общения!\n\n"
                    + f"Получателей: {len(chats)} бесед.\n"
                    "Подтверди отправку кнопкой ниже. Подтверждение действует 5 минут.",
                    keyboard,
                )
                return

            pending = self._pending_system_broadcasts.get(sender_id)
            if normalized == "отменить" and pending:
                self._pending_system_broadcasts.pop(sender_id, None)
                await self._send_message(peer_id, "Рассылка отменена.")
                return
            if normalized == "подтвердить рассылку" and pending:
                self._pending_system_broadcasts.pop(sender_id, None)
                announcement, expires_at = pending
                if asyncio.get_running_loop().time() > expires_at:
                    await self._send_message(peer_id, "Срок подтверждения истёк. Создай рассылку заново командой /sysmsg.")
                    return
                chats = self.features.store.active_chat_peer_ids()
                if not chats:
                    await self._send_message(peer_id, "Нет активных бесед для рассылки.")
                    return
                sender_name = "Руководство проекта"
                try:
                    profile = await self._api("users.get", user_ids=sender_id)
                    if isinstance(profile, list) and profile:
                        first_name = str(profile[0].get("first_name") or "").strip()
                        last_name = str(profile[0].get("last_name") or "").strip()
                        full_name = f"{first_name} {last_name}".strip()
                        if full_name:
                            sender_name = full_name
                except Exception as exc:
                    logger.info("Could not resolve system announcement sender name for ID %s: %s", sender_id, exc)
                date_label = datetime.now(timezone.utc).strftime("%d.%m.%Y")
                formatted_announcement = (
                    "📢 СИСТЕМНОЕ УВЕДОМЛЕНИЕ | ZENTRIX\n\n"
                    "Уважаемые участники и администрация конференции!\n\n"
                    f"{announcement}\n\n"
                    f"» Отправитель: [id{sender_id}|{sender_name}] (Руководство проекта)\n"
                    "» Тип оповещения: Официальная рассылка\n"
                    f"» Дата: {date_label}\n\n"
                    "Отвечать на данное сообщение не требуется. Желаем приятного общения!"
                )
                sent = 0
                failed = 0
                for target_peer in chats:
                    try:
                        await self._send_message(target_peer, formatted_announcement)
                        sent += 1
                    except Exception as exc:
                        failed += 1
                        logger.warning("System announcement failed for peer_id=%s: %s", target_peer, exc)
                    await asyncio.sleep(0.35)
                await self._send_message(
                    peer_id,
                    "✅ Рассылка завершена.\n"
                    f"Успешно: {sent}\nОшибок: {failed}\nВсего бесед: {len(chats)}",
                )
                logger.info(
                    "System announcement completed by owner_id=%s: sent=%s failed=%s total=%s",
                    sender_id, sent, failed, len(chats),
                )
                return

        # CEO-only service-chat registry and emergency staff dismissal commands.
        if is_ceo(sender_id):
            ceo_reply = await self._handle_ceo_service_command(
                peer_id, sender_id, text,
                reference_id=message_id if message_id > 0 else None,
            )
            if ceo_reply is not None:
                await self._send_message(peer_id, ceo_reply[0], ceo_reply[1])
                return

        parsed_user_command = self.features.parse_command(text)
        if parsed_user_command and parsed_user_command[0] in {"winter", "advent", "адвент"}:
            args = parsed_user_command[1]
            if args and args[0].casefold() == "claim":
                requested_day = None
                if len(args) > 1:
                    try:
                        requested_day = int(args[1])
                    except ValueError:
                        await self._send_message(peer_id, "Укажите номер дня от 1 до 14.")
                        return
                result = self.winter_event.claim_day(sender_id, requested_day)
                if result.get("ok"):
                    reply = success(
                        "Награда получена",
                        f"▸ День: {result['day']}\n▸ Начислено: +{result['reward']} зимних очков\n"
                        f"▸ Всего: {result['points']} очков",
                        "ZENTRIX · Зимнее событие",
                    )
                else:
                    reasons = {
                        "event_not_active": "Событие сейчас не активно или уже завершено.",
                        "invalid_day": "День календаря должен быть от 1 до 14.",
                        "day_locked": f"Этот день ещё закрыт. Сейчас доступен день №{result.get('current_day', 1)}.",
                        "already_claimed": f"Награда за день №{result.get('day')} уже получена.",
                    }
                    reply = warning("Адвент-календарь", reasons.get(result.get("reason"), "Не удалось получить награду."))
            else:
                calendar = self.winter_event.calendar(sender_id)
                if calendar["status"] == "upcoming":
                    reply = card("Зимнее событие", "Адвент-календарь откроется 23 декабря 2026 года.")
                elif calendar["status"] == "finished":
                    reply = card(
                        "Зимнее событие завершено",
                        f"▸ Ваш результат: {calendar['points']} очков\n▸ Спасибо за участие!",
                        "ZENTRIX · Зимнее событие",
                    )
                else:
                    lines = []
                    for day in calendar["days"]:
                        marker = "✦" if day["claimed"] else ("◈" if day["unlocked"] else "▪")
                        state_label = (
                            "получено" if day["claimed"]
                            else (f"+{day['reward']} очков" if day["unlocked"] else "закрыто")
                        )
                        lines.append(f"{marker} День {day['day']:02d} — {state_label}")
                    reply = card(
                        f"Адвент-календарь · день {calendar['day']} из 14",
                        "\n".join(lines)
                        + f"\n\nВаш баланс события: {calendar['points']} очков"
                        + "\nПолучить награду: /winter claim",
                        "23 декабря 2026 — 5 января 2027",
                    )
            await self._send_message(peer_id, reply, main_keyboard())
            return

        if parsed_user_command and parsed_user_command[0] in {"quest", "задание"}:
            args = parsed_user_command[1]
            if not args:
                quest = self.winter_event.quest()
                if not quest["available"]:
                    reply = warning("Новогоднее задание", "Сейчас нет активного задания.")
                else:
                    reply = card(
                        f"Задание дня · {quest['day']}/14",
                        f"{quest['question']}\n\nНаграда: +{quest['reward']} очков"
                        "\nОтветить: /quest ваш_ответ",
                        "ZENTRIX · Зимнее событие",
                    )
            else:
                result = self.winter_event.answer_quest(sender_id, " ".join(args))
                if result.get("ok"):
                    reply = success(
                        "Задание выполнено",
                        f"▸ Начислено: +{result['reward']} очков\n▸ Всего: {result['points']} очков",
                        "ZENTRIX · Зимнее событие",
                    )
                else:
                    reasons = {
                        "quest_not_available": "Сегодня нет активного задания.",
                        "incorrect_answer": "Ответ неверный. Проверьте формулировку и попробуйте ещё раз.",
                        "already_completed": "Задание на сегодня уже выполнено.",
                    }
                    reply = warning("Новогоднее задание", reasons.get(result.get("reason"), "Не удалось проверить ответ."))
            await self._send_message(peer_id, reply, main_keyboard())
            return

        if parsed_user_command and parsed_user_command[0] in {"wintertop", "зимнийтоп"}:
            leaders = self.winter_event.leaderboard(10)
            if not leaders:
                reply = card("Зимний рейтинг", "Пока нет участников с набранными очками.")
            else:
                lines = [
                    f"{index}. [id{int(item['user_id'])}|Участник] — {int(item['points'])} очков"
                    for index, item in enumerate(leaders, 1)
                ]
                reply = card("Зимний рейтинг · ТОП-10", "\n".join(lines), "ZENTRIX · Итоги 5 января")
            await self._send_message(peer_id, reply, main_keyboard())
            return

        if parsed_user_command and parsed_user_command[0] == "promo":
            promo_args = parsed_user_command[1]
            if len(promo_args) != 1:
                await self._send_message(peer_id, "Использование: /promo КОД")
                return
            redemption = self.promos.redeem(sender_id, promo_args[0])
            if not redemption["ok"]:
                await self._send_message(peer_id, "⛔ " + redemption["message"])
                return
            expires = datetime.fromtimestamp(float(redemption["expires_at"]), timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
            self.service_chats.admin_log(0, "promo_redeemed", sender_id,
                f"code={promo_args[0].upper()};tier={redemption['tier']};days={redemption['days']}")
            await self._send_message(peer_id,
                success(
                    "Промокод активирован",
                    f"▸ Подписка: {redemption['tier_name']}\n▸ Срок: {redemption['days']} дн.\n▸ Действует до: {expires}",
                    "ZENTRIX · подписки",
                ))
            return

        # Recruitment runs only in private messages or in the configured curator chat.
        recruitment_result = self.recruitment.handle_message(
            sender_id, peer_id, text, self.features.system_roles, self.features.store
        )
        if recruitment_result:
            try:
                await self._send_message(
                    peer_id, response(recruitment_result["text"]), recruitment_result.get("keyboard")
                )
                notify_user_id = recruitment_result.get("notify_user_id")
                if notify_user_id:
                    await self._send_message(
                        int(notify_user_id),
                        response(self.recruitment.candidate_notification(
                            int(recruitment_result.get("candidate_id") or 0)
                        )),
                    )
                if recruitment_result.get("notify_curators"):
                    raw_curators = os.getenv("RECRUITMENT_CURATORS_PEER_ID", "").strip()
                    if raw_curators.isdigit():
                        curator_peer = int(raw_curators)
                        candidate_id = int(recruitment_result["candidate_id"])
                        card_data = self.recruitment.curator_card(candidate_id)
                        if card_data:
                            await self._send_message(
                                curator_peer, response(card_data["text"]), card_data.get("keyboard")
                            )
                    else:
                        logger.warning("Recruitment passed, but RECRUITMENT_CURATORS_PEER_ID is not configured.")
            except Exception:
                logger.exception("Could not process recruitment message for user_id=%s.", sender_id)
            return

        previous_audit = self.features.store.recent_audit(peer_id, limit=1)
        previous_marker = self._audit_marker(previous_audit[0]) if previous_audit else None
        parsed = self.features.parse_command(
            text, self.features.store.command_prefix(peer_id)
        )
        pending_notification_ids = []
        if (
            peer_id == sender_id
            and parsed
            and parsed[0] in {"notifications", "уведомления", "оповещения"}
        ):
            pending_notification_ids = [
                int(row["id"])
                for row in self.features.notifications.pending(user_id=sender_id)
            ]
        if parsed and parsed[0] in {"antiraid", "raidstatus", "анти-рейд", "антирейд"}:
            args = parsed[1] if parsed[0] != "raidstatus" else ["status"]
            reply = await self.antiraid.handle_command(self, peer_id, sender_id, args)
        else:
            command_peer_id = sender_id if ticket_payload_action else peer_id
            reply = await self.features.handle_message(
                self, command_peer_id, sender_id, text, message
            )
            if parsed and parsed[0] == "report" and peer_id == sender_id and reply:
                match = re.search(r"ТИКЕТ\s+#(\d+)", reply, re.IGNORECASE)
                if match:
                    ticket_id = int(match.group(1))
                    delivery = await self._forward_ticket_to_support(ticket_id)
                    if delivery.delivered and delivery.reason == "delivered_without_keyboard":
                        reply += (
                            "\n\n✦ Обращение доставлено в техническую поддержку. "
                            "Кнопки действий не отправлены; используйте команды /ticket, "
                            "/ticketreply и /ticketclose."
                        )
                    elif delivery.delivered:
                        reply += "\n\n✦ Копия обращения отправлена в беседу технической поддержки."
                    elif delivery.reason == "access_denied":
                        reply += (
                            "\n\n▴ Тикет сохранён, но VK запретил отправку в беседу поддержки "
                            "(ошибка 917). Добавьте именно сообщество ZENTRIX в эту беседу "
                            "и проверьте, что ему разрешено отправлять сообщения."
                        )
                    elif delivery.reason == "not_configured":
                        reply += (
                            "\n\n▴ Тикет сохранён, но беседа технической поддержки не настроена. "
                            "Проверьте SUPPORT_PEER_ID и зарегистрированную служебную беседу."
                        )
                    else:
                        reply += (
                            "\n\n▴ Тикет сохранён, но VK не подтвердил его доставку в поддержку. "
                            "Обращение не потеряно; проверьте журнал бота и доступ сообщества к беседе."
                        )
            elif parsed and parsed[0] == "ticketmsg" and peer_id == sender_id and reply:
                if parsed[1] and parsed[1][0].isdigit() and "добавлено в тикет" in reply.casefold():
                    ticket_id = int(parsed[1][0])
                    delivery = await self._forward_ticket_message_to_support(ticket_id)
                    if delivery.delivered:
                        reply += "\n\n✦ Дополнение передано в очередь технической поддержки."
                    elif delivery.reason == "access_denied":
                        reply += "\n\n▴ Сообщение сохранено, но VK запретил отправку в беседу поддержки (ошибка 917)."
                    elif delivery.reason == "not_configured":
                        reply += "\n\n▴ Сообщение сохранено; служебная беседа поддержки не настроена."
                    else:
                        reply += "\n\n▴ Сообщение сохранено, но доставка в беседу поддержки не подтверждена."

        current_audit = self.features.store.recent_audit(peer_id, limit=1)
        if current_audit and self._audit_marker(current_audit[0]) != previous_marker:
            await self._notify_owner_audit(peer_id, current_audit[0])

        if parsed and parsed[0] in {"ticketreply", "ticketclose"} and parsed[1] and parsed[1][0].isdigit():
            ticket_id = int(parsed[1][0])
            delivery_reply = await self._deliver_ticket_update(parsed[0], ticket_id)
            if delivery_reply:
                reply = delivery_reply

        if reply:
            await self._send_message(peer_id, response(reply), main_keyboard())
            for notification_id in pending_notification_ids:
                try:
                    self.features.notifications.mark_delivered(notification_id)
                except Exception:
                    logger.exception(
                        "Notification %s was delivered but could not be marked as read.",
                        notification_id,
                    )

    def _consume_ticket_reply_draft(self, sender_id: int, peer_id: int, text: str) -> str | None:
        """Turn the next plain-text message into a reply only after staff clicked Reply."""
        pending = getattr(self, "_pending_ticket_replies", {}).get(sender_id)
        if not pending:
            return None
        ticket_id, expires_at, expected_peer = pending
        if time.monotonic() > expires_at:
            self._pending_ticket_replies.pop(sender_id, None)
            return None
        if peer_id != expected_peer:
            return None
        if not text.strip() or text.lstrip().startswith("/"):
            return None
        self._pending_ticket_replies.pop(sender_id, None)
        return f"/ticketreply {ticket_id} {text.strip()}"

    def _support_destination_peer(self) -> int | None:
        """Resolve the dedicated technical-support conversation without guessing."""
        configured = os.getenv("SUPPORT_PEER_ID", "").strip()
        if configured:
            try:
                peer_id = int(configured)
            except ValueError:
                logger.error("SUPPORT_PEER_ID must be a numeric VK conversation peer ID.")
                return None
            return peer_id if peer_id >= 2_000_000_000 else None

        try:
            chats = self.service_chats.list_all()
        except Exception:
            logger.exception("Could not read registered service conversations.")
            return None
        for chat in chats:
            title = str(chat.get("title") or "").casefold().replace("ё", "е")
            if "техподдерж" in title or "техническая поддержка" in title:
                peer_id = int(chat.get("peer_id") or 0)
                return peer_id if peer_id >= 2_000_000_000 else None
        return None

    @staticmethod
    def _ticket_action_keyboard(ticket_id: int) -> dict[str, Any]:
        """Text buttons carry signed-by-context command intent; permissions are rechecked."""
        def button(label: str, action: str, color: str) -> dict[str, Any]:
            return {
                "action": {
                    "type": "text",
                    "label": label,
                    "payload": json.dumps(
                        {"zentrix_action": action, "ticket_id": ticket_id},
                        ensure_ascii=False,
                    ),
                },
                "color": color,
            }

        return {
            "one_time": True,
            "inline": False,
            "buttons": [
                [
                    button("Взять в работу", "ticket_take", "primary"),
                    button("Ответить", "ticket_reply_hint", "secondary"),
                ],
                [button("Закрыть обращение", "ticket_close", "negative")],
            ],
        }

    async def _forward_ticket_to_support(self, ticket_id: int) -> SupportDeliveryResult:
        """Send a newly created private report to the dedicated technical-support chat."""
        support_peer = self._support_destination_peer()
        if not support_peer:
            logger.warning("Ticket #%s created, but SUPPORT_PEER_ID/technical support chat is not configured.", ticket_id)
            return SupportDeliveryResult(False, "not_configured")
        ticket = self.features.store.ticket_by_id(ticket_id)
        if not ticket:
            logger.error("Ticket #%s could not be loaded for support delivery.", ticket_id)
            return SupportDeliveryResult(False, "ticket_not_found")
        message = (
            f"◈ ZENTRIX · НОВОЕ ОБРАЩЕНИЕ #{ticket_id}\n\n"
            f"▸ Автор: [id{int(ticket['user_id'])}|Профиль VK] (ID {int(ticket['user_id'])})\n"
            f"▸ Приоритет: {'VIP' if ticket.get('is_priority') else 'обычный'}\n"
            f"▸ Статус: открыто\n\n"
            f"{str(ticket['message'])[:2500]}\n\n"
            f"Ответ автору: /ticketreply {ticket_id} текст\n"
            f"Просмотр: /ticket {ticket_id}"
        )
        try:
            await self._send_message(
                support_peer, message, self._ticket_action_keyboard(ticket_id)
            )
        except VKAPIError as exc:
            if exc.code != 917:
                logger.exception(
                    "VK API rejected support delivery for ticket #%s peer_id=%s.",
                    ticket_id, support_peer,
                )
                return SupportDeliveryResult(False, "vk_api_error")

            # A plain /ping can work while a keyboard-bearing send is rejected.
            # Retry once without the optional keyboard to isolate that case.
            logger.warning(
                "VK rejected ticket keyboard send with error 917; retrying plain message "
                "ticket_id=%s peer_id=%s.",
                ticket_id, support_peer,
            )
            try:
                await self._send_message(support_peer, message)
            except VKAPIError as retry_exc:
                if retry_exc.code == 917:
                    logger.error(
                        "VK denied plain support message too for ticket #%s peer_id=%s (error 917).",
                        ticket_id, support_peer,
                    )
                    return SupportDeliveryResult(False, "access_denied")
                logger.exception(
                    "VK rejected plain support fallback for ticket #%s peer_id=%s.",
                    ticket_id, support_peer,
                )
                return SupportDeliveryResult(False, "vk_api_error")
            except Exception:
                logger.exception(
                    "Plain support fallback failed for ticket #%s peer_id=%s.",
                    ticket_id, support_peer,
                )
                return SupportDeliveryResult(False, "delivery_error")
            logger.info(
                "Ticket #%s forwarded without action keyboard after VK rejected keyboard send.",
                ticket_id,
            )
            return SupportDeliveryResult(True, "delivered_without_keyboard")
        except Exception:
            logger.exception("Could not forward ticket #%s to support peer_id=%s.", ticket_id, support_peer)
            return SupportDeliveryResult(False, "delivery_error")
        logger.info("Ticket #%s forwarded to technical support peer_id=%s.", ticket_id, support_peer)
        return SupportDeliveryResult(True, "delivered")

    async def _forward_ticket_message_to_support(self, ticket_id: int) -> SupportDeliveryResult:
        """Forward a user's follow-up message to the same support conversation as the ticket."""
        support_peer = self._support_destination_peer()
        if not support_peer:
            return SupportDeliveryResult(False, "not_configured")
        ticket = self.features.store.ticket_by_id(ticket_id)
        if not ticket or not ticket.get("messages"):
            return SupportDeliveryResult(False, "ticket_not_found")
        last_message = ticket["messages"][-1]
        if last_message.get("is_staff"):
            return SupportDeliveryResult(False, "not_a_user_message")
        message = (
            f"✉ ZENTRIX · ДОПОЛНЕНИЕ К ОБРАЩЕНИЮ #{ticket_id}\n\n"
            f"Автор: [id{int(ticket['user_id'])}|Профиль VK] (ID {int(ticket['user_id'])})\n"
            f"Статус: {str(ticket.get('status') or 'open').upper()}\n\n"
            f"{str(last_message.get('message') or '')[:2500]}\n\n"
            f"Карточка: /support view {ticket_id}"
        )
        try:
            await self._send_message(
                support_peer, message, self._ticket_action_keyboard(ticket_id)
            )
        except VKAPIError as exc:
            if exc.code != 917:
                logger.exception(
                    "VK rejected support follow-up for ticket #%s peer_id=%s.",
                    ticket_id, support_peer,
                )
                return SupportDeliveryResult(False, "vk_api_error")
            try:
                await self._send_message(support_peer, message)
            except VKAPIError as retry_exc:
                if retry_exc.code == 917:
                    return SupportDeliveryResult(False, "access_denied")
                logger.exception(
                    "VK rejected plain support follow-up for ticket #%s peer_id=%s.",
                    ticket_id, support_peer,
                )
                return SupportDeliveryResult(False, "vk_api_error")
            except Exception:
                logger.exception(
                    "Plain support follow-up failed for ticket #%s peer_id=%s.",
                    ticket_id, support_peer,
                )
                return SupportDeliveryResult(False, "delivery_error")
        except Exception:
            logger.exception(
                "Could not forward support follow-up for ticket #%s peer_id=%s.",
                ticket_id, support_peer,
            )
            return SupportDeliveryResult(False, "delivery_error")
        return SupportDeliveryResult(True, "delivered")

    async def _deliver_ticket_update(self, command: str, ticket_id: int) -> str | None:
        """Deliver a support reply or closure notice to the ticket author exactly once."""
        ticket = self.features.store.ticket_by_id(ticket_id)
        if not ticket:
            return None

        try:
            if command == "ticketreply" and ticket.get("messages"):
                last_message = ticket["messages"][-1]
                if last_message.get("is_staff"):
                    await self._send_message(
                        int(ticket["user_id"]),
                        response(
                            f"Ответ поддержки · тикет #{ticket_id}\n\n"
                            f"{last_message['message']}\n\n"
                            f"Продолжить диалог: /ticketmsg {ticket_id} текст"
                        ),
                    )
                    return f"✦ Ответ по тикету #{ticket_id} отправлен автору в личные сообщения."
            elif command == "ticketclose":
                await self._send_message(
                    int(ticket["user_id"]),
                    response(
                        f"Тикет #{ticket_id} закрыт командой поддержки.\n"
                        f"Если вопрос решён, оцените ответ: /ticketrate {ticket_id} 5. "
                        "Если проблема осталась, создайте новое обращение через /report."
                    ),
                )
        except Exception:
            logger.exception("Could not deliver private support update for ticket_id=%s.", ticket_id)
            if command == "ticketreply":
                return (
                    f"Ответ сохранён в тикете #{ticket_id}, но VK не доставил личное сообщение. "
                    "Попросите автора открыть диалог с сообществом и повторите отправку."
                )
        return None

    async def _normalize_target_command(
        self, text: str, message: dict[str, Any], peer_id: int
    ) -> tuple[str, str | None]:
        """Resolve a target user from a reply, VK mention, or numeric ID."""
        custom_prefix = self.features.store.command_prefix(peer_id)
        # VK mention markup may contain spaces in the display name; collapse it
        # before shlex parsing so the target remains a single argument.
        text = re.sub(r"\[id(\d+)\|[^\]]+\]", r"\1", text)
        parsed = self.features.parse_command(text, custom_prefix)
        if not parsed:
            return text, None
        command, args = parsed
        target_index = target_argument_index(command, args)
        if target_index is None:
            return text, None

        reply = message.get("reply_message")
        reply_id = 0
        if isinstance(reply, dict):
            try:
                reply_id = int(reply.get("from_id", 0))
            except (TypeError, ValueError):
                reply_id = 0

        if reply_id > 0:
            # A reply is an explicit target selection. Insert it before options
            # (e.g. /givevip 2 30) instead of mistaking the first option for an ID.
            args.insert(target_index, str(reply_id))
        else:
            if len(args) <= target_index:
                return text, None
            reference = parse_target_reference(args[target_index])
            if reference is None:
                if args[target_index].startswith("@") or "vk.com/" in args[target_index].casefold():
                    return text, "⛔ Не удалось распознать упоминание. Используйте @username, [id123|Имя] или VK ID."
                return text, None
            kind, value = reference
            if kind == "id":
                target_id = int(value)
            else:
                try:
                    profiles = await self._api("users.get", user_ids=value)
                except Exception:
                    logger.exception("Could not resolve VK screen name %s.", value)
                    return text, f"⛔ Не удалось найти пользователя @{value} через VK. Проверьте упоминание и попробуйте снова."
                if not isinstance(profiles, list) or not profiles:
                    return text, f"⛔ Пользователь @{value} не найден."
                try:
                    target_id = int(profiles[0].get("id", 0))
                except (TypeError, ValueError):
                    target_id = 0
            if target_id <= 0:
                return text, "⛔ VK вернул некорректный ID пользователя."
            args[target_index] = str(target_id)

        raw = text.strip()
        prefix = next(
            (item for item in (custom_prefix, "/", "!", "+", "-") if item and raw.startswith(item)),
            "/",
        )
        return rebuild_command(command, args, prefix), None

    async def _handle_ceo_service_command(
        self, peer_id: int, sender_id: int, text: str,
        reference_id: int | None = None,
    ) -> tuple[str, dict[str, Any] | None] | None:
        normalized = text.strip().casefold()
        leave_pending = self._pending_bot_leaves.get(sender_id)
        if normalized in {"отменить выход", "подтвердить выход бота"} and leave_pending:
            target_peer, origin_peer_id, expires_at = leave_pending
            if not is_private_ceo_confirmation_context(sender_id, peer_id, origin_peer_id):
                return ("⛔ Подтверждение доступно только в том же личном диалоге с ботом, где был создан запрос.", None)
            if normalized == "отменить выход":
                self._pending_bot_leaves.pop(sender_id, None)
                return ("Выход бота отменён.", None)
            self._pending_bot_leaves.pop(sender_id, None)
            if asyncio.get_running_loop().time() > expires_at:
                return ("⌛ Подтверждение истекло. Создайте запрос /botleave заново.", None)
            try:
                await self._api("messages.removeChatUser", chat_id=target_peer - 2_000_000_000, member_id=-self.group_id)
            except Exception as exc:
                # Keep provider details in server logs; never echo raw API responses to chat.
                logger.warning("CEO botleave failed for peer_id=%s: %s", target_peer, exc)
                return ("⛔ Не удалось вывести бота из беседы. Проверьте, что ZENTRIX состоит в ней и имеет необходимые права.", None)
            try:
                self.service_chats.admin_log(sender_id, "bot_left_conversation", target_peer, "confirmed_by_ceo")
            except Exception:
                # VK already completed the leave operation; an audit DB failure must not
                # misreport the external action as failed.
                logger.exception("Bot left peer_id=%s but audit logging failed.", target_peer)
                return (f"✅ ZENTRIX вышел из беседы peer_id={target_peer}. ⚠️ Не удалось сохранить запись аудита.", None)
            return (f"✅ ZENTRIX вышел из беседы peer_id={target_peer}.", None)

        pending = self._pending_demotions.get(sender_id)
        if normalized == "подтвердить увольнение" and pending:
            self._pending_demotions.pop(sender_id, None)
            target_id, reason, expires_at = pending
            if asyncio.get_running_loop().time() > expires_at:
                return ("⌛ Подтверждение истекло. Создайте запрос /demoteall заново.", None)
            result = await self._execute_demoteall(sender_id, target_id, reason)
            return (result, None)
        if normalized == "отменить увольнение" and pending:
            self._pending_demotions.pop(sender_id, None)
            return ("Операция отменена. Изменения не внесены.", None)
        parsed = self.features.parse_command(text)
        if not parsed:
            return None
        command, args = parsed
        if command not in {"addservicechat", "setservicelevel", "delservicechat", "servicechats", "demoteall", "setcurator", "delcurator", "gblacklist", "botleave", "ceoaudit", "maintenance", "givevip", "genpromo", "staffreport", "globalstats", "sysinfo", "backup", "backups", "notify", "givemoney", "giverubles"}:
            return None

        if command == "addservicechat":
            if peer_id < 2_000_000_000:
                return ("Команду /addservicechat нужно вызвать непосредственно в служебной беседе.", None)
            if len(args) < 2:
                return ("Использование: /addservicechat уровень название", None)
            try:
                level = int(args[0])
            except ValueError:
                return ("Уровень должен быть числом от 1 до 4.", None)
            if not 1 <= level <= 4:
                return ("Уровень должен быть от 1 до 4.", None)
            title = " ".join(args[1:]).strip()
            if not title or len(title) > 100:
                return ("Название должно содержать от 1 до 100 символов.", None)
            if not await self.bot_is_chat_admin(peer_id):
                return ("⛔ Не удалось подтвердить права администратора ZENTRIX в этой беседе.", None)
            self.service_chats.register(peer_id, title, level, sender_id)
            self.service_chats.admin_log(sender_id, "service_chat_added", peer_id, f"title={title};min_role_level={level}")
            return (f"✅ Служебная конференция зарегистрирована.\nНазвание: {title}\nPeer ID: {peer_id}\nМинимальный уровень: {level}", None)

        if command == "setservicelevel":
            if peer_id < 2_000_000_000:
                return ("Команду /setservicelevel нужно вызвать внутри нужной служебной беседы.", None)
            if len(args) != 1 or not args[0].isdigit():
                return ("Использование: /setservicelevel уровень (от 1 до 4)", None)
            level = int(args[0])
            if not 1 <= level <= 4:
                return ("Уровень должен быть от 1 до 4.", None)
            current = self.service_chats.get(peer_id)
            if current is None:
                return ("Эта беседа ещё не зарегистрирована. Сначала используйте /addservicechat уровень название.", None)
            changed = self.service_chats.set_min_role_level(peer_id, level, sender_id)
            if not changed:
                return ("Не удалось изменить уровень доступа. Повторите попытку.", None)
            self.service_chats.admin_log(
                sender_id, "service_chat_access_updated", peer_id,
                f"old_level={current['min_role_level']};new_level={level}",
            )
            return (f"🔐 Уровень доступа обновлён.\nБеседа: {current['title']}\nСтарый уровень: {current['min_role_level']}\nНовый уровень: {level}", None)

        if command == "delservicechat":
            if peer_id < 2_000_000_000:
                return ("Команду /delservicechat нужно вызвать внутри зарегистрированной беседы.", None)
            removed = self.service_chats.remove(peer_id)
            if removed:
                self.service_chats.admin_log(sender_id, "service_chat_removed", peer_id, "removed_from_registry")
                return ("✅ Эта беседа удалена из реестра служебных конференций. Автопроверка входа больше не применяется.", None)
            return ("Эта беседа не найдена в реестре.", None)

        if command == "servicechats":
            rows = self.service_chats.list_all()
            if not rows:
                return ("Реестр служебных конференций пуст. Добавьте чат командой /addservicechat уровень название.", None)
            lines = [
                f"• {row['title']}\n  peer_id: {row['peer_id']} · уровень: {row['min_role_level']}"
                for row in rows
            ]
            return ("🔐 РЕЕСТР СЛУЖЕБНЫХ КОНФЕРЕНЦИЙ\n\n" + "\n\n".join(lines), None)

        if command == "demoteall":
            if peer_id != sender_id:
                return ("Команду /demoteall разрешено запускать только в личных сообщениях с ботом.", None)
            if len(args) < 2 or not args[0].isdigit():
                return ("Использование: /demoteall ID причина", None)
            target_id = int(args[0])
            reason = " ".join(args[1:]).strip()
            if target_id <= 0 or target_id in owner_ids():
                return ("⛔ Цель некорректна или входит в OWNER_IDS. Владельцев проекта нельзя снять с должностей.", None)
            if len(reason) < 3 or len(reason) > 500:
                return ("Причина должна содержать от 3 до 500 символов.", None)
            keyboard = {
                "one_time": True,
                "inline": False,
                "buttons": [
                    [{"action": {"type": "text", "label": "Подтвердить увольнение"}, "color": "negative"}],
                    [{"action": {"type": "text", "label": "Отменить увольнение"}, "color": "secondary"}],
                ],
            }
            self._pending_demotions[sender_id] = (
                target_id, reason, asyncio.get_running_loop().time() + 120
            )
            return (
                f"⚠️ ПОДТВЕРЖДЕНИЕ ЭКСТРЕННОГО СНЯТИЯ\nID сотрудника: {target_id}\n"
                f"Причина: {reason}\nБудут сняты все системные роли, закрыта активная карточка "
                f"сотрудника и выполнена проверка всех конференций из реестра.\n"
                "Подтверждение действует 2 минуты.",
                keyboard,
            )
        if command == "givevip":
            if len(args) != 3 or not all(value.isdigit() for value in args):
                return ("Использование: /givevip ID уровень(1–3) дни", None)
            target_id, tier, days = map(int, args)
            if target_id in owner_ids():
                return ("CEO не нуждается в ручной VIP-выдаче.", None)
            try:
                grant = self.promos.grant(target_id, tier, days, sender_id)
            except ValueError as exc:
                return (str(exc), None)
            expires = datetime.fromtimestamp(float(grant["expires_at"]), timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
            self.service_chats.admin_log(sender_id, "manual_vip_granted", target_id,
                f"tier={grant['tier']};days={days};expires_at={grant['expires_at']}")
            return (f"✅ Подписка выдана пользователю ID {target_id}.\nУровень: {grant['tier_name']}\nСрок: {days} дней\nДо: {expires}", None)

        if command in {"givemoney", "giverubles"}:
            if len(args) != 2 or not args[0].isdigit():
                return ("Использование: /givemoney VK_ID сумма", None)
            target_id = int(args[0])
            try:
                amount = int(args[1])
            except ValueError:
                return ("Сумма должна быть целым числом.", None)
            try:
                result = self.features.economy.adjust(
                    sender_id,
                    target_id,
                    amount,
                    "give_money" if command == "givemoney" else "give_rubles",
                    reference_id=reference_id,
                )
            except ValueError as exc:
                return (str(exc), None)
            self.service_chats.admin_log(
                sender_id,
                "economy_adjusted",
                target_id,
                f"amount={amount};balance={result['balance']};command={command}",
            )
            return (
                f"✅ Игровой баланс изменён.\nVK ID: {target_id}\n"
                f"Изменение: {amount:+d}\nТекущий баланс: {int(result['balance']):,}".replace(",", " "),
                None,
            )

        if command == "genpromo":
            if len(args) != 4 or not args[1].isdigit() or not args[2].isdigit() or not args[3].isdigit():
                return ("Использование: /genpromo КОД уровень(1–3) дни лимит_активаций", None)
            try:
                promo = self.promos.create(args[0], int(args[1]), int(args[2]), int(args[3]), sender_id)
            except ValueError as exc:
                return (str(exc), None)
            self.service_chats.admin_log(sender_id, "promo_created", None,
                f"code={promo['code']};tier={promo['tier']};days={promo['days']};limit={promo['limit']}")
            return (f"✅ Промокод создан: {promo['code']}\nУровень: {promo['tier_name']}\nСрок: {promo['days']} дней\nЛимит: {promo['limit']} активаций", None)

        if command == "globalstats":
            if args:
                return ("Использование: /globalstats", None)
            stats = self.ceo_admin.global_stats()
            return (
                "🌐 GLOBAL STATS · ZENTRIX\n\n"
                f"Активные беседы: {stats['active_chats']}\n"
                f"Пользователи в базе: {stats['users']}\n"
                f"Подписки VIP: {stats['vip']}\n"
                f"Подписки PRIME: {stats['prime']}\n"
                f"Подписки ULTIMATE: {stats['ultimate']}\n"
                f"Тикеты за 24 часа: {stats['tickets_24h']}\n"
                f"Открытые тикеты: {stats['open_tickets']}",
                None,
            )

        if command == "sysinfo":
            if args:
                return ("Использование: /sysinfo", None)
            uptime = max(0, int(time.monotonic() - self._started_at))
            uptime_text = f"{uptime // 86400}д {(uptime % 86400) // 3600}ч {(uptime % 3600) // 60}м"
            vk_latency = None
            try:
                started = time.perf_counter()
                await self._api("utils.getServerTime")
                vk_latency = (time.perf_counter() - started) * 1000
            except Exception:
                logger.info("VK API health probe failed during /sysinfo.")
            cpu_percent = None
            memory_percent = None
            memory_used_mb = None
            try:
                def read_cpu():
                    with open("/proc/stat", "r", encoding="ascii") as handle:
                        values = [int(value) for value in handle.readline().split()[1:]]
                    return sum(values), values[3] + (values[4] if len(values) > 4 else 0)
                cpu_before = read_cpu()
                await asyncio.sleep(0.15)
                cpu_after = read_cpu()
                total_delta = cpu_after[0] - cpu_before[0]
                idle_delta = cpu_after[1] - cpu_before[1]
                if total_delta > 0:
                    cpu_percent = max(0.0, min(100.0, (total_delta - idle_delta) / total_delta * 100))
                memory = {}
                with open("/proc/meminfo", "r", encoding="ascii") as handle:
                    for line in handle:
                        key, value = line.split(":", 1)
                        if key in {"MemTotal", "MemAvailable"}:
                            memory[key] = int(value.strip().split()[0])
                if memory.get("MemTotal"):
                    memory_used_mb = (memory["MemTotal"] - memory.get("MemAvailable", memory["MemTotal"])) / 1024
                    memory_percent = (memory["MemTotal"] - memory.get("MemAvailable", memory["MemTotal"])) / memory["MemTotal"] * 100
            except (OSError, ValueError, IndexError):
                logger.info("Host resource metrics are unavailable for /sysinfo.")
            if self.features.store.database_settings.backend == "sqlite":
                try:
                    database_mb = self.features.store.path.stat().st_size / (1024 * 1024)
                    database_text = f"Размер SQLite: {database_mb:.2f} МБ"
                except OSError:
                    database_text = "SQLite: файл базы недоступен"
            else:
                database_text = "Хранилище: PostgreSQL"
            vk_text = f"{vk_latency:.0f} мс" if vk_latency is not None else "недоступен"
            cpu_text = f"{cpu_percent:.1f}%" if cpu_percent is not None else "н/д"
            memory_text = f"{memory_used_mb:.0f} МБ ({memory_percent:.1f}%)" if memory_percent is not None else "н/д"
            return (
                "🖥 SYSINFO · ZENTRIX\n\n"
                f"Аптайм процесса: {uptime_text}\n"
                f"VK API: {vk_text}\n"
                f"CPU: {cpu_text}\n"
                f"ОЗУ: {memory_text}\n"
                f"{database_text}",
                None,
            )

        if command == "staffreport":
            if args:
                return ("Использование: /staffreport", None)
            rows = self.ceo_admin.staff_report(7)
            if not rows:
                return ("За проектом пока не числится сотрудников с системными ролями.", None)
            lines = ["📊 STAFF REPORT · 7 ДНЕЙ"]
            for row in rows[:40]:
                roles = ", ".join(row["roles"])[:100]
                rating = str(row["rating"]) if row["rating"] is not None else "нет оценок"
                lines.append(
                    f"\nID {row['user_id']} · {roles}\n"
                    f"Действия: {row['actions_7d']} · Закрыто тикетов: {row['tickets_closed']} · "
                    f"Бесед с действиями: {row['chats_checked']} · Предупреждения: {row['warns']} · Рейтинг: {rating}"
                )
            return ("\n".join(lines), None)

        if command == "setcurator":
            if len(args) < 2 or not args[0].isdigit():
                return ("Использование: /setcurator ID отдел (можно ответом на сообщение или @упоминанием)", None)
            target_id = int(args[0])
            if target_id <= 0 or target_id in owner_ids():
                return ("⛔ Нельзя назначить владельца проекта куратором через эту команду.", None)
            department_raw = " ".join(args[1:]).strip().casefold()
            department_aliases = {
                "support": "support", "поддержка": "support", "техподдержка": "support",
                "chats": "chats", "чат": "chats", "чаты": "chats", "контроль бесед": "chats",
            }
            department = department_aliases.get(department_raw)
            if department is None:
                return ("Отдел должен быть support (поддержка) или chats (контроль бесед).", None)
            try:
                self.ceo_admin.set_curator(target_id, department, sender_id)
            except ValueError as exc:
                return (str(exc), None)
            self.service_chats.admin_log(sender_id, "curator_assigned", target_id, f"department={department}")
            return (f"✅ Куратор назначен.\nПользователь: ID {target_id}\nОтдел: {department}", None)

        if command == "delcurator":
            if not args or not args[0].isdigit():
                return ("Использование: /delcurator ID [отдел]", None)
            target_id = int(args[0])
            department = " ".join(args[1:]).strip() if len(args) > 1 else None
            removed = self.ceo_admin.remove_curator(target_id, department)
            if removed:
                self.service_chats.admin_log(sender_id, "curator_removed", target_id, f"department={department or '*'}")
            return (f"✅ Снято назначений куратора: {removed}." if removed else "У пользователя нет такого назначения куратора.", None)

        if command == "gblacklist":
            if len(args) < 2 or args[0].casefold() not in {"add", "remove", "добавить", "снять"}:
                return ("Использование: /gblacklist add|remove ID|peer_id [причина]", None)
            action = args[0].casefold()
            try:
                target_id = int(args[1])
            except ValueError:
                return ("Цель должна быть числовым VK ID пользователя или peer_id беседы.", None)
            if target_id <= 0:
                return ("ID должен быть положительным числом.", None)
            target_type = "chat" if target_id >= 2_000_000_000 else "user"
            reason = " ".join(args[2:]).strip()
            if action in {"add", "добавить"}:
                if target_type == "user" and target_id in owner_ids():
                    return ("⛔ Нельзя добавить CEO в глобальный чёрный список.", None)
                try:
                    self.ceo_admin.set_blacklist(target_type, target_id, sender_id, reason)
                except ValueError as exc:
                    return (str(exc), None)
                self.service_chats.admin_log(sender_id, "global_blacklist_added", target_id,
                    f"type={target_type};reason={reason}")
                return (f"⛔ Добавлено в глобальный ЧС: {'беседа' if target_type == 'chat' else 'пользователь'} {target_id}. Новые входы пользователя будут блокироваться; участники существующих бесед автоматически не удаляются.", None)
            removed = self.ceo_admin.remove_blacklist(target_type, target_id)
            if removed:
                self.service_chats.admin_log(sender_id, "global_blacklist_removed", target_id, f"type={target_type}")
            return ("✅ Запись удалена из глобального ЧС." if removed else "Активная запись не найдена.", None)

        if command == "ceoaudit":
            if len(args) > 1 or (args and not args[0].isdigit()):
                return ("Использование: /ceoaudit [количество 1–100]", None)
            limit = max(1, min(int(args[0]), 100)) if args else 20
            rows = self.ceo_admin.recent_admin_logs(limit)
            if not rows:
                return ("Журнал действий пока пуст.", None)
            lines = []
            for row in rows:
                stamp = datetime.fromtimestamp(float(row["created_at"]), timezone.utc).strftime("%d.%m %H:%M UTC")
                lines.append(f"• {stamp} · {row['action']} · actor {row['actor_id']} · target {row['target_id'] or '—'}\n  {row['details'][:180]}")
            return ("📋 CEO AUDIT\n\n" + "\n".join(lines), None)

        if command == "maintenance":
            if len(args) != 1 or args[0].casefold() not in {"on", "off"}:
                return ("Использование: /maintenance on|off", None)
            enabled = args[0].casefold() == "on"
            self.ceo_admin.set_maintenance(enabled, sender_id)
            self.service_chats.admin_log(sender_id, "maintenance_enabled" if enabled else "maintenance_disabled", None, "")
            return ("🛠 Режим техработ включён. Доступны только CEO." if enabled else "✅ Режим техработ выключен.", None)

        if command == "notify":
            if peer_id != sender_id:
                return ("Использование: /notify VK_ID заголовок | текст (только в личных сообщениях)", None)
            if len(args) < 3:
                return ("Использование: /notify VK_ID заголовок | текст", None)
            target_id = int(args[0]) if args[0].isdigit() else 0
            if target_id <= 0:
                return ("VK ID получателя должен быть положительным числом.", None)
            title = args[1].strip()
            body = " ".join(args[2:]).strip()
            if body.startswith("|"):
                body = body[1:].strip()
            try:
                notification_id = self.features.notifications.add(
                    title=title,
                    body=body,
                    kind="admin",
                    user_id=target_id,
                )
            except ValueError as exc:
                return (str(exc), None)
            self.service_chats.admin_log(
                sender_id,
                "notification_created",
                target_id,
                f"notification_id={notification_id};title={title[:120]}",
            )
            return (f"✅ Персональное уведомление #{notification_id} сохранено для VK ID {target_id}.", None)

        if command in {"backup", "backups"}:
            if args:
                return ("Использование: /backup или /backups", None)
            if command == "backups":
                snapshots = self.features.backups.list_snapshots()
                if not snapshots:
                    return ("Резервных копий ZENTRIX пока нет.", None)
                lines = []
                for row in snapshots:
                    try:
                        verification = self.features.backups.verify_snapshot(row["path"])
                        status = f"целостность: {verification['integrity']}"
                    except (RuntimeError, ValueError):
                        status = "целостность: ошибка"
                    lines.append(
                        f"• {row['path']} · {int(row['size_bytes']) // 1024} КБ · {status}"
                    )
                return ("◈ РЕЗЕРВНЫЕ КОПИИ ZENTRIX\n\n" + "\n".join(lines), None)
            try:
                snapshot = self.features.backups.create_snapshot()
                verification = self.features.backups.verify_snapshot(snapshot["path"])
            except (RuntimeError, ValueError) as exc:
                return (str(exc), None)
            self.service_chats.admin_log(
                sender_id, "backup_created", None,
                f"path={snapshot['path']};size={snapshot['size_bytes']};integrity={verification['integrity']}",
            )
            return (
                "✅ Резервная копия создана и проверена.\n"
                f"Файл: {snapshot['path']}\n"
                f"Размер: {int(snapshot['size_bytes']) // 1024} КБ\n"
                "Восстановление выполняется вручную отдельно от рабочего запуска.",
                None,
            )

        if command == "botleave":
            if peer_id != sender_id:
                return ("Команду /botleave разрешено запускать только в личных сообщениях с ботом.", None)
            if len(args) != 1 or not args[0].isdigit() or int(args[0]) < 2_000_000_001:
                return ("Использование: /botleave peer_id (например, 2000000001)", None)
            target_peer = int(args[0])
            keyboard = {
                "one_time": True, "inline": False,
                "buttons": [
                    [{"action": {"type": "text", "label": "Подтвердить выход бота"}, "color": "negative"}],
                    [{"action": {"type": "text", "label": "Отменить выход"}, "color": "secondary"}],
                ],
            }
            self._pending_bot_leaves[sender_id] = (target_peer, peer_id, asyncio.get_running_loop().time() + 120)
            return (f"⚠️ Подтвердите выход ZENTRIX из беседы peer_id={target_peer}. Бот потеряет доступ к её функциям. Подтверждение действует 2 минуты.", keyboard)

        return None

    async def _execute_demoteall(self, actor_id: int, target_id: int, reason: str) -> str:
        if target_id in owner_ids():
            return "⛔ Операция запрещена: ID цели входит в OWNER_IDS."
        service_chats = self.service_chats.list_all()
        removed_roles = self.service_chats.demote_staff(target_id, actor_id, reason)
        checked = 0
        removed = 0
        ignored = 0
        failed = 0
        for chat in service_chats:
            checked += 1
            peer_id = int(chat["peer_id"])
            try:
                await self._api(
                    "messages.removeChatUser",
                    chat_id=peer_id - 2_000_000_000,
                    member_id=target_id,
                )
                removed += 1
            except VKAPIError as exc:
                message = str(exc)
                if "error 15:" in message or "error 935:" in message:
                    ignored += 1
                    continue
                failed += 1
                logger.warning("demoteall removal failed for user=%s peer_id=%s: %s", target_id, peer_id, exc)
            except Exception:
                failed += 1
                logger.exception("Unexpected demoteall removal failure for user=%s peer_id=%s", target_id, peer_id)
        try:
            await self._send_message(
                target_id,
                response(
                    "Уведомление ZENTRIX: ваши системные должности и роли сняты.\n"
                    f"Причина: {reason}\nЕсли считаете решение ошибочным, обратитесь к руководству проекта."
                )
            )
        except Exception as exc:
            logger.info("Could not DM dismissed staff member ID %s: %s", target_id, exc)
        self.service_chats.admin_log(
            actor_id, "staff_demoteall", target_id,
            f"reason={reason};roles_removed={removed_roles};chats_checked={checked};removed={removed};ignored={ignored};failed={failed}"
        )
        report = (
            "🚨 ЭКСТРЕННОЕ СНЯТИЕ СО ВСЕХ ДОЛЖНОСТЕЙ\n"
            f"Сотрудник: ID {target_id}\nПричина: {reason}\n"
            f"Системных ролей снято: {removed_roles}\n"
            f"Конференций проверено: {checked}\n"
            f"Исключён из: {removed}\n"
            f"Не состоял / VK запретил: {ignored}\nОшибок: {failed}"
        )
        await self._notify_service_security(report)
        return "✅ Операция завершена.\n" + report

    async def bot_is_chat_admin(self, peer_id: int) -> bool:
        try:
            data = await self.get_conversation_members(peer_id)
        except Exception as exc:
            logger.warning("Could not verify bot admin access in peer_id=%s: %s", peer_id, exc)
            return False
        for member in data.get("items", []) if isinstance(data, dict) else []:
            try:
                member_id = int(member.get("member_id", 0))
            except (TypeError, ValueError):
                continue
            if member_id in {-self.group_id, self.group_id}:
                return bool(member.get("is_admin") or member.get("is_owner"))
        return False

    async def remove_service_chat_member(self, peer_id: int, user_id: int) -> tuple[bool, str]:
        if peer_id < 2_000_000_000 or user_id in owner_ids():
            return False, "Некорректная цель."
        try:
            await self._api(
                "messages.removeChatUser",
                chat_id=peer_id - 2_000_000_000,
                member_id=user_id,
            )
            return True, "removed"
        except VKAPIError as exc:
            return False, str(exc)

    async def _notify_service_security(self, message: str) -> None:
        leadership_peer = os.getenv("CEO_LEADERSHIP_PEER_ID", "").strip()
        if not leadership_peer.isdigit() or int(leadership_peer) < 2_000_000_000:
            logger.warning("CEO_LEADERSHIP_PEER_ID is not configured; security notice was not sent.")
            return
        try:
            await self._send_message(int(leadership_peer), response(message))
        except Exception as exc:
            logger.warning("Could not send service security notice: %s", exc)

    async def remove_chat_member(
        self,
        peer_id: int,
        user_id: int,
    ) -> tuple[bool, str]:
        """Remove a member from a VK chat; never target the chat owner or an admin."""
        if peer_id < 2_000_000_000:
            return False, "Команда доступна только внутри беседы."
        try:
            members = await self.get_conversation_members(peer_id)
            target = next(
                (item for item in members.get("items", [])
                 if int(item.get("member_id", 0)) == user_id),
                None,
            )
            if target is None:
                return False, "Участник не найден в этой беседе."
            if target.get("is_owner") or target.get("is_admin"):
                return False, "Нельзя исключить владельца или администратора беседы."
            await self._api(
                "messages.removeChatUser",
                chat_id=peer_id - 2_000_000_000,
                member_id=user_id,
            )
            return True, "Участник исключён из беседы."
        except VKAPIError as exc:
            logger.warning("VK rejected member removal for peer_id=%s: %s", peer_id, exc)
            return False, "VK не разрешил исключение. Проверьте права ZENTRIX в беседе."

    async def get_conversation_members(self, peer_id: int) -> dict[str, Any]:
        """Return VK conversation members and profile data for read-only commands."""
        data = await self._api(
            "messages.getConversationMembers",
            peer_id=peer_id,
            group_id=self.group_id,
            extended=1,
        )
        return data if isinstance(data, dict) else {"items": []}

    async def is_chat_admin(self, peer_id: int, user_id: int) -> bool:
        """Check configured trusted IDs first, then current conversation admin roles."""
        configured_ids = {
            int(value.strip())
            for value in os.getenv("VK_ADMIN_IDS", "").split(",")
            if value.strip().isdigit()
        }
        if user_id in configured_ids:
            return True

        now = asyncio.get_running_loop().time()
        cached = self._admin_cache.get(peer_id)
        if cached and now - cached[0] < 30:
            return user_id in cached[1]

        try:
            data = await self._api(
                "messages.getConversationMembers",
                peer_id=peer_id,
                group_id=self.group_id,
                extended=1,
            )
        except VKAPIError:
            logger.warning("Cannot verify conversation administrators for peer_id=%s.", peer_id)
            return False

        admins: set[int] = set()
        for member in data.get("items", []) if isinstance(data, dict) else []:
            try:
                member_id = int(member.get("member_id", 0))
            except (TypeError, ValueError):
                continue
            if member.get("is_admin") or member.get("is_owner"):
                admins.add(member_id)
        self._admin_cache[peer_id] = (now, admins)
        return user_id in admins

    async def _send_message(self, peer_id: int, text: str, keyboard: dict[str, Any] | None = None) -> None:
        random_id = secrets.randbelow(2_147_483_647) + 1
        caller = __import__("sys")._getframe(1).f_code.co_name
        params: dict[str, Any] = {
            "peer_id": peer_id,
            "random_id": random_id,
            "message": text[:3500],
        }
        # Persistent navigation is private-message only. Group conversations use
        # commands and replies; one-time confirmation/registration keyboards remain
        # available where their workflow explicitly needs them.
        if keyboard and peer_id >= 2_000_000_000 and not keyboard.get("one_time", True):
            keyboard = None
        if keyboard:
            import json
            params["keyboard"] = json.dumps(keyboard, ensure_ascii=False)
        logger.info(
            "VK outgoing message attempt pid=%s instance_id=%s peer_id=%s random_id=%s caller=%s",
            os.getpid(), getattr(self, "instance_id", "unknown"), peer_id, random_id, caller,
        )
        result = None
        for attempt in range(3):
            try:
                # Keep the same VK random_id across retries so VK can deduplicate
                # a request that was accepted while its response timed out.
                result = await self._api("messages.send", **params)
                break
            except (aiohttp.ClientError, asyncio.TimeoutError):
                if attempt == 2:
                    logger.exception(
                        "VK outgoing message failed after retries pid=%s instance_id=%s peer_id=%s random_id=%s caller=%s",
                        os.getpid(), getattr(self, "instance_id", "unknown"), peer_id, random_id, caller,
                    )
                    raise
                delay = 0.5 * (2 ** attempt)
                logger.warning(
                    "VK outgoing message timed out; retrying attempt=%s/3 in %.1fs peer_id=%s random_id=%s caller=%s",
                    attempt + 2, delay, peer_id, random_id, caller,
                )
                await asyncio.sleep(delay)
            except Exception:
                logger.exception(
                    "VK outgoing message failed pid=%s instance_id=%s peer_id=%s random_id=%s caller=%s",
                    os.getpid(), getattr(self, "instance_id", "unknown"), peer_id, random_id, caller,
                )
                raise
        logger.info(
            "VK outgoing message accepted pid=%s instance_id=%s peer_id=%s random_id=%s vk_message_id=%s caller=%s",
            os.getpid(), getattr(self, "instance_id", "unknown"), peer_id, random_id, result, caller,
        )

    async def create_recruitment_invitation(self, user_id: int, topic_id: int, post_id: int, department: str) -> tuple[int, bool]:
        return self.recruitment.create_invitation(user_id, topic_id, post_id, department)

    async def reply_to_discussion(self, topic_id: int, text: str) -> None:
        await self._api(
            "board.createComment",
            group_id=self.group_id,
            topic_id=topic_id,
            message=text[:3500],
            from_group=1,
        )

    @staticmethod
    def _audit_marker(entry: dict[str, Any]) -> tuple[Any, ...]:
        return (
            entry.get("actor_id"), entry.get("action"), entry.get("target_id"),
            entry.get("details"), entry.get("created_at"),
        )

    async def _notify_owner_audit(self, peer_id: int, entry: dict[str, Any]) -> None:
        """Send selected moderation/configuration audit events to configured owners."""
        labels = {
            "member_banned": "Участник заблокирован",
            "member_removed": "Участник исключён",
            "chat_role_assigned": "Назначена роль беседы",
            "chat_role_removed": "Роль беседы снята",
            "system_role_granted": "Назначена системная роль",
            "system_role_revoked": "Системная роль снята",
            "chat_rules_updated": "Правила беседы изменены",
            "chat_rules_deleted": "Правила беседы очищены",
        }
        action = str(entry.get("action", ""))
        if action not in labels:
            return
        configured_owners = owner_ids()
        if not configured_owners:
            return
        target = entry.get("target_id")
        details = str(entry.get("details") or "").strip()
        notice = card(
            "Системное уведомление · Аудит",
            f"▸ Событие: {labels[action]}\n"
            f"▸ Беседа: {peer_id}\n"
            f"▸ Исполнитель: ID {entry.get('actor_id', 0)}\n"
            f"▸ Цель: {('ID ' + str(target)) if target else '—'}"
            + (f"\n▸ Детали: {details[:500]}" if details else ""),
            "ZENTRIX · журнал безопасности",
            "◈",
        )
        for owner_id in sorted(configured_owners):
            try:
                await self._send_message(owner_id, notice)
            except Exception as exc:
                # Owner DM failures must never interrupt the moderation command.
                logger.warning("Could not send owner audit DM to ID %s: %s", owner_id, exc)


    @staticmethod
    def _build_reply(text: str) -> str | None:
        """Compatibility helper retained for simple health-command tests."""
        command = text.strip().casefold()
        command = command.split(maxsplit=1)[0] if command else ""
        if command in {"/start", "start", "!start", "начать"}:
            return card(
                "ZENTRIX",
                "Технологичная система управления сообществами и модерации.\n\n"
                "▸ Справка и навигация: /help\n"
                "▸ Проверка доступности: /ping",
                "ZENTRIX · VK Community Manager",
                "✦",
            )
        if command in {"/help", "help", "!help", "помощь", "команды"}:
            return card(
                "Справка · Основные команды",
                "Быстрый доступ к функциям ZENTRIX.\n\n"
                "▸ /me или /stats — профиль и активность\n"
                "▸ /top — рейтинг активности\n"
                "▸ /active — активные участники\n"
                "▸ /chatstats — статистика беседы\n"
                "▸ /rules — правила беседы\n"
                "▸ /settings — настройки защиты\n"
                "▸ /antiraid status — состояние AntiRaid\n"
                "▸ /report текст — обращение в поддержку\n"
                "▸ /ping — проверка доступности ZENTRIX",
                "Для команд управления требуются соответствующие права.",
                "◈",
            )
        if command in {"/ping", "ping", "!ping", "пинг"}:
            return success(
                "Ping",
                "Сервис доступен.",
                "ZENTRIX · VK Community Manager",
            )
        return None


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
