""""Consistent premium Russian message formatting for ZENTRIX VK responses."""

from __future__ import annotations

import json


BRAND = "ZENTRIX"

# Canonical visual vocabulary from docs/ZENTRIX_COPY_LIBRARY.md.
SUCCESS_MARK = "✦"
NEUTRAL_MARK = "◈"
WARNING_MARK = "▴"
ERROR_MARK = "✕"
BRANDED_PREFIXES = (
    "✦ ", "◈ ", "❖ ", "▴ ", "◆ ", "▪ ", "✕ ", "⊗ ",
    # Legacy prefixes remain recognized to avoid wrapping old saved messages.
    "✓ ZENTRIX ·", "⚠ ZENTRIX ·", "⛔ ZENTRIX ·",
)


def card(title: str, body: str, footer: str | None = None, icon: str = NEUTRAL_MARK) -> str:
    """Build a compact, readable VK message card."""
    parts = [f"{icon} {BRAND} · {title}", "", body.strip()]
    if footer:
        parts.extend(["", footer.strip()])
    return "\n".join(parts)


def success(title: str, body: str, footer: str | None = None) -> str:
    return card(title, body, footer, SUCCESS_MARK)


def warning(title: str, body: str, footer: str | None = None) -> str:
    return card(title, body, footer, WARNING_MARK)


def error(title: str, body: str, footer: str | None = None) -> str:
    return card(title, body, footer, ERROR_MARK)


def section(title: str, lines: list[str], footer: str | None = None) -> str:
    return card(title, "\n".join(lines) if lines else "Нет данных для отображения.", footer)


def _legacy_message_title(body: str) -> tuple[str, str, str]:
    """Infer a concise domain-specific title and status from legacy command output."""
    first = body.splitlines()[0].strip()
    lowered = body.casefold()

    if body.startswith(("⛔", "❌", "✕")) or any(
        phrase in lowered
        for phrase in ("недостаточно прав", "не удалось", "доступ закрыт", "операция отменена", "не найден")
    ):
        mark = ERROR_MARK
        status = "Проверка не пройдена"
    elif body.startswith(("⚠", "❗", "▴", "◆")) or any(
        phrase in lowered for phrase in ("требует внимания", "проверьте", "остановил серию")
    ):
        mark = WARNING_MARK
        status = "Требуется внимание"
    elif body.startswith(("✅", "✓", "⭐", "✦")) or any(
        phrase in lowered for phrase in ("смена завершена", "назначен в подразделение", "добавлен в отдел")
    ):
        mark = SUCCESS_MARK
        status = "Операция выполнена"
    else:
        mark = NEUTRAL_MARK
        status = "Информация"

    categories = (
        (("тикет", "обращени", "поддержк"), "Поддержка"),
        (("модерац", "предупрежден", "блокиров", "бан", "мут", "нарушител"), "Модерация"),
        (("недостаточно прав", "роль", "полномоч", "доступ", "администратор"), "Управление доступом"),
        (("подразделен", "отдел", "сотрудник", "смен"), "Команда ZENTRIX"),
        (("antiraid", "antinuke", "automod", "антиспам", "защит"), "Центр безопасности"),
        (("уведомлен", "оповещен"), "Уведомления"),
        (("статист", "активност", "рейтинг"), "Аналитика"),
        (("профиль", "баланс", "кошелек"), "Личный кабинет"),
        (("настройк", "конфигурац", "префикс", "правила беседы"), "Настройки беседы"),
        (("диагност", "система", "сервис", "ping", "версия"), "Состояние системы"),
        (("розыгрыш", "промокод", "vip", "подписк"), "Привилегии и события"),
        (("регистрац", "заявк", "кандидат"), "Регистрация и набор"),
    )
    category = next((label for terms, label in categories if any(term in lowered for term in terms)), "ZENTRIX")

    # Remove obsolete leading emoji so the branded status marker is not duplicated.
    cleaned = body
    for prefix in ("⛔ ", "❌ ", "✕ ", "⚠️ ", "⚠ ", "❗ ", "▴ ", "◆ ", "✅ ", "✓ ", "⭐ ", "✦ ", "◈ ", "🛡 ", "📋 ", "📨 ", "✉️ ", "🚪 ", "👥 ", "📈 ", "📊 ", "🏆 ", "🌙 ", "🟢 "):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix):]
            break
    if any(phrase in lowered for phrase in ("добавлено в тикет", "создан тикет", "обращение зарегистрировано", "передано поддержке")):
        mark = SUCCESS_MARK
    title = category if category != "ZENTRIX" else status
    return mark, title, cleaned


def response(message: str) -> str:
    """Render legacy command output in the ZENTRIX visual system without generic wrappers."""
    body = message.strip()
    if not body:
        return ""
    first_line = body.splitlines()[0]
    if first_line.startswith(BRANDED_PREFIXES):
        return body

    mark, title, cleaned = _legacy_message_title(body)
    return card(title, cleaned, icon=mark)


# Persistent navigation keyboard for private messages.
# VK text buttons send their visible label as a regular message, resolved by menu_command().
_MENU_ROWS = (
    (("📋 Команды", "help", "primary"), ("🛡 Модерация", "help 2", "secondary")),
    (("📊 Статистика", "stats", "secondary"), ("👤 Профиль", "profile", "secondary")),
)


_MENU_COMMAND_ALIASES = {}


def main_keyboard() -> dict:
    """Return the compact four-button persistent keyboard for private messages."""
    return {
        "one_time": False,
        "buttons": [
            [
                {
                    "action": {"type": "text", "label": label, "payload": json.dumps({"command": command})},
                    "color": color,
                }
                for label, command, color in row
            ]
            for row in _MENU_ROWS
        ],
    }


def menu_command(text: str) -> tuple[str, list[str]] | None:
    """Resolve a visible keyboard label to its internal command."""
    normalized = " ".join(text.casefold().split())
    for label, result in _MENU_COMMAND_ALIASES.items():
        if normalized == " ".join(label.casefold().split()):
            return result
    for row in _MENU_ROWS:
        for label, command, _color in row:
            if normalized == " ".join(label.casefold().split()):
                parts = command.split()
                return parts[0], parts[1:]
    return None
