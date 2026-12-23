from __future__ import annotations

import os
import time
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


EVENT_START = date(2026, 12, 23)
EVENT_END = date(2027, 1, 5)
EVENT_DAYS = 14
TIMEZONE_NAME = os.getenv("ZENTRIX_EVENT_TIMEZONE", "Europe/Moscow")
ADVENT_REWARDS = (10, 10, 15, 15, 20, 20, 25, 25, 30, 30, 40, 40, 50, 100)
QUEST_REWARD = 20

# Answers are intentionally simple, VK-friendly and case-insensitive.
DAILY_QUESTS = (
    ("Как называется экосистема, в которой проходит событие?", ("zentrix",)),
    ("Какой символ ZENTRIX обозначает успешное действие?", ("✦",)),
    ("Как называется платформа, для которой сейчас работает бот?", ("вк", "vk", "вконтакте")),
    ("Какой командой обычно открывают список возможностей бота?", ("/help", "help")),
    ("Как называется модуль защиты от рейдов?", ("antiraid", "анти-рейд", "антирейд")),
    ("Как называется система уведомлений ZENTRIX?", ("notification center", "центр уведомлений", "уведомления")),
    ("Как называется модуль резервного копирования?", ("backup system", "backup", "резервное копирование", "бэкап")),
    ("Как называется система экономики бота?", ("economy", "экономика")),
    ("Какой командой можно проверить отклик бота?", ("/ping", "ping")),
    ("Как называется модуль защиты от опасных действий администраторов?", ("antinuke", "анти-нук", "антинук")),
    ("Как называется система промокодов?", ("promo", "промокоды")),
    ("Как называется система розыгрышей?", ("giveaways", "розыгрыши", "розыгрыш")),
    ("Как называется единый бренд бота?", ("zentrix",)),
    ("В какой день завершается зимнее событие? Напишите дату ДД.ММ.", ("05.01", "5.01", "05/01", "5/01")),
)


def _event_timezone() -> ZoneInfo:
    try:
        return ZoneInfo(TIMEZONE_NAME)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def _local_date(now: datetime | None = None) -> date:
    if now is None:
        return datetime.now(_event_timezone()).date()
    if now.tzinfo is None:
        return now.replace(tzinfo=_event_timezone()).date()
    return now.astimezone(_event_timezone()).date()


def _day_number(today: date) -> int:
    return (today - EVENT_START).days + 1


class WinterEventManager:
    """Persistent, idempotent winter event state for the VK community bot."""

    def __init__(self, store: Any) -> None:
        self.store = store
        self._initialize()

    def _initialize(self) -> None:
        with self.store._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS winter_event_scores (
                    user_id BIGINT PRIMARY KEY,
                    points BIGINT NOT NULL DEFAULT 0,
                    updated_at DOUBLE PRECISION NOT NULL
                );
                CREATE TABLE IF NOT EXISTS winter_event_advent_claims (
                    user_id BIGINT NOT NULL,
                    event_day INTEGER NOT NULL CHECK(event_day BETWEEN 1 AND 14),
                    reward_points INTEGER NOT NULL,
                    claimed_at DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY(user_id, event_day)
                );
                CREATE TABLE IF NOT EXISTS winter_event_quest_claims (
                    user_id BIGINT NOT NULL,
                    quest_date TEXT NOT NULL,
                    event_day INTEGER NOT NULL,
                    reward_points INTEGER NOT NULL,
                    completed_at DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY(user_id, quest_date)
                );
                CREATE INDEX IF NOT EXISTS idx_winter_event_scores
                    ON winter_event_scores(points DESC, updated_at ASC);
                """
            )

    def event_state(self, now: datetime | None = None) -> dict[str, Any]:
        today = _local_date(now)
        if today < EVENT_START:
            return {"status": "upcoming", "day": 0, "date": today}
        if today > EVENT_END:
            return {"status": "finished", "day": EVENT_DAYS, "date": today}
        return {"status": "active", "day": _day_number(today), "date": today}

    def calendar(self, user_id: int, now: datetime | None = None) -> dict[str, Any]:
        if user_id <= 0:
            raise ValueError("VK ID должен быть положительным.")
        state = self.event_state(now)
        with self.store._connect() as db:
            rows = db.execute(
                "SELECT event_day,reward_points FROM winter_event_advent_claims WHERE user_id=?",
                (user_id,),
            ).fetchall()
            score = db.execute(
                "SELECT points FROM winter_event_scores WHERE user_id=?",
                (user_id,),
            ).fetchone()
        claimed = {int(row["event_day"]): int(row["reward_points"]) for row in rows}
        unlocked = int(state["day"]) if state["status"] in {"active", "finished"} else 0
        return {
            **state,
            "claimed": claimed,
            "points": int(score["points"]) if score else 0,
            "days": [
                {
                    "day": day,
                    "reward": ADVENT_REWARDS[day - 1],
                    "unlocked": day <= unlocked and state["status"] != "finished",
                    "claimed": day in claimed,
                }
                for day in range(1, EVENT_DAYS + 1)
            ],
        }

    def claim_day(
        self, user_id: int, event_day: int | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        if user_id <= 0:
            raise ValueError("VK ID должен быть положительным.")
        state = self.event_state(now)
        if state["status"] != "active":
            return {"ok": False, "reason": "event_not_active", "state": state["status"]}
        current_day = int(state["day"])
        target_day = current_day if event_day is None else int(event_day)
        if not 1 <= target_day <= EVENT_DAYS:
            return {"ok": False, "reason": "invalid_day"}
        if target_day > current_day:
            return {"ok": False, "reason": "day_locked", "current_day": current_day}
        reward = ADVENT_REWARDS[target_day - 1]
        stamp = time.time()
        with self.store._connect() as db:
            cursor = db.execute(
                """
                INSERT INTO winter_event_advent_claims(user_id,event_day,reward_points,claimed_at)
                VALUES(?,?,?,?) ON CONFLICT(user_id,event_day) DO NOTHING
                """,
                (user_id, target_day, reward, stamp),
            )
            if cursor.rowcount <= 0:
                return {"ok": False, "reason": "already_claimed", "day": target_day}
            db.execute(
                """
                INSERT INTO winter_event_scores(user_id,points,updated_at) VALUES(?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    points=winter_event_scores.points+excluded.points,
                    updated_at=excluded.updated_at
                """,
                (user_id, reward, stamp),
            )
            row = db.execute(
                "SELECT points FROM winter_event_scores WHERE user_id=?",
                (user_id,),
            ).fetchone()
        return {"ok": True, "day": target_day, "reward": reward, "points": int(row["points"])}

    def quest(self, now: datetime | None = None) -> dict[str, Any]:
        state = self.event_state(now)
        if state["status"] != "active":
            return {"available": False, "state": state["status"]}
        day = int(state["day"])
        question, _answers = DAILY_QUESTS[day - 1]
        return {
            "available": True,
            "day": day,
            "date": state["date"].isoformat(),
            "question": question,
            "reward": QUEST_REWARD,
        }

    def answer_quest(
        self, user_id: int, answer: str, now: datetime | None = None
    ) -> dict[str, Any]:
        if user_id <= 0:
            raise ValueError("VK ID должен быть положительным.")
        quest = self.quest(now)
        if not quest["available"]:
            return {"ok": False, "reason": "quest_not_available"}
        normalized = " ".join(answer.casefold().strip().split())
        if normalized not in DAILY_QUESTS[int(quest["day"]) - 1][1]:
            return {"ok": False, "reason": "incorrect_answer"}
        stamp = time.time()
        with self.store._connect() as db:
            cursor = db.execute(
                """
                INSERT INTO winter_event_quest_claims
                    (user_id,quest_date,event_day,reward_points,completed_at)
                VALUES(?,?,?,?,?) ON CONFLICT(user_id,quest_date) DO NOTHING
                """,
                (user_id, quest["date"], quest["day"], QUEST_REWARD, stamp),
            )
            if cursor.rowcount <= 0:
                return {"ok": False, "reason": "already_completed"}
            db.execute(
                """
                INSERT INTO winter_event_scores(user_id,points,updated_at) VALUES(?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    points=winter_event_scores.points+excluded.points,
                    updated_at=excluded.updated_at
                """,
                (user_id, QUEST_REWARD, stamp),
            )
            row = db.execute(
                "SELECT points FROM winter_event_scores WHERE user_id=?",
                (user_id,),
            ).fetchone()
        return {"ok": True, "reward": QUEST_REWARD, "points": int(row["points"])}

    def leaderboard(self, limit: int = 10) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 50))
        with self.store._connect() as db:
            rows = db.execute(
                """
                SELECT user_id,points,updated_at
                FROM winter_event_scores
                ORDER BY points DESC,updated_at ASC,user_id ASC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [dict(row) for row in rows]
