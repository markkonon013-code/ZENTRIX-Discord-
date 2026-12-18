from __future__ import annotations

import time
from typing import Any


class NotificationCenter:
    """Persistent in-project notification queue for ZENTRIX users and chats."""

    def __init__(self, store: Any) -> None:
        self.store = store
        self._initialize()

    def _initialize(self) -> None:
        with self.store._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS notification_center (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    peer_id INTEGER,
                    user_id INTEGER,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'system',
                    created_at REAL NOT NULL,
                    expires_at REAL,
                    delivered_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_notification_center_pending
                    ON notification_center(user_id, peer_id, delivered_at, created_at);
                """
            )

    def add(
        self,
        *,
        title: str,
        body: str,
        kind: str = "system",
        peer_id: int | None = None,
        user_id: int | None = None,
        expires_at: float | None = None,
    ) -> int:
        clean_title = title.strip()
        clean_body = body.strip()
        if not clean_title or len(clean_title) > 120:
            raise ValueError("Заголовок уведомления должен содержать от 1 до 120 символов.")
        if not clean_body or len(clean_body) > 2700:
            raise ValueError("Текст уведомления должен содержать от 1 до 2700 символов.")
        with self.store._connect() as db:
            row = db.execute(
                """
                INSERT INTO notification_center
                    (peer_id,user_id,title,body,kind,created_at,expires_at,delivered_at)
                VALUES(?,?,?,?,?,?,?,NULL)
                RETURNING id
                """,
                (peer_id, user_id, clean_title, clean_body, kind[:40], time.time(), expires_at),
            ).fetchone()
        return int(row["id"])

    def pending(self, user_id: int | None = None, peer_id: int | None = None, limit: int = 20) -> list[dict[str, Any]]:
        now = time.time()
        safe_limit = max(1, min(limit, 100))
        with self.store._connect() as db:
            if user_id is not None:
                rows = db.execute(
                    """
                    SELECT id,peer_id,user_id,title,body,kind,created_at,expires_at
                    FROM notification_center
                    WHERE user_id=? AND delivered_at IS NULL
                      AND (expires_at IS NULL OR expires_at>?)
                    ORDER BY created_at DESC,id DESC LIMIT ?
                    """,
                    (user_id, now, safe_limit),
                ).fetchall()
            elif peer_id is not None:
                rows = db.execute(
                    """
                    SELECT id,peer_id,user_id,title,body,kind,created_at,expires_at
                    FROM notification_center
                    WHERE peer_id=? AND delivered_at IS NULL
                      AND (expires_at IS NULL OR expires_at>?)
                    ORDER BY created_at DESC,id DESC LIMIT ?
                    """,
                    (peer_id, now, safe_limit),
                ).fetchall()
            else:
                rows = db.execute(
                    """
                    SELECT id,peer_id,user_id,title,body,kind,created_at,expires_at
                    FROM notification_center
                    WHERE delivered_at IS NULL
                      AND (expires_at IS NULL OR expires_at>?)
                    ORDER BY created_at DESC,id DESC LIMIT ?
                    """,
                    (now, safe_limit),
                ).fetchall()
        return [dict(row) for row in rows]

    def mark_delivered(self, notification_id: int) -> bool:
        with self.store._connect() as db:
            cursor = db.execute(
                "UPDATE notification_center SET delivered_at=? "
                "WHERE id=? AND delivered_at IS NULL",
                (time.time(), notification_id),
            )
        return cursor.rowcount > 0
