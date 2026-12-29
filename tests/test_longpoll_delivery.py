import unittest
from collections import deque

from vk_bot.longpoll import LongPollConnection, VKLongPollBot


class LongPollDeliveryTests(unittest.IsolatedAsyncioTestCase):
    def make_bot(self):
        bot = VKLongPollBot.__new__(VKLongPollBot)
        bot._seen = set()
        bot._seen_order = deque(maxlen=1000)
        return bot

    async def test_failed_handler_does_not_mark_event_as_seen(self):
        bot = self.make_bot()
        calls = 0

        async def process(update):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("temporary handler failure")

        bot._process_update = process
        update = {
            "type": "message_new",
            "object": {"message": {"peer_id": 2000000001, "id": 77}},
        }

        with self.assertRaises(RuntimeError):
            await bot._handle_update(update)

        self.assertNotIn((2000000001, 77), bot._seen)
        await bot._handle_update(update)
        await bot._handle_update(update)

        self.assertEqual(calls, 2)
        self.assertIn((2000000001, 77), bot._seen)

    async def test_conversation_message_id_is_used_when_message_id_is_zero(self):
        bot = self.make_bot()
        calls = 0

        async def process(update):
            nonlocal calls
            calls += 1

        bot._process_update = process
        update = {
            "type": "message_new",
            "object": {"message": {
                "peer_id": 2000000001,
                "id": 0,
                "conversation_message_id": 913,
                "text": "/ban",
            }},
        }

        await bot._handle_update(update)
        await bot._handle_update(update)

        self.assertEqual(calls, 1)
        self.assertIn((2000000001, 913), bot._seen)

    async def test_message_id_takes_precedence_over_conversation_message_id(self):
        bot = self.make_bot()
        calls = 0

        async def process(update):
            nonlocal calls
            calls += 1

        bot._process_update = process
        update = {
            "type": "message_new",
            "object": {"message": {
                "peer_id": 2000000001,
                "id": 77,
                "conversation_message_id": 913,
            }},
        }

        await bot._handle_update(update)

        self.assertIn((2000000001, 77), bot._seen)
        self.assertNotIn((2000000001, 913), bot._seen)
        self.assertEqual(calls, 1)

    async def test_event_without_any_message_identifier_is_processed_each_time(self):
        bot = self.make_bot()
        calls = 0

        async def process(update):
            nonlocal calls
            calls += 1

        bot._process_update = process
        update = {
            "type": "message_new",
            "object": {"message": {"peer_id": 2000000001, "id": 0}},
        }

        await bot._handle_update(update)
        await bot._handle_update(update)

        self.assertEqual(calls, 2)

    async def test_repeated_batch_failures_use_capped_exponential_backoff(self):
        from unittest.mock import AsyncMock, patch

        bot = self.make_bot()
        connection = LongPollConnection(server="https://lp.example", key="key", ts="old")

        class Response:
            status = 200

            def __init__(self, payload):
                self.payload = payload

            async def json(self, content_type=None):
                return self.payload

        class RequestContext:
            def __init__(self, payload):
                self.payload = payload

            async def __aenter__(self):
                return Response(self.payload)

            async def __aexit__(self, *args):
                return False

        class Session:
            def __init__(self):
                self.calls = 0

            def get(self, *args, **kwargs):
                self.calls += 1
                if self.calls <= 7:
                    payload = {
                        "ts": "new",
                        "updates": [{"type": "message_new", "object": {"message": {}}}],
                    }
                elif self.calls == 8:
                    payload = {"ts": "new", "updates": []}
                else:
                    payload = {"failed": 2}
                return RequestContext(payload)

        async def fail(update):
            raise RuntimeError("temporary failure")

        bot._session = Session()
        bot._handle_update = fail
        sleep = AsyncMock()

        with patch("vk_bot.longpoll.asyncio.sleep", sleep):
            await bot._poll(connection)

        self.assertEqual(
            [call.args[0] for call in sleep.await_args_list],
            [1, 2, 4, 8, 16, 30, 30],
        )
        self.assertEqual(connection.ts, "new")

    async def test_batch_cursor_is_not_advanced_when_handler_fails(self):
        from unittest.mock import patch

        bot = self.make_bot()
        connection = LongPollConnection(server="https://lp.example", key="key", ts="old")

        class Response:
            status = 200

            def __init__(self, payload):
                self.payload = payload

            async def json(self, content_type=None):
                return self.payload

        class RequestContext:
            def __init__(self, payload):
                self.payload = payload

            async def __aenter__(self):
                return Response(self.payload)

            async def __aexit__(self, *args):
                return False

        class Session:
            def __init__(self):
                self.calls = 0

            def get(self, *args, **kwargs):
                self.calls += 1
                payload = (
                    {"ts": "new", "updates": [{"type": "message_new", "object": {"message": {}}}]}
                    if self.calls == 1
                    else {"failed": 2}
                )
                return RequestContext(payload)

        async def fail(update):
            raise RuntimeError("handler failed")

        session = Session()
        bot._session = session
        bot._handle_update = fail

        with patch("vk_bot.longpoll.asyncio.sleep", return_value=None):
            await bot._poll(connection)

        self.assertEqual(connection.ts, "old")
        self.assertEqual(session.calls, 2)


    async def test_persistent_keyboard_is_sent_only_in_private_messages(self):
        from unittest.mock import AsyncMock
        from vk_bot.ui import main_keyboard

        bot = self.make_bot()
        bot._api = AsyncMock()

        await bot._send_message(2_000_000_001, "group reply", main_keyboard())
        await bot._send_message(123456, "private reply", main_keyboard())

        group_params = bot._api.await_args_list[0].kwargs
        private_params = bot._api.await_args_list[1].kwargs
        self.assertNotIn("keyboard", group_params)
        self.assertIn("keyboard", private_params)

    async def test_support_reply_is_delivered_to_author_once(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        bot = self.make_bot()
        bot.features = SimpleNamespace(store=SimpleNamespace(
            ticket_by_id=lambda ticket_id: {
                "user_id": 321,
                "messages": [{"is_staff": True, "message": "Ответ поддержки"}],
            }
        ))
        bot._send_message = AsyncMock()

        reply = await bot._deliver_ticket_update("ticketreply", 17)

        self.assertEqual(bot._send_message.await_count, 1)
        self.assertEqual(bot._send_message.await_args.args[0], 321)
        self.assertIn("тикету #17", reply)

    async def test_ticket_close_notice_is_delivered_once(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        bot = self.make_bot()
        bot.features = SimpleNamespace(store=SimpleNamespace(
            ticket_by_id=lambda ticket_id: {"user_id": 654, "messages": []}
        ))
        bot._send_message = AsyncMock()

        reply = await bot._deliver_ticket_update("ticketclose", 18)

        self.assertIsNone(reply)
        self.assertEqual(bot._send_message.await_count, 1)
        self.assertEqual(bot._send_message.await_args.args[0], 654)

    async def test_failed_ticket_reply_delivery_returns_clear_warning(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        bot = self.make_bot()
        bot.features = SimpleNamespace(store=SimpleNamespace(
            ticket_by_id=lambda ticket_id: {
                "user_id": 987,
                "messages": [{"is_staff": True, "message": "Ответ поддержки"}],
            }
        ))
        bot._send_message = AsyncMock(side_effect=RuntimeError("VK delivery failed"))

        reply = await bot._deliver_ticket_update("ticketreply", 19)

        self.assertEqual(bot._send_message.await_count, 1)
        self.assertIn("VK не доставил личное сообщение", reply)



    async def test_ticket_action_keyboard_contains_payload_commands(self):
        import json

        keyboard = VKLongPollBot._ticket_action_keyboard(42)
        self.assertTrue(keyboard["one_time"])
        buttons = [button for row in keyboard["buttons"] for button in row]
        self.assertEqual([button["action"]["label"] for button in buttons], [
            "Взять в работу", "Ответить", "Закрыть обращение"
        ])
        payloads = [json.loads(button["action"]["payload"]) for button in buttons]
        self.assertEqual([payload["zentrix_action"] for payload in payloads], [
            "ticket_take", "ticket_reply_hint", "ticket_close"
        ])
        self.assertTrue(all(payload["ticket_id"] == 42 for payload in payloads))

    async def test_support_destination_prefers_explicit_peer_id(self):
        from unittest.mock import patch
        from types import SimpleNamespace

        bot = self.make_bot()
        bot.service_chats = SimpleNamespace(list_all=lambda: [
            {"peer_id": 2_000_000_001, "title": "Техническая поддержка"}
        ])
        with patch.dict("os.environ", {"SUPPORT_PEER_ID": "2000000099"}):
            self.assertEqual(bot._support_destination_peer(), 2_000_000_099)

    async def test_support_destination_discovers_registered_technical_chat(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        bot = self.make_bot()
        bot.service_chats = SimpleNamespace(list_all=lambda: [
            {"peer_id": 2_000_000_002, "title": "Техническая поддержка"}
        ])
        with patch.dict("os.environ", {"SUPPORT_PEER_ID": ""}):
            self.assertEqual(bot._support_destination_peer(), 2_000_000_002)

    async def test_new_report_is_forwarded_with_action_keyboard(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        bot = self.make_bot()
        bot.service_chats = SimpleNamespace(list_all=lambda: [
            {"peer_id": 2_000_000_003, "title": "Техническая поддержка"}
        ])
        bot.features = SimpleNamespace(store=SimpleNamespace(ticket_by_id=lambda ticket_id: {
            "id": ticket_id, "user_id": 321, "message": "Не работает команда", "is_priority": 0
        }))
        bot._send_message = AsyncMock()

        delivered = await bot._forward_ticket_to_support(73)

        self.assertTrue(delivered)
        self.assertEqual(bot._send_message.await_args.args[0], 2_000_000_003)
        self.assertIn("ОБРАЩЕНИЕ #73", bot._send_message.await_args.args[1])
        self.assertEqual(bot._send_message.await_args.args[2], VKLongPollBot._ticket_action_keyboard(73))



    async def test_support_delivery_retries_without_keyboard_after_vk_917(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from vk_bot.longpoll import VKAPIError

        bot = self.make_bot()
        bot._support_destination_peer = lambda: 2_000_000_088
        bot.features = SimpleNamespace(store=SimpleNamespace(ticket_by_id=lambda ticket_id: {
            "id": ticket_id, "user_id": 321, "message": "Нужна помощь", "is_priority": 0
        }))
        bot._send_message = AsyncMock(side_effect=[
            VKAPIError("messages.send: error 917: keyboard rejected", code=917),
            None,
        ])

        result = await bot._forward_ticket_to_support(74)

        self.assertTrue(result.delivered)
        self.assertEqual(result.reason, "delivered_without_keyboard")
        self.assertEqual(bot._send_message.await_count, 2)
        self.assertEqual(bot._send_message.await_args_list[0].args[0], 2_000_000_088)
        self.assertEqual(len(bot._send_message.await_args_list[0].args), 3)
        self.assertEqual(bot._send_message.await_args_list[1].args[0], 2_000_000_088)
        self.assertEqual(len(bot._send_message.await_args_list[1].args), 2)

    async def test_support_delivery_reports_vk_917_when_plain_fallback_is_also_denied(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from vk_bot.longpoll import VKAPIError

        bot = self.make_bot()
        bot._support_destination_peer = lambda: 2_000_000_088
        bot.features = SimpleNamespace(store=SimpleNamespace(ticket_by_id=lambda ticket_id: {
            "id": ticket_id, "user_id": 321, "message": "Нужна помощь", "is_priority": 0
        }))
        denied = VKAPIError("messages.send: error 917: access denied", code=917)
        bot._send_message = AsyncMock(side_effect=[denied, denied])

        result = await bot._forward_ticket_to_support(74)

        self.assertFalse(result.delivered)
        self.assertEqual(result.reason, "access_denied")
        self.assertEqual(bot._send_message.await_count, 2)
        self.assertEqual(len(bot._send_message.await_args_list[1].args), 2)

    async def test_support_delivery_reports_unconfigured_destination(self):
        bot = self.make_bot()
        bot._support_destination_peer = lambda: None

        result = await bot._forward_ticket_to_support(75)

        self.assertFalse(result.delivered)
        self.assertEqual(result.reason, "not_configured")

    async def test_reply_button_turns_next_plain_text_into_ticket_reply(self):
        from unittest.mock import patch

        bot = self.make_bot()
        bot._pending_ticket_replies = {77: (42, 9999999999.0, 2_000_000_001)}
        with patch("vk_bot.longpoll.time.monotonic", return_value=100.0):
            command = bot._consume_ticket_reply_draft(
                77, 2_000_000_001, "Проверили проблему, исправление готово."
            )
        self.assertEqual(
            command,
            "/ticketreply 42 Проверили проблему, исправление готово."
        )
        self.assertNotIn(77, bot._pending_ticket_replies)

    async def test_reply_draft_does_not_consume_commands_or_other_chats(self):
        from unittest.mock import patch

        bot = self.make_bot()
        bot._pending_ticket_replies = {77: (42, 9999999999.0, 2_000_000_001)}
        with patch("vk_bot.longpoll.time.monotonic", return_value=100.0):
            self.assertIsNone(bot._consume_ticket_reply_draft(
                77, 2_000_000_002, "Это другая беседа"
            ))
            self.assertIsNone(bot._consume_ticket_reply_draft(
                77, 2_000_000_001, "/help"
            ))
        self.assertIn(77, bot._pending_ticket_replies)


    async def test_ticket_follow_up_is_forwarded_to_support_chat(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        bot = self.make_bot()
        bot._support_destination_peer = lambda: 2_000_000_088
        bot.features = SimpleNamespace(store=SimpleNamespace(ticket_by_id=lambda ticket_id: {
            "id": ticket_id,
            "user_id": 321,
            "status": "open",
            "messages": [
                {"is_staff": False, "message": "Добавляю скриншот и уточнение"}
            ],
        }))
        bot._send_message = AsyncMock()

        result = await bot._forward_ticket_message_to_support(81)

        self.assertTrue(result.delivered)
        self.assertEqual(bot._send_message.await_args.args[0], 2_000_000_088)
        self.assertIn("ДОПОЛНЕНИЕ К ОБРАЩЕНИЮ #81", bot._send_message.await_args.args[1])
        self.assertIn("Добавляю скриншот и уточнение", bot._send_message.await_args.args[1])

    async def test_ticket_follow_up_reports_access_denied(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from vk_bot.longpoll import VKAPIError

        bot = self.make_bot()
        bot._support_destination_peer = lambda: 2_000_000_088
        bot.features = SimpleNamespace(store=SimpleNamespace(ticket_by_id=lambda ticket_id: {
            "id": ticket_id,
            "user_id": 321,
            "status": "open",
            "messages": [{"is_staff": False, "message": "Дополнение"}],
        }))
        denied = VKAPIError("messages.send: error 917: access denied", code=917)
        bot._send_message = AsyncMock(side_effect=[denied, denied])

        result = await bot._forward_ticket_message_to_support(82)

        self.assertFalse(result.delivered)
        self.assertEqual(result.reason, "access_denied")
        self.assertEqual(bot._send_message.await_count, 2)


if __name__ == "__main__":
    unittest.main()
