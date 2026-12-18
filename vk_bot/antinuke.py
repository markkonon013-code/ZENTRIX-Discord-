from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Any


class AntiNukeGuard:
    """Detect rapid destructive moderation actions and block nuke bursts."""

    def __init__(self, store: Any) -> None:
        self.store = store
        self._actions: dict[tuple[int, int], deque[tuple[float, str]]] = defaultdict(deque)
        self._initialize()

    def _initialize(self) -> None:
        with self.store._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS antinuke_settings (
                    peer_id INTEGER PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
                    threshold INTEGER NOT NULL DEFAULT 5 CHECK(threshold BETWEEN 3 AND 30),
                    window_seconds INTEGER NOT NULL DEFAULT 60 CHECK(window_seconds BETWEEN 10 AND 600)
                );
                """
            )

    def settings(self, peer_id: int) -> dict[str, Any]:
        with self.store._connect() as db:
            row = db.execute(
                "SELECT peer_id,enabled,threshold,window_seconds FROM antinuke_settings WHERE peer_id=?",
                (peer_id,),
            ).fetchone()
        if row:
            return dict(row)
        return {"peer_id": peer_id, "enabled": True, "threshold": 5, "window_seconds": 60}

    def configure(
        self,
        peer_id: int,
        *,
        enabled: bool | None = None,
        threshold: int | None = None,
        window_seconds: int | None = None,
    ) -> dict[str, Any]:
        if peer_id < 2_000_000_000:
            raise ValueError("AntiNuke можно настроить только для беседы VK.")
        current = self.settings(peer_id)
        next_enabled = current["enabled"] if enabled is None else int(enabled)
        next_threshold = current["threshold"] if threshold is None else threshold
        next_window = current["window_seconds"] if window_seconds is None else window_seconds
        if not 3 <= next_threshold <= 30:
            raise ValueError("Порог AntiNuke должен быть от 3 до 30 действий.")
        if not 10 <= next_window <= 600:
            raise ValueError("Окно AntiNuke должно быть от 10 до 600 секунд.")
        with self.store._connect() as db:
            db.execute(
                """
                INSERT INTO antinuke_settings(peer_id,enabled,threshold,window_seconds)
                VALUES(?,?,?,?)
                ON CONFLICT(peer_id) DO UPDATE SET
                    enabled=excluded.enabled,
                    threshold=excluded.threshold,
                    window_seconds=excluded.window_seconds
                """,
                (peer_id, next_enabled, next_threshold, next_window),
            )
        self._actions = defaultdict(
            deque,
            {
                key: events
                for key, events in self._actions.items()
                if key[0] != peer_id
            },
        )
        return self.settings(peer_id)

    def record_action(
        self,
        peer_id: int,
        actor_id: int,
        action: str,
        now: float | None = None,
    ) -> dict[str, Any]:
        settings = self.settings(peer_id)
        if actor_id <= 0 or not settings["enabled"]:
            return {"triggered": False, "count": 0, "threshold": settings["threshold"]}
        stamp = time.time() if now is None else now
        key = (peer_id, actor_id)
        events = self._actions[key]
        cutoff = stamp - int(settings["window_seconds"])
        while events and events[0][0] < cutoff:
            events.popleft()
        events.append((stamp, action[:80]))
        if len(events) > 30:
            events.popleft()
        count = len(events)
        triggered = count >= int(settings["threshold"])
        if triggered:
            events.clear()
        return {
            "triggered": triggered,
            "count": count,
            "threshold": settings["threshold"],
            "window_seconds": settings["window_seconds"],
            "action": action,
        }
