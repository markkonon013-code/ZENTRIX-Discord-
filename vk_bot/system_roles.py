from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from vk_bot.database import connect_database, resolve_database_settings
from vk_bot.service_chats import owner_ids

# 56 predefined global roles. These are separate from per-chat priority roles.
ROLE_GROUPS: dict[str, list[tuple[str, str, str, tuple[str, ...]]]] = {
    "Руководство проекта": [
        ("developer", "Разработчик", "Полный технический доступ ко всем модулям ZENTRIX.", ("*",)),
        ("system_director", "Директор системы", "Общее руководство проектом и системными подразделениями.", ("system.manage", "system_roles.manage", "moderation.manage", "support.manage", "economy.manage", "analytics.view", "settings.manage")),
        ("system_admin", "Системный администратор", "Управление системными ролями, настройками и доступами.", ("system_roles.manage", "moderation.manage", "support.manage", "economy.manage", "analytics.view", "settings.manage")),
        ("deputy_admin", "Заместитель администратора", "Помощь системной администрации и контроль исполнения.", ("moderation.manage", "support.manage", "analytics.view", "settings.view")),
        ("operations_manager", "Операционный менеджер", "Координация ежедневной работы проекта.", ("support.manage", "moderation.review", "analytics.view")),
        ("project_manager", "Менеджер проекта", "Планирование задач и контроль модулей проекта.", ("system.view", "analytics.view", "support.view")),
        ("technical_director", "Технический директор", "Контроль технической инфраструктуры и релизов.", ("system.view", "technical.manage", "analytics.view")),
        ("security_director", "Руководитель безопасности", "Контроль защиты, аудита и инцидентов.", ("security.manage", "audit.view", "moderation.review")),
    ],
    "Модерация": [
        ("chief_moderator", "Главный модератор", "Руководство командой модерации.", ("moderation.manage", "moderation.review", "audit.view")),
        ("senior_moderator", "Старший модератор", "Разбор сложных нарушений и контроль модераторов.", ("moderation.manage", "moderation.review")),
        ("moderator", "Модератор", "Обработка нарушений и обращений по правилам.", ("moderation.review",)),
        ("junior_moderator", "Младший модератор", "Начальный уровень команды модерации.", ("moderation.review",)),
        ("chat_moderator", "Модератор бесед", "Контроль порядка в подключённых беседах.", ("moderation.review",)),
        ("anti_spam_moderator", "Модератор антиспама", "Разбор срабатываний фильтров и спама.", ("moderation.review", "automod.review")),
        ("appeals_moderator", "Модератор апелляций", "Рассмотрение жалоб на решения модерации.", ("appeals.review", "moderation.review")),
        ("moderator_trainee", "Стажёр модерации", "Обучение без расширенных полномочий.", ("moderation.read",)),
    ],
    "Поддержка": [
        ("support_lead", "Руководитель поддержки", "Распределение обращений и контроль качества ответов.", ("support.manage", "support.reply", "support.view")),
        ("senior_support", "Старший специалист поддержки", "Обработка сложных обращений и помощь команде.", ("support.reply", "support.view")),
        ("support_agent", "Агент поддержки", "Ответы на обращения пользователей.", ("support.reply", "support.view")),
        ("junior_support", "Младший специалист поддержки", "Обработка стандартных обращений.", ("support.reply",)),
        ("ticket_manager", "Менеджер заявок", "Назначение, изменение статусов и закрытие заявок.", ("support.manage",)),
        ("complaints_manager", "Менеджер жалоб", "Проверка жалоб и передача их ответственным.", ("complaints.manage", "support.view")),
        ("user_relations", "Специалист по работе с пользователями", "Помощь пользователям и сопровождение запросов.", ("support.reply", "users.view")),
        ("knowledge_manager", "Менеджер базы знаний", "Поддержка инструкций и справочных материалов.", ("knowledge.manage",)),
    ],
    "Технический отдел": [
        ("lead_developer", "Ведущий разработчик", "Координация разработки и проверка изменений.", ("technical.manage", "system.view")),
        ("backend_developer", "Backend-разработчик", "Разработка серверной логики.", ("technical.read",)),
        ("api_engineer", "Инженер API", "Сопровождение интеграций и API.", ("technical.read",)),
        ("database_admin", "Администратор базы данных", "Обслуживание и контроль хранилища данных.", ("database.manage",)),
        ("devops_engineer", "DevOps-инженер", "Сопровождение сборок и развёртывания.", ("deployment.manage", "system.view")),
        ("infrastructure_admin", "Администратор инфраструктуры", "Мониторинг состояния инфраструктуры.", ("infrastructure.manage", "system.view")),
        ("qa_engineer", "Инженер тестирования", "Проверка качества и регрессионные тесты.", ("quality.manage", "system.view")),
        ("release_manager", "Менеджер релизов", "Подготовка и контроль выпусков.", ("release.manage", "system.view")),
    ],
    "Сообщество": [
        ("community_manager", "Менеджер сообщества", "Развитие сообщества и обратная связь.", ("community.manage", "analytics.view")),
        ("chat_manager", "Менеджер бесед", "Сопровождение подключённых бесед и их настроек.", ("chat.manage", "analytics.view")),
        ("event_manager", "Менеджер мероприятий", "Организация событий сообщества.", ("events.manage",)),
        ("content_manager", "Контент-менеджер", "Подготовка информационных материалов.", ("content.manage",)),
        ("news_editor", "Редактор новостей", "Публикация и проверка новостей проекта.", ("news.publish",)),
        ("partner_manager", "Менеджер партнёрств", "Работа с партнёрами проекта.", ("partners.manage",)),
        ("ambassador", "Представитель проекта", "Представление проекта и помощь новым участникам.", ("community.read",)),
        ("vip_manager", "Менеджер VIP-программы", "Сопровождение VIP-статусов.", ("vip.manage", "users.view")),
    ],
    "Контроль бесед": [
        ("chat_control_lead", "Руководитель отдела контроля бесед", "Руководство проверками, подключениями и качеством обслуживания бесед.", ("chat_review.view", "chat_review.check", "chat_review.activate", "chat_review.suspend", "chat_review.manage")),
        ("chat_control_deputy", "Заместитель руководителя отдела", "Координация сотрудников и контроль сложных проверок.", ("chat_review.view", "chat_review.check", "chat_review.activate", "chat_review.suspend")),
        ("senior_activation_agent", "Старший агент активации", "Проверка прав бота и подтверждение корректного подключения.", ("chat_review.view", "chat_review.check", "chat_review.activate")),
        ("activation_agent", "Агент активации", "Первичная проверка новых подключений и помощь администраторам.", ("chat_review.view", "chat_review.check", "chat_review.activate")),
        ("junior_activation_agent", "Младший агент активации", "Обработка типовых заявок под контролем старших сотрудников.", ("chat_review.view", "chat_review.check")),
        ("conversation_inspector", "Инспектор бесед", "Проверка настроек, доступных прав и соответствия правилам проекта.", ("chat_review.view", "chat_review.check")),
        ("connection_support", "Специалист по проблемным подключениям", "Диагностика случаев, когда бот не отвечает или не имеет нужных прав.", ("chat_review.view", "chat_review.check")),
        ("chat_control_trainee", "Стажёр отдела контроля бесед", "Обучение и просмотр очереди без права изменять статус беседы.", ("chat_review.view",)),
    ],
    "Специальные статусы": [
        ("vip_user", "VIP-пользователь", "Расширенный пользовательский статус без прав модерации.", ("vip.features",)),
        ("premium_user", "Премиум-пользователь", "Дополнительные пользовательские возможности.", ("premium.features",)),
        ("verified_user", "Подтверждённый пользователь", "Профиль пользователя прошёл проверку.", ("profile.verified",)),
        ("beta_tester", "Бета-тестировщик", "Участие в тестировании новых функций.", ("beta.access",)),
        ("trusted_user", "Доверенный пользователь", "Отметка доверия со стороны команды проекта.", ("profile.trusted",)),
        ("auditor", "Аудитор", "Просмотр журналов и проверка действий команды.", ("audit.view", "analytics.view")),
        ("analyst", "Аналитик", "Просмотр статистики и отчётов.", ("analytics.view",)),
        ("observer", "Наблюдатель", "Ограниченный просмотр открытой информации проекта.", ("system.view",)),
    ],
}

ROLE_DEFINITIONS: dict[str, dict[str, Any]] = {
    key: {"key": key, "name": name, "group": group, "description": description, "permissions": permissions}
    for group, roles in ROLE_GROUPS.items()
    for key, name, description, permissions in roles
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

    def assignment_count(self) -> int:
        with self._connect() as db:
            row = db.execute(
                "SELECT COUNT(*) AS assignment_count FROM system_role_assignments"
            ).fetchone()
        return int(row["assignment_count"])
