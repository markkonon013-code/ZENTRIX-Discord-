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

    async def test_batch_cursor_is_not_advanced_when_handler_fails(self):
        bot = self.make_bot()
        connection = LongPollConnection(server="https://lp.example", key="key", ts="old")

        class Response:
            status = 200

            async def json(self, content_type=None):
                return {
                    "ts": "new",
                    "updates": [{"type": "message_new", "object": {"message": {}}}],
                }

        class RequestContext:
            async def __aenter__(self):
                return Response()

            async def __aexit__(self, *args):
                return False

        class Session:
            def get(self, *args, **kwargs):
                return RequestContext()

        async def fail(update):
            raise RuntimeError("handler failed")

        bot._session = Session()
        bot._handle_update = fail

        with self.assertRaises(RuntimeError):
            await bot._poll(connection)

        self.assertEqual(connection.ts, "old")


if __name__ == "__main__":
    unittest.main()
