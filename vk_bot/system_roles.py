from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from vk_bot.database import connect_database, resolve_database_settings
from vk_bot.service_chats import owner_ids

# 56 predefined global roles. These are separate from per-chat priority roles.
ROLE_GROUP_CODES = {
    "Руководство": "LEAD",
    "Модерация": "MOD",
    "Поддержка": "SUP",
    "Технический отдел": "TECH",
    "Сообщество": "COMM",
    "Контроль бесед": "CHAT",
    "Специальные статусы": "SPEC",
}
ROLE_GROUPS: dict[str, list[tuple[str, str, str, tuple[str, ...]]]] = {
    "Руководство": [
        ("system_director", "Директор системы", "Системная должность ZENTRIX: Директор системы.", ("system.manage", "system_roles.manage", "moderation.manage", "support.manage", "economy.manage", "analytics.view", "settings.manage")),
        ("system_admin", "Заместитель директора", "Системная должность ZENTRIX: Заместитель директора.", ("system_roles.manage", "moderation.manage", "support.manage", "economy.manage", "analytics.view", "settings.manage")),
        ("deputy_admin", "Главный администратор", "Системная должность ZENTRIX: Главный администратор.", ("moderation.manage", "support.manage", "analytics.view", "settings.view")),
        ("operations_manager", "Заместитель главного администратора", "Системная должность ZENTRIX: Заместитель главного администратора.", ("support.manage", "moderation.review", "analytics.view")),
        ("project_manager", "Руководитель направления", "Системная должность ZENTRIX: Руководитель направления.", ("system.view", "analytics.view", "support.view")),
        ("security_director", "Заместитель руководителя", "Системная должность ZENTRIX: Заместитель руководителя.", ("security.manage", "audit.view", "moderation.review")),
        ("auditor", "Старший куратор", "Системная должность ZENTRIX: Старший куратор.", ("audit.view", "analytics.view")),
        ("observer", "Куратор системы", "Системная должность ZENTRIX: Куратор системы.", ("system.view",)),
    ],
    "Модерация": [
        ("chief_moderator", "Главный модератор", "Системная должность ZENTRIX: Главный модератор.", ("moderation.manage", "moderation.review", "audit.view")),
        ("senior_moderator", "Заместитель главного модератора", "Системная должность ZENTRIX: Заместитель главного модератора.", ("moderation.manage", "moderation.review")),
        ("moderator", "Старший модератор", "Системная должность ZENTRIX: Старший модератор.", ("moderation.review",)),
        ("junior_moderator", "Модератор", "Системная должность ZENTRIX: Модератор.", ("moderation.review",)),
        ("chat_moderator", "Младший модератор", "Системная должность ZENTRIX: Младший модератор.", ("moderation.review",)),
        ("anti_spam_moderator", "Стажёр модерации", "Системная должность ZENTRIX: Стажёр модерации.", ("moderation.review", "automod.review")),
        ("appeals_moderator", "Специалист по жалобам", "Системная должность ZENTRIX: Специалист по жалобам.", ("appeals.review", "moderation.review")),
        ("moderator_trainee", "Контролёр качества модерации", "Системная должность ZENTRIX: Контролёр качества модерации.", ("moderation.read",)),
    ],
    "Поддержка": [
        ("support_lead", "Руководитель поддержки", "Системная должность ZENTRIX: Руководитель поддержки.", ("support.manage", "support.reply", "support.view")),
        ("senior_support", "Заместитель руководителя поддержки", "Системная должность ZENTRIX: Заместитель руководителя поддержки.", ("support.reply", "support.view")),
        ("support_agent", "Старший специалист поддержки", "Системная должность ZENTRIX: Старший специалист поддержки.", ("support.reply", "support.view")),
        ("junior_support", "Специалист поддержки", "Системная должность ZENTRIX: Специалист поддержки.", ("support.reply",)),
        ("ticket_manager", "Младший специалист поддержки", "Системная должность ZENTRIX: Младший специалист поддержки.", ("support.manage",)),
        ("complaints_manager", "Стажёр поддержки", "Системная должность ZENTRIX: Стажёр поддержки.", ("complaints.manage", "support.view")),
        ("user_relations", "Специалист по обращениям", "Системная должность ZENTRIX: Специалист по обращениям.", ("support.reply", "users.view")),
        ("knowledge_manager", "Консультант сообщества", "Системная должность ZENTRIX: Консультант сообщества.", ("knowledge.manage",)),
    ],
    "Технический отдел": [
        ("technical_director", "Технический директор", "Системная должность ZENTRIX: Технический директор.", ("system.view", "technical.manage", "analytics.view")),
        ("backend_developer", "Главный разработчик", "Системная должность ZENTRIX: Главный разработчик.", ("technical.read",)),
        ("api_engineer", "Разработчик", "Системная должность ZENTRIX: Разработчик.", ("technical.read",)),
        ("database_admin", "Backend-разработчик", "Системная должность ZENTRIX: Backend-разработчик.", ("database.manage",)),
        ("devops_engineer", "Frontend-разработчик", "Системная должность ZENTRIX: Frontend-разработчик.", ("deployment.manage", "system.view")),
        ("infrastructure_admin", "Системный инженер", "Системная должность ZENTRIX: Системный инженер.", ("infrastructure.manage", "system.view")),
        ("qa_engineer", "Специалист по безопасности", "Системная должность ZENTRIX: Специалист по безопасности.", ("quality.manage", "system.view")),
        ("release_manager", "Технический стажёр", "Системная должность ZENTRIX: Технический стажёр.", ("release.manage", "system.view")),
    ],
    "Сообщество": [
        ("community_manager", "Руководитель сообщества", "Системная должность ZENTRIX: Руководитель сообщества.", ("community.manage", "analytics.view")),
        ("chat_manager", "Старший куратор сообщества", "Системная должность ZENTRIX: Старший куратор сообщества.", ("chat.manage", "analytics.view")),
        ("event_manager", "Куратор сообщества", "Системная должность ZENTRIX: Куратор сообщества.", ("events.manage",)),
        ("content_manager", "Организатор мероприятий", "Системная должность ZENTRIX: Организатор мероприятий.", ("content.manage",)),
        ("news_editor", "Контент-менеджер", "Системная должность ZENTRIX: Контент-менеджер.", ("news.publish",)),
        ("partner_manager", "Редактор", "Системная должность ZENTRIX: Редактор.", ("partners.manage",)),
        ("ambassador", "Амбассадор ZENTRIX", "Системная должность ZENTRIX: Амбассадор ZENTRIX.", ("community.read",)),
        ("vip_manager", "Представитель сообщества", "Системная должность ZENTRIX: Представитель сообщества.", ("vip.manage", "users.view")),
    ],
    "Контроль бесед": [
        ("chat_control_lead", "Руководитель контроля бесед", "Системная должность ZENTRIX: Руководитель контроля бесед.", ("chat_review.view", "chat_review.check", "chat_review.activate", "chat_review.suspend", "chat_review.manage")),
        ("chat_control_deputy", "Заместитель руководителя", "Системная должность ZENTRIX: Заместитель руководителя.", ("chat_review.view", "chat_review.check", "chat_review.activate", "chat_review.suspend")),
        ("senior_activation_agent", "Старший инспектор бесед", "Системная должность ZENTRIX: Старший инспектор бесед.", ("chat_review.view", "chat_review.check", "chat_review.activate")),
        ("activation_agent", "Инспектор бесед", "Системная должность ZENTRIX: Инспектор бесед.", ("chat_review.view", "chat_review.check", "chat_review.activate")),
        ("junior_activation_agent", "Модератор бесед", "Системная должность ZENTRIX: Модератор бесед.", ("chat_review.view", "chat_review.check")),
        ("conversation_inspector", "Специалист по жалобам бесед", "Системная должность ZENTRIX: Специалист по жалобам бесед.", ("chat_review.view", "chat_review.check")),
        ("connection_support", "Аналитик бесед", "Системная должность ZENTRIX: Аналитик бесед.", ("chat_review.view", "chat_review.check")),
        ("chat_control_trainee", "Стажёр контроля бесед", "Системная должность ZENTRIX: Стажёр контроля бесед.", ("chat_review.view",)),
    ],
    "Специальные статусы": [
        ("developer", "Основатель", "Системная должность ZENTRIX: Основатель.", ("*",)),
        ("lead_developer", "Разработчик проекта", "Системная должность ZENTRIX: Разработчик проекта.", ("technical.manage", "system.view")),
        ("premium_user", "Почётный участник", "Системная должность ZENTRIX: Почётный участник.", ("premium.features",)),
        ("trusted_user", "Ветеран команды", "Системная должность ZENTRIX: Ветеран команды.", ("profile.trusted",)),
        ("vip_user", "VIP ZENTRIX", "Системная должность ZENTRIX: VIP ZENTRIX.", ("vip.features",)),
        ("analyst", "Партнёр проекта", "Системная должность ZENTRIX: Партнёр проекта.", ("analytics.view",)),
        ("beta_tester", "Тестировщик", "Системная должность ZENTRIX: Тестировщик.", ("beta.access",)),
        ("verified_user", "Специальный статус", "Системная должность ZENTRIX: Специальный статус.", ("profile.verified",)),
    ],
}

ROLE_DEFINITIONS: dict[str, dict[str, Any]] = {
    key: {
        "key": key, "name": name, "group": group,
        "department_code": ROLE_GROUP_CODES[group],
        "rank_code": f"{ROLE_GROUP_CODES[group]}-{index:02d}",
        "description": description, "permissions": permissions,
    }
    for group, roles in ROLE_GROUPS.items()
    for index, (key, name, description, permissions) in enumerate(roles, start=1)
}
PRIVILEGED_ROLE_KEYS = {"developer", "system_director", "system_admin"}

class _ConnectionAdapter:
    """Keep the role store's small SQL surface compatible across both drivers."""

    def __init__(self, connection: Any, backend: str) -> None:
        self.connection = connection
        self.backend = backend

    def execute(self, statement: str, parameters: tuple[Any, ...] = ()) -> Any:
        if self.backend == "postgresql":
            statement = statement.replace("?", "%s")
            normalized = statement.lstrip().upper()
            if normalized.startswith("INSERT OR IGNORE INTO"):
                statement = statement.replace("INSERT OR IGNORE INTO", "INSERT INTO", 1)
                statement += " ON CONFLICT DO NOTHING"
        return self.connection.execute(statement, parameters)


class SystemRoleManager:
    """Global ZENTRIX role assignments, independent from VK chat administrator roles."""

    def __init__(self, database_path: str | Path = "data/zentrix.sqlite3") -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.getenv("DATABASE_URL", "").strip():
            self.database_settings = resolve_database_settings()
        else:
            self.database_settings = resolve_database_settings(
                {"DATABASE_PATH": str(self.path)}
            )
        self._initialize()
        self._bootstrap_developers()

    @contextmanager
    def _connect(self) -> Iterator[_ConnectionAdapter]:
        connection = connect_database(self.database_settings)
        try:
            yield _ConnectionAdapter(connection, self.database_settings.backend)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as db:
            user_id_type = "BIGINT" if self.database_settings.backend == "postgresql" else "INTEGER"
            db.execute(
                f"""
                CREATE TABLE IF NOT EXISTS system_role_assignments (
                    user_id {user_id_type} NOT NULL,
                    role_key TEXT NOT NULL,
                    granted_by {user_id_type} NOT NULL,
                    granted_at DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY (user_id, role_key)
                )
                """
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_system_roles_user "
                "ON system_role_assignments(user_id)"
            )
            db.execute(
                f"""
                CREATE TABLE IF NOT EXISTS department_personnel_history (
                    id {"BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY" if self.database_settings.backend == "postgresql" else "INTEGER PRIMARY KEY AUTOINCREMENT"},
                    target_user_id {user_id_type} NOT NULL,
                    actor_user_id {user_id_type} NOT NULL,
                    action TEXT NOT NULL,
                    old_role_keys TEXT NOT NULL DEFAULT '[]',
                    new_role_key TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    created_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_department_personnel_history "
                "ON department_personnel_history(target_user_id,created_at DESC)"
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS department_leadership (
                    department TEXT PRIMARY KEY,
                    head_user_id BIGINT,
                    deputy_user_id BIGINT,
                    assigned_by BIGINT NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            db.execute(
                f"""
                CREATE TABLE IF NOT EXISTS department_work_items (
                    id {"BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY" if self.database_settings.backend == "postgresql" else "INTEGER PRIMARY KEY AUTOINCREMENT"},
                    area TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'open',
                    created_by {user_id_type} NOT NULL,
                    assigned_to {user_id_type},
                    updated_by {user_id_type} NOT NULL,
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                )
                """
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_department_work_area "
                "ON department_work_items(area,status,updated_at DESC)"
            )

    def _bootstrap_developers(self) -> None:
        configured_owners = owner_ids()
        if not configured_owners:
            return
        with self._connect() as db:
            for user_id in configured_owners:
                db.execute(
                    "INSERT OR IGNORE INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                    (user_id, "developer", user_id, time.time()),
                )

    @staticmethod
    def role(role_key: str) -> dict[str, Any] | None:
        return ROLE_DEFINITIONS.get(role_key.casefold())

    def list_roles(self, group: str | None = None) -> list[dict[str, Any]]:
        result = []
        for group_name, roles in ROLE_GROUPS.items():
            if group and group_name.casefold() != group.casefold():
                continue
            result.extend(ROLE_DEFINITIONS[key] for key, *_ in roles)
        return result

    def user_roles(self, user_id: int) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT role_key,granted_by,granted_at FROM system_role_assignments WHERE user_id=? ORDER BY granted_at",
                (user_id,),
            ).fetchall()
        return [
            {**ROLE_DEFINITIONS[row["role_key"]], "granted_by": row["granted_by"], "granted_at": row["granted_at"]}
            for row in rows if row["role_key"] in ROLE_DEFINITIONS
        ]

    def group_members(self, group: str) -> list[dict[str, Any]]:
        """Return role assignments for one predefined department."""
        selected = next(
            ((name, roles) for name, roles in ROLE_GROUPS.items() if name.casefold() == group.casefold()),
            None,
        )
        if selected is None:
            return []
        role_keys = [item[0] for item in selected[1]]
        placeholders = ",".join("?" for _ in role_keys)
        with self._connect() as db:
            rows = db.execute(
                f"SELECT user_id,role_key,granted_by,granted_at FROM system_role_assignments "
                f"WHERE role_key IN ({placeholders}) ORDER BY granted_at DESC,user_id",
                tuple(role_keys),
            ).fetchall()
        names = {key: name for key, name, _description, _permissions in selected[1]}
        return [
            {
                "user_id": int(row["user_id"]),
                "role_key": str(row["role_key"]),
                "role_name": names.get(str(row["role_key"]), str(row["role_key"])),
                "granted_by": int(row["granted_by"]),
                "granted_at": float(row["granted_at"]),
            }
            for row in rows
        ]

    def is_group_member(self, user_id: int, group: str) -> bool:
        return any(item["user_id"] == user_id for item in self.group_members(group))

    def department_stats(self) -> list[dict[str, Any]]:
        result = []
        for group_name in ROLE_GROUPS:
            assignments = self.group_members(group_name)
            result.append({
                "group": group_name,
                "roles": len(ROLE_GROUPS[group_name]),
                "members": len({item["user_id"] for item in assignments}),
                "assignments": len(assignments),
            })
        return result

    def has_permission(self, user_id: int, permission: str) -> bool:
        return any(
            "*" in role["permissions"] or permission in role["permissions"]
            for role in self.user_roles(user_id)
        )

    def can_manage_roles(self, user_id: int) -> bool:
        return self.has_permission(user_id, "system_roles.manage")

    def _can_delegate_role(self, actor_id: int, role: dict[str, Any]) -> bool:
        actor_permissions = {
            permission
            for assigned in self.user_roles(actor_id)
            for permission in assigned["permissions"]
        }
        if "*" in actor_permissions:
            return True

        implied_permissions = {
            "moderation.manage": {"moderation.review"},
            "support.manage": {"support.view", "support.reply"},
        }
        effective_permissions = set(actor_permissions)
        for permission in actor_permissions:
            effective_permissions.update(implied_permissions.get(permission, set()))

        requested = set(role["permissions"])
        return "*" not in requested and requested.issubset(effective_permissions)

    def can_delegate_role(self, actor_id: int, role_key: str) -> bool:
        """Return whether an actor may grant a role under current delegation rules."""
        role_key = role_key.casefold()
        role = ROLE_DEFINITIONS.get(role_key)
        if role is None:
            return False
        if role_key in PRIVILEGED_ROLE_KEYS and not self.has_permission(actor_id, "*"):
            return False
        return self._can_delegate_role(actor_id, role)

    def grant(self, actor_id: int, user_id: int, role_key: str) -> tuple[bool, str]:
        role_key = role_key.casefold()
        role = ROLE_DEFINITIONS.get(role_key)
        if role is None:
            return False, "Неизвестный ключ роли."
        if not self.can_manage_roles(actor_id):
            return False, "Недостаточно прав для управления системными ролями."
        if role_key in PRIVILEGED_ROLE_KEYS and not self.has_permission(actor_id, "*"):
            return False, "Эту системную роль может назначить только разработчик."
        if not self._can_delegate_role(actor_id, role):
            return False, "Нельзя выдать роль с полномочиями выше ваших собственных."
        with self._connect() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (user_id, role_key, actor_id, time.time()),
            )
        return (cursor.rowcount > 0, "Роль назначена." if cursor.rowcount else "У пользователя уже есть эта роль.")

    def revoke(self, actor_id: int, user_id: int, role_key: str) -> tuple[bool, str]:
        role_key = role_key.casefold()
        if role_key not in ROLE_DEFINITIONS:
            return False, "Неизвестный ключ роли."
        if not self.can_manage_roles(actor_id):
            return False, "Недостаточно прав для управления системными ролями."
        if role_key in PRIVILEGED_ROLE_KEYS and not self.has_permission(actor_id, "*"):
            return False, "Эту системную роль может снять только разработчик."
        if not self._can_delegate_role(actor_id, ROLE_DEFINITIONS[role_key]):
            return False, "Нельзя снимать роли с полномочиями выше ваших собственных."
        if user_id == actor_id and role_key == "developer":
            return False, "Нельзя снять собственную роль разработчика этой командой."
        with self._connect() as db:
            cursor = db.execute(
                "DELETE FROM system_role_assignments WHERE user_id=? AND role_key=?",
                (user_id, role_key),
            )
        return (cursor.rowcount > 0, "Роль снята." if cursor.rowcount else "У пользователя нет этой роли.")

    def personnel_change(
        self, actor_id: int, user_id: int, action: str,
        role_key: str | None = None, reason: str = "",
    ) -> tuple[bool, str]:
        """Apply a personnel change atomically and preserve its history."""
        action = action.casefold()
        if action not in {"appoint", "promote", "transfer", "dismiss"}:
            return False, "Неизвестный тип кадровой операции."
        global_manager = self.can_manage_roles(actor_id) or self.has_permission(actor_id, "*")
        managed_department = None if global_manager else self.managed_department(actor_id)
        if not global_manager and managed_department is None:
            return False, "Недостаточно прав для кадровых операций."
        role_key = (role_key or "").casefold()
        role = ROLE_DEFINITIONS.get(role_key) if role_key else None
        if action != "dismiss":
            if role is None:
                return False, "Неизвестный ключ должности."
            if role_key in PRIVILEGED_ROLE_KEYS and not self.has_permission(actor_id, "*"):
                return False, "Эту системную роль может назначить только разработчик."

        groups = list(ROLE_GROUPS.items())
        department_names = [name for name, _roles in groups if name != "Специальные статусы"]
        new_group = next(
            (name for name, roles in groups if role_key and any(item[0] == role_key for item in roles)),
            None,
        ) if role_key else None
        if action in {"promote", "transfer"} and new_group not in department_names:
            return False, "Выберите должность одного из системных подразделений."
        if managed_department is not None:
            if action == "transfer":
                return False, "Руководитель подразделения не может переводить сотрудников в другие отделы."
            if action in {"appoint", "promote"} and new_group != managed_department:
                return False, "Вы можете назначать и повышать сотрудников только в своём подразделении."
        if action != "dismiss" and not self._can_delegate_role(actor_id, role):
            return False, "Нельзя назначить должность с полномочиями выше ваших собственных."

        with self._connect() as db:
            rows = db.execute(
                "SELECT role_key FROM system_role_assignments WHERE user_id=? ORDER BY granted_at",
                (user_id,),
            ).fetchall()
            current = [str(row["role_key"]) for row in rows]
            group_keys = {
                name: {item[0] for item in roles}
                for name, roles in groups
            }
            department_keys = set().union(*(group_keys[name] for name in department_names))
            old_department_keys = [key for key in current if key in department_keys]
            if managed_department is not None:
                allowed_keys = {item[0] for item in ROLE_GROUPS[managed_department]}
                old_department_keys = [key for key in old_department_keys if key in allowed_keys]

            if action == "appoint" and role_key in current:
                return False, "У сотрудника уже есть эта должность."
            if action == "promote" and not any(key in group_keys[new_group] for key in current):
                return False, "Для повышения сотрудник уже должен состоять в этом подразделении."
            if action == "dismiss" and not old_department_keys:
                return False, "У сотрудника нет действующей должности в подразделениях."

            if action == "promote":
                remove_keys = [key for key in current if key in group_keys[new_group] and key != role_key]
            elif action in {"transfer", "dismiss"}:
                remove_keys = old_department_keys
            else:
                remove_keys = []

            for old_key in remove_keys:
                old_role = ROLE_DEFINITIONS.get(old_key)
                if old_role is None or not self._can_delegate_role(actor_id, old_role):
                    return False, f"Недостаточно полномочий для снятия должности {old_key}."

            stamp = time.time()
            for old_key in remove_keys:
                db.execute(
                    "DELETE FROM system_role_assignments WHERE user_id=? AND role_key=?",
                    (user_id, old_key),
                )
            if action != "dismiss":
                db.execute(
                    "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                    (user_id, role_key, actor_id, stamp),
                )
            db.execute(
                "INSERT INTO department_personnel_history("
                "target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at"
                ") VALUES(?,?,?,?,?,?,?)",
                (user_id, actor_id, action, json.dumps(remove_keys, ensure_ascii=False),
                 role_key, reason.strip()[:300], stamp),
            )
            # A person who no longer belongs to a department must not retain its leadership.
            for department_name, department_roles in ROLE_GROUPS.items():
                if department_name == "Специальные статусы":
                    continue
                keys = [item[0] for item in department_roles]
                marks = ",".join("?" for _ in keys)
                remaining = db.execute(
                    f"SELECT 1 FROM system_role_assignments WHERE user_id=? "
                    f"AND role_key IN ({marks}) LIMIT 1",
                    (user_id, *keys),
                ).fetchone()
                if remaining is None:
                    db.execute(
                        "UPDATE department_leadership SET "
                        "head_user_id=CASE WHEN head_user_id=? THEN NULL ELSE head_user_id END,"
                        "deputy_user_id=CASE WHEN deputy_user_id=? THEN NULL ELSE deputy_user_id END,"
                        "assigned_by=?,updated_at=? WHERE department=?",
                        (user_id, user_id, actor_id, stamp, department_name),
                    )
                    empty = db.execute(
                        "SELECT head_user_id,deputy_user_id FROM department_leadership WHERE department=?",
                        (department_name,),
                    ).fetchone()
                    if empty and empty["head_user_id"] is None and empty["deputy_user_id"] is None:
                        db.execute(
                            "DELETE FROM department_leadership WHERE department=?",
                            (department_name,),
                        )
        labels = {
            "appoint": "Назначение оформлено.",
            "promote": "Повышение оформлено.",
            "transfer": "Перевод оформлен.",
            "dismiss": "Сотрудник снят с должности.",
        }
        return True, labels[action]

    def department_leadership(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT department,head_user_id,deputy_user_id,assigned_by,updated_at "
                "FROM department_leadership ORDER BY department"
            ).fetchall()
        return [dict(row) for row in rows]

    def managed_department(self, user_id: int) -> str | None:
        with self._connect() as db:
            rows = db.execute(
                "SELECT department FROM department_leadership "
                "WHERE head_user_id=? OR deputy_user_id=?",
                (user_id, user_id),
            ).fetchall()
        departments = [str(row["department"]) for row in rows]
        return departments[0] if len(departments) == 1 else None

    def set_department_leader(
        self, actor_id: int, department: str, position: str, target_id: int
    ) -> tuple[bool, str]:
        if not (self.can_manage_roles(actor_id) or self.has_permission(actor_id, "*")):
            return False, "Назначать руководителей может только системная администрация."
        selected = next(
            ((name, roles) for name, roles in ROLE_GROUPS.items()
             if name.casefold() == department.casefold() and name != "Специальные статусы"),
            None,
        )
        if selected is None:
            return False, "Подразделение не найдено."
        normalized_position = position.casefold()
        if normalized_position not in {"head", "deputy"}:
            return False, "Должность руководителя: head или deputy."
        if target_id <= 0:
            return False, "Укажите корректный положительный VK ID."
        role_keys = [item[0] for item in selected[1]]
        placeholders = ",".join("?" for _ in role_keys)
        with self._connect() as db:
            member = db.execute(
                f"SELECT 1 FROM system_role_assignments WHERE user_id=? "
                f"AND role_key IN ({placeholders}) LIMIT 1",
                (target_id, *role_keys),
            ).fetchone()
            if member is None:
                return False, "Сначала назначьте пользователя на должность в этом подразделении."
            current = db.execute(
                "SELECT head_user_id,deputy_user_id FROM department_leadership WHERE department=?",
                (selected[0],),
            ).fetchone()
            other_position = "deputy_user_id" if normalized_position == "head" else "head_user_id"
            if current and current[other_position] == target_id:
                return False, "Один сотрудник не может одновременно быть начальником и заместителем."
            other_department = db.execute(
                "SELECT department FROM department_leadership "
                "WHERE (head_user_id=? OR deputy_user_id=?) AND department<>? LIMIT 1",
                (target_id, target_id, selected[0]),
            ).fetchone()
            if other_department:
                return False, "Сотрудник уже занимает руководящую должность в другом подразделении."
            column = "head_user_id" if normalized_position == "head" else "deputy_user_id"
            if current is None:
                head_id = target_id if normalized_position == "head" else None
                deputy_id = target_id if normalized_position == "deputy" else None
                db.execute(
                    "INSERT INTO department_leadership(department,head_user_id,deputy_user_id,assigned_by,updated_at) "
                    "VALUES(?,?,?,?,?)",
                    (selected[0], head_id, deputy_id, actor_id, time.time()),
                )
            else:
                db.execute(
                    f"UPDATE department_leadership SET {column}=?,assigned_by=?,updated_at=? WHERE department=?",
                    (target_id, actor_id, time.time(), selected[0]),
                )
        return True, f"{'Начальник' if normalized_position == 'head' else 'Заместитель'} назначен: VK ID {target_id}."

    def clear_department_leader(
        self, actor_id: int, department: str, position: str
    ) -> tuple[bool, str]:
        if not (self.can_manage_roles(actor_id) or self.has_permission(actor_id, "*")):
            return False, "Снимать руководителей может только системная администрация."
        selected = next(
            (name for name in ROLE_GROUPS if name.casefold() == department.casefold()
             and name != "Специальные статусы"),
            None,
        )
        normalized_position = position.casefold()
        if selected is None:
            return False, "Подразделение не найдено."
        if normalized_position not in {"head", "deputy"}:
            return False, "Должность руководителя: head или deputy."
        column = "head_user_id" if normalized_position == "head" else "deputy_user_id"
        with self._connect() as db:
            cursor = db.execute(
                f"UPDATE department_leadership SET {column}=NULL,assigned_by=?,updated_at=? WHERE department=?",
                (actor_id, time.time(), selected),
            )
            if cursor.rowcount == 0:
                return False, "Запись руководства не найдена."
            row = db.execute(
                "SELECT head_user_id,deputy_user_id FROM department_leadership WHERE department=?",
                (selected,),
            ).fetchone()
            if row and row["head_user_id"] is None and row["deputy_user_id"] is None:
                db.execute("DELETE FROM department_leadership WHERE department=?", (selected,))
        return True, "Руководящая должность освобождена."

    def staff_directory(self) -> list[dict[str, Any]]:
        """Return deduplicated personnel records from current assignments and history."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT user_id FROM system_role_assignments "
                "UNION SELECT target_user_id AS user_id FROM department_personnel_history "
                "ORDER BY user_id"
            ).fetchall()
        directory = []
        for row in rows:
            user_id = int(row["user_id"])
            roles = self.user_roles(user_id)
            department_roles = [
                role for role in roles if role["group"] != "Специальные статусы"
            ]
            history = self.personnel_history(user_id, limit=50)
            first_event = min(
                (float(item["created_at"]) for item in history),
                default=min(
                    (float(role["granted_at"]) for role in roles),
                    default=None,
                ),
            )
            directory.append({
                "user_id": user_id,
                "status": "active" if department_roles else ("former" if history else "inactive"),
                "departments": list(dict.fromkeys(role["group"] for role in department_roles)),
                "roles": department_roles,
                "joined_at": first_event,
            })
        return directory

    def department_personnel_report(
        self, department: str, since: float, limit: int = 20, offset: int = 0
    ) -> dict[str, Any]:
        """Return department-scoped personnel metrics and a paginated activity feed."""
        selected = next(
            ((name, roles) for name, roles in ROLE_GROUPS.items()
             if name.casefold() == department.casefold() and name != "Специальные статусы"),
            None,
        )
        if selected is None:
            return {"department": department, "members": [], "leaders": None,
                    "counts": {}, "activity": [], "total_activity": 0}
        department = selected[0]
        role_keys = [item[0] for item in selected[1]]
        placeholders = ",".join("?" for _ in role_keys)
        history_filter = (
            f"(new_role_key IN ({placeholders}) OR "
            + " OR ".join("old_role_keys LIKE ?" for _ in role_keys) + ")"
        )
        history_params: tuple[Any, ...] = tuple(role_keys) + tuple(f'%"{key}"%' for key in role_keys)
        with self._connect() as db:
            member_rows = db.execute(
                f"SELECT user_id,role_key FROM system_role_assignments WHERE role_key IN ({placeholders}) "
                "ORDER BY user_id,role_key", tuple(role_keys),
            ).fetchall()
            leader_row = db.execute(
                "SELECT head_user_id,deputy_user_id FROM department_leadership WHERE department=?",
                (department,),
            ).fetchone()
            count_rows = db.execute(
                "SELECT action,COUNT(*) AS total FROM department_personnel_history "
                f"WHERE created_at>=? AND {history_filter} GROUP BY action",
                (float(since), *history_params),
            ).fetchall()
            total_row = db.execute(
                "SELECT COUNT(*) AS total FROM department_personnel_history "
                f"WHERE {history_filter}", history_params,
            ).fetchone()
            activity_rows = db.execute(
                "SELECT id,target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at "
                f"FROM department_personnel_history WHERE {history_filter} "
                "ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
                (*history_params, max(1, min(int(limit), 50)), max(0, int(offset))),
            ).fetchall()
        members = [{"user_id": int(row["user_id"]), "role_key": str(row["role_key"])}
                   for row in member_rows]
        counts = {str(row["action"]): int(row["total"]) for row in count_rows}
        activity = []
        for row in activity_rows:
            item = dict(row)
            try:
                item["old_role_keys"] = json.loads(item["old_role_keys"] or "[]")
            except (TypeError, ValueError):
                item["old_role_keys"] = []
            activity.append(item)
        return {
            "department": department,
            "members": members,
            "leaders": dict(leader_row) if leader_row else {"head_user_id": None, "deputy_user_id": None},
            "counts": counts,
            "activity": activity,
            "total_activity": int(total_row["total"] if total_row else 0),
        }

    def personnel_history(self, user_id: int, limit: int = 15) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT id,target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at "
                "FROM department_personnel_history WHERE target_user_id=? "
                "ORDER BY created_at DESC,id DESC LIMIT ?",
                (user_id, max(1, min(int(limit), 50))),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["old_role_keys"] = json.loads(item["old_role_keys"] or "[]")
            except (TypeError, ValueError):
                item["old_role_keys"] = []
            result.append(item)
        return result

    def create_work_item(
        self, area: str, kind: str, title: str, details: str, actor_id: int
    ) -> int:
        stamp = time.time()
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO department_work_items("
                "area,kind,title,details,status,created_by,assigned_to,updated_by,created_at,updated_at"
                ") VALUES(?,?,?,?, 'open', ?, NULL, ?, ?, ?) RETURNING id",
                (area, kind, title.strip()[:120], details.strip()[:2000],
                 actor_id, actor_id, stamp, stamp),
            )
            row = cursor.fetchone()
        return int(row["id"])

    def list_work_items(
        self, area: str, status: str | None = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        with self._connect() as db:
            if status:
                rows = db.execute(
                    "SELECT * FROM department_work_items WHERE area=? AND status=? "
                    "ORDER BY updated_at DESC,id DESC LIMIT ?",
                    (area, status, max(1, min(int(limit), 50))),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM department_work_items WHERE area=? "
                    "ORDER BY updated_at DESC,id DESC LIMIT ?",
                    (area, max(1, min(int(limit), 50))),
                ).fetchall()
        return [dict(row) for row in rows]

    def get_work_item(self, item_id: int) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM department_work_items WHERE id=?", (item_id,)
            ).fetchone()
        return dict(row) if row else None

    def update_work_item(
        self, item_id: int, actor_id: int, status: str | None = None,
        assigned_to: int | None = None, set_assignee: bool = False,
    ) -> bool:
        allowed = {"open", "in_progress", "blocked", "done"}
        if status is not None and status not in allowed:
            return False
        item = self.get_work_item(item_id)
        if item is None:
            return False
        new_status = status if status is not None else item["status"]
        new_assignee = assigned_to if set_assignee else item["assigned_to"]
        with self._connect() as db:
            cursor = db.execute(
                "UPDATE department_work_items SET status=?,assigned_to=?,updated_by=?,updated_at=? "
                "WHERE id=?",
                (new_status, new_assignee, actor_id, time.time(), item_id),
            )
        return cursor.rowcount > 0

    def work_item_stats(self, area: str) -> dict[str, int]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT status,COUNT(*) AS total FROM department_work_items "
                "WHERE area=? GROUP BY status", (area,)
            ).fetchall()
        result = {"open": 0, "in_progress": 0, "blocked": 0, "done": 0}
        for row in rows:
            if row["status"] in result:
                result[str(row["status"])] = int(row["total"])
        result["total"] = sum(result.values())
        return result

    def assignment_count(self) -> int:
        with self._connect() as db:
            row = db.execute(
                "SELECT COUNT(*) AS assignment_count FROM system_role_assignments"
            ).fetchone()
        return int(row["assignment_count"])
