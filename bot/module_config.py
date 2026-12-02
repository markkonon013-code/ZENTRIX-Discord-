from bot.database import connect

DEFAULT_ENABLED = {"applications": True, "testing": True}

MODULES = {
    "applications": ("Заявки", "Приём и рассмотрение заявок"),
    "testing": ("Тестирование", "Назначение и прохождение тестов"),
    "moderation": ("Модерация", "Инструменты модерации"),
    "tickets": ("Тикеты", "Обращения к администрации"),
    "suggestions": ("Предложения", "Идеи и голосование"),
    "welcome": ("Приветствие", "Приветственные сообщения"),
    "autoroles": ("Автовыдача ролей", "Роли новым участникам"),
    "promotions": ("Повышения", "Запросы на назначение и выдачу должностей"),
    "reprimands": ("Выговоры", "Учёт и история дисциплинарных взысканий"),
    "staff_reports": ("Отчёты сотрудников", "Подача и просмотр рабочих отчётов"),
    "staff_leave": ("Отпуска", "Заявки на отпуск и отсутствие"),
    "staff_complaints": ("Жалобы на сотрудников", "Конфиденциальные обращения руководству"),
    "automod_pro": ("AutoMod Pro", "Фильтр приглашений, массовых упоминаний и повторяющегося спама"),
    "antiraid": ("AntiRaid", "Обнаружение подозрительных волн новых участников"),
    "antinuke": ("AntiNuke", "Уведомления об удалении каналов и ролей"),
    "notification_center": ("Центр уведомлений", "Единый канал системных уведомлений ZENTRIX"),
    "role_menu": ("Role Menu", "Самостоятельный выбор безопасных ролей через кнопки"),
    "ticket_pro": ("Ticket Pro", "Назначение ответственного сотрудника и экспорт транскриптов"),
    "staff_analytics": ("Staff Analytics", "Статистика активности персонала"),
    "server_analytics": ("Server Analytics", "Статистика участников и активности сервера"),
    "custom_commands": ("Custom Commands", "Пользовательские текстовые команды с безопасными ответами"),
    "backup_system": ("Backup System", "Резервные копии структуры сервера и экспорт JSON"),
}


def init_module_config():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS guild_modules (
                guild_id INTEGER NOT NULL,
                module_key TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_by INTEGER,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, module_key)
            )
        """)


def get_module_states(guild_id: int) -> dict[str, bool]:
    """Load every module state with one database connection and one query."""
    init_module_config()
    states = {key: DEFAULT_ENABLED.get(key, False) for key in MODULES}
    with connect() as db:
        rows = db.execute(
            "SELECT module_key, enabled FROM guild_modules WHERE guild_id=?",
            (guild_id,),
        ).fetchall()
    for row in rows:
        key = row["module_key"]
        if key in states:
            states[key] = bool(row["enabled"])
    return states


def module_enabled(guild_id: int | None, module_key: str) -> bool:
    if guild_id is None or module_key not in MODULES:
        return False
    return get_module_states(guild_id)[module_key]


def set_module_enabled(guild_id: int, module_key: str, enabled: bool, actor_id: int | None = None):
    if module_key not in MODULES:
        raise ValueError("Unknown module")
    init_module_config()
    with connect() as db:
        db.execute("""
            INSERT INTO guild_modules(guild_id, module_key, enabled, updated_by)
            VALUES(?,?,?,?)
            ON CONFLICT(guild_id, module_key) DO UPDATE SET
                enabled=excluded.enabled,
                updated_by=excluded.updated_by,
                updated_at=CURRENT_TIMESTAMP
        """, (guild_id, module_key, int(enabled), actor_id))
