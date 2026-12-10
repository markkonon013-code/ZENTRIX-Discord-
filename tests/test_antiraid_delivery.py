import asyncio
import unittest
from types import SimpleNamespace

from vk_bot.longpoll import VKLongPollBot


class _AuditStore:
    def __init__(self, fail=False):
        self.fail = fail
        self.entries = []

    def audit(self, *args):
        if self.fail:
            raise RuntimeError("audit unavailable")
        self.entries.append(args)


class AntiRaidDeliveryTests(unittest.TestCase):
    def _bot(self, store):
        bot = VKLongPollBot.__new__(VKLongPollBot)
        bot.features = SimpleNamespace(store=store)
        return bot

    def test_audit_is_persisted_even_if_vk_notification_fails(self):
        store = _AuditStore()
        bot = self._bot(store)

        async def fail_send(peer_id, message):
            raise RuntimeError("VK send failed")

        bot._send_message = fail_send
        asyncio.run(
            bot._notify_antiraid_spike(
                2000000001, {"count": 6, "window_seconds": 30}
            )
        )

        self.assertEqual(len(store.entries), 1)
        self.assertEqual(store.entries[0][2], "antiraid_spike_detected")

    def test_notification_is_attempted_even_if_audit_storage_fails(self):
        store = _AuditStore(fail=True)
        bot = self._bot(store)
        sent = []

        async def send(peer_id, message):
            sent.append((peer_id, message))

        bot._send_message = send
        asyncio.run(
            bot._notify_antiraid_spike(
                2000000001, {"count": 6, "window_seconds": 30}
            )
        )

        self.assertEqual(len(sent), 1)
        self.assertIn("всплеск вступлений", sent[0][1].casefold())


if __name__ == "__main__":
    unittest.main()
