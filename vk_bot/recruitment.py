from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any


DEPARTMENTS: dict[str, dict[str, Any]] = {
    "support": {
        "title": "Отдел технической поддержки",
        "role": "support_agent",
        "permission": "support.manage",
        "pass_score": 4,
        "questions": [
            ("Пользователь сообщил о проблеме, но не приложил подробности. Что сделать?",
             ["Закрыть обращение", "Уточнить шаги воспроизведения и необходимые данные", "Игнорировать"], 1),
            ("Как следует отвечать на обращение?",
             ["Кратко, вежливо и по существу", "Обвинить пользователя", "Обещать срок, который не проверен"], 0),
            ("Пользователь прислал токен или пароль. Как поступить?",
             ["Переслать коллегам в общий чат", "Опубликовать в тикете", "Попросить отозвать секрет и не распространять его"], 2),
            ("Если ответа пока нет, что правильно сообщить?",
             ["Сказать, что проверка продолжается, и не выдумывать результат", "Придумать решение", "Удалить обращение"], 0),
            ("Когда можно закрыть обращение?",
             ["Сразу после первого сообщения", "После ответа и решения вопроса либо объяснения дальнейших шагов", "Без уведомления автора"], 1),
        ],
    },
    "chats": {
        "title": "Отдел контроля бесед",
        "role": "activation_agent",
        "permission": "chat_review.manage",
        "pass_score": 4,
        "questions": [
            ("Что проверить при заявке на подключение беседы?",
             ["Только название беседы", "Наличие бота и необходимые права сообщества", "Личные сообщения участников"], 1),
            ("Администратор просит выдать боту права, которых нет. Что делать?",
             ["Объяснить, какие права необходимы, и дождаться подтверждения", "Одобрить без проверки", "Попросить пароль администратора"], 0),
            ("Если проверка не завершена, какой статус поставить?",
             ["Одобрено", "Отклонено навсегда", "Ожидает проверки"], 2),
            ("Можно ли публиковать данные участников беседы вне команды?",
             ["Да, если интересно", "Нет, доступ к данным ограничен рабочей необходимостью", "Да, без ограничений"], 1),
            ("Что делать при обнаружении подозрительной активности?",
             ["Зафиксировать факт и передать ответственному руководителю", "Самостоятельно скрыть следы", "Игнорировать"], 0),
        ],
    },
}


class RecruitmentManager:
    """Persistent VK discussion-to-DM recruitment flow for ZENTRIX staff."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS recruitment_candidates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    department TEXT NOT NULL,
                    topic_id INTEGER NOT NULL,
                    source_post_id INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'invited',
                    age TEXT NOT NULL DEFAULT '',
                    timezone TEXT NOT NULL DEFAULT '',
                    experience TEXT NOT NULL DEFAULT '',
                    question_index INTEGER NOT NULL DEFAULT 0,
                    answers_json TEXT NOT NULL DEFAULT '[]',
                    score INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    reviewed_by INTEGER,
                    reviewed_at REAL,
                    UNIQUE(department, source_post_id)
                );
                CREATE INDEX IF NOT EXISTS idx_recruitment_user_status
                    ON recruitment_candidates(user_id, status);
                CREATE INDEX IF NOT EXISTS idx_recruitment_status
                    ON recruitment_candidates(status, department);
                """
            )

    def create_invitation(self, user_id: int, topic_id: int, post_id: int, department: str) -> tuple[int, bool]:
        if department not in DEPARTMENTS or user_id <= 0 or post_id <= 0:
            raise ValueError("Invalid recruitment event.")
        with self._connect() as db:
            duplicate = db.execute(
                "SELECT id FROM recruitment_candidates WHERE department=? AND source_post_id=?",
                (department, post_id),
            ).fetchone()
            if duplicate:
                return int(duplicate["id"]), False
            active = db.execute(
                "SELECT id,status FROM recruitment_candidates WHERE user_id=? AND department=? "
                "AND status IN ('invited','profile_age','profile_timezone','profile_experience','test','review') "
                "ORDER BY created_at DESC LIMIT 1",
                (user_id, department),
            ).fetchone()
            if active:
                if active["status"] == "invited":
                    db.execute(
                        "UPDATE recruitment_candidates SET topic_id=?,source_post_id=? WHERE id=?",
                        (topic_id, post_id, active["id"]),
                    )
                    return int(active["id"]), True
                return int(active["id"]), False
            cursor = db.execute(
                "INSERT INTO recruitment_candidates"
                "(user_id,department,topic_id,source_post_id,status,created_at) VALUES(?,?,?,?,?,?)",
                (user_id, department, topic_id, post_id, "invited", time.time()),
            )
            return int(cursor.lastrowid), True

    def candidate(self, candidate_id: int) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM recruitment_candidates WHERE id=?", (candidate_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _keyboard(labels: list[str]) -> dict[str, Any]:
        return {
            "one_time": False,
            "buttons": [[{"action": {"type": "text", "label": label[:40]}, "color": "primary"}]
                        for label in labels],
        }

    @staticmethod
    def _result(text: str, buttons: list[str] | None = None, notify_user_id: int | None = None) -> dict[str, Any]:
        return {
            "text": text,
            "keyboard": RecruitmentManager._keyboard(buttons) if buttons else None,
            "notify_user_id": notify_user_id,
        }

    def handle_message(self, user_id: int, peer_id: int, text: str, system_roles: Any, store: Any) -> dict[str, Any] | None:
        clean = text.strip()
        decision = re.fullmatch(r"(?:Принять кандидата|Отклонить кандидата)\s+#?(\d+)", clean, re.IGNORECASE)
        curator_peer = os.getenv("RECRUITMENT_CURATORS_PEER_ID", "").strip()
        if decision and curator_peer.isdigit() and peer_id == int(curator_peer):
            candidate_id = int(decision.group(1))
            accepted = clean.casefold().startswith("принять")
            return self._decide(candidate_id, user_id, accepted, system_roles, store)

        if peer_id != user_id:
            return None

        start = re.fullmatch(r"(?:Начать регистрацию|/recruit)\s+#?(\d+)", clean, re.IGNORECASE)
        if start:
            candidate_id = int(start.group(1))
            with self._connect() as db:
                db.execute(
                    "UPDATE recruitment_candidates SET status='profile_age' "
                    "WHERE id=? AND user_id=? AND status='invited'",
                    (candidate_id, user_id),
                )
            candidate = self.candidate(candidate_id)
            if not candidate or candidate["user_id"] != user_id or candidate["status"] != "profile_age":
                return self._result("Эта ссылка регистрации недействительна или уже использована.")
            return self._result("Регистрация в ZENTRIX. Укажите ваш возраст числом.", ["Отмена"])

        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM recruitment_candidates WHERE user_id=? "
                "AND status IN ('profile_age','profile_timezone','profile_experience','test') "
                "ORDER BY created_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
        if row:
            candidate = dict(row)
            if clean.casefold() == "отмена":
                with self._connect() as db:
                    db.execute("UPDATE recruitment_candidates SET status='cancelled' WHERE id=?", (candidate["id"],))
                return self._result("Регистрация отменена.")
            if candidate["status"] == "profile_age":
                if not re.fullmatch(r"\d{1,2}", clean) or not 13 <= int(clean) <= 99:
                    return self._result("Введите возраст числом от 13 до 99.")
                with self._connect() as db:
                    db.execute("UPDATE recruitment_candidates SET age=?,status='profile_timezone' WHERE id=?", (clean, candidate["id"]))
                return self._result("Укажите ваш часовой пояс (например, UTC+3 или America/Denver).")
            if candidate["status"] == "profile_timezone":
                if not clean or len(clean) > 60:
                    return self._result("Укажите часовой пояс длиной до 60 символов.")
                with self._connect() as db:
                    db.execute("UPDATE recruitment_candidates SET timezone=?,status='profile_experience' WHERE id=?", (clean, candidate["id"]))
                return self._result("Кратко опишите опыт модерации или поддержки. Если опыта нет, так и напишите.")
            if candidate["status"] == "profile_experience":
                if not clean or len(clean) > 700:
                    return self._result("Опишите опыт в пределах 700 символов.")
                with self._connect() as db:
                    db.execute("UPDATE recruitment_candidates SET experience=?,status='test',question_index=0,answers_json='[]' WHERE id=?", (clean, candidate["id"]))
                return self._question(candidate["id"], 0)
            if candidate["status"] == "test":
                return self._answer(candidate, clean, system_roles, store)

        return None

    def _question(self, candidate_id: int, index: int) -> dict[str, Any]:
        candidate = self.candidate(candidate_id)
        department = DEPARTMENTS[candidate["department"]]
        questions = department["questions"]
        prompt, options, _correct = questions[index]
        labels = [f"{i + 1}. {option}" for i, option in enumerate(options)]
        return self._result(
            f"Тест · {department['title']}\nВопрос {index + 1}/{len(questions)}\n{prompt}",
            labels,
        )

    def _answer(self, candidate: dict[str, Any], answer: str, system_roles: Any, store: Any) -> dict[str, Any]:
        department = DEPARTMENTS[candidate["department"]]
        index = int(candidate["question_index"])
        questions = department["questions"]
        _prompt, options, correct = questions[index]
        match = re.match(r"^(\d+)[.)]", answer)
        selected = int(match.group(1)) - 1 if match else next(
            (i for i, option in enumerate(options) if answer.casefold() == option.casefold()), -1
        )
        if selected < 0 or selected >= len(options):
            labels = [f"{i + 1}. {option}" for i, option in enumerate(options)]
            return self._result("Выберите один из вариантов кнопками ниже.", labels)
        answers = json.loads(candidate["answers_json"] or "[]")
        answers.append(selected)
        score = int(candidate["score"]) + int(selected == correct)
        next_index = index + 1
        with self._connect() as db:
            db.execute(
                "UPDATE recruitment_candidates SET answers_json=?,score=?,question_index=? WHERE id=? AND status='test'",
                (json.dumps(answers), score, next_index, candidate["id"]),
            )
        if next_index < len(questions):
            return self._question(candidate["id"], next_index)
        passed = score >= int(department["pass_score"])
        with self._connect() as db:
            db.execute(
                "UPDATE recruitment_candidates SET status=? WHERE id=? AND status='test'",
                ("review" if passed else "rejected_test", candidate["id"]),
            )
        if not passed:
            return self._result(
                f"Тест завершён: {score}/{len(questions)}. Проходной балл: {department['pass_score']}. "
                "В этот раз тест не пройден. Спасибо за интерес к ZENTRIX."
            )
        result = self._result(
            f"Тест пройден: {score}/{len(questions)}. Анкета передана кураторам на рассмотрение."
        )
        result["notify_curators"] = True
        result["candidate_id"] = int(candidate["id"])
        return result

    def curator_card(self, candidate_id: int) -> dict[str, Any] | None:
        candidate = self.candidate(candidate_id)
        if not candidate:
            return None
        department = DEPARTMENTS[candidate["department"]]
        return self._result(
            "🗂 КАНДИДАТ ZENTRIX\n"
            f"Заявка: #{candidate['id']}\n"
            f"Направление: {department['title']}\n"
            f"VK ID: {candidate['user_id']}\n"
            f"Возраст: {candidate['age']}\n"
            f"Часовой пояс: {candidate['timezone']}\n"
            f"Опыт: {candidate['experience'][:500]}\n"
            f"Тест: {candidate['score']}/{len(department['questions'])}\n"
            "Решение доступно уполномоченным кураторам.",
            [f"Принять кандидата #{candidate_id}", f"Отклонить кандидата #{candidate_id}"],
        )

    def _decide(self, candidate_id: int, actor_id: int, accepted: bool, system_roles: Any, store: Any) -> dict[str, Any]:
        candidate = self.candidate(candidate_id)
        if not candidate or candidate["status"] != "review":
            return self._result("Заявка не найдена или уже рассмотрена.")
        department = DEPARTMENTS[candidate["department"]]
        from vk_bot.ceo_admin import CEOAdminStore
        curator_store = CEOAdminStore(self.path)
        if not system_roles.has_permission(actor_id, department["permission"]) and not curator_store.is_curator(actor_id, candidate["department"]):
            return self._result("Недостаточно прав куратора для этого направления.")
        status = "accepted" if accepted else "rejected"
        with self._connect() as db:
            changed = db.execute(
                "UPDATE recruitment_candidates SET status=?,reviewed_by=?,reviewed_at=? "
                "WHERE id=? AND status='review'",
                (status, actor_id, time.time(), candidate_id),
            ).rowcount
            if changed and accepted:
                db.execute(
                    "INSERT OR IGNORE INTO system_role_assignments(user_id,role_key,granted_by,granted_at) "
                    "VALUES(?,?,?,?)",
                    (candidate["user_id"], department["role"], actor_id, time.time()),
                )
        if not changed:
            return self._result("Эта заявка уже была обработана другим куратором.")
        store.audit(0, actor_id, "recruitment_" + status, candidate["user_id"],
                    f"candidate={candidate_id};department={candidate['department']}")
        message = "принят" if accepted else "отклонён"
        result = self._result(
            f"Заявка #{candidate_id}: кандидат {message}. "
            + (f"Назначена роль {department['role']}." if accepted else ""),
            notify_user_id=int(candidate["user_id"]),
        )
        result["candidate_id"] = candidate_id
        return result

    def candidate_notification(self, candidate_id: int) -> str:
        candidate = self.candidate(candidate_id)
        if not candidate:
            return "Статус вашей заявки обновлён."
        if candidate["status"] == "accepted":
            return "Ваша заявка в ZENTRIX одобрена. Вам назначена роль сотрудника соответствующего отдела."
        return "Спасибо за заявку в ZENTRIX. По результатам рассмотрения кандидатура не одобрена."
