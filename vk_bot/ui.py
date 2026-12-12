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


def response(message: str) -> str:
    """Apply the shared ZENTRIX layout to legacy command text exactly once.

    Messages that already use the approved visual markers are returned unchanged.
    """
    body = message.strip()
    if not body:
        return ""
    first_line = body.splitlines()[0]
    if first_line.startswith(BRANDED_PREFIXES):
        return body

    lowered = body.casefold()
    if body.startswith(("⛔", "❌", "✕")) or any(
        phrase in lowered
        for phrase in ("недостаточно прав", "не удалось", "использование:", "укажите коррект", "нельзя ")
    ):
        return error("Проверка доступа или данных", body)
    if body.startswith(("⚠", "❗", "▴", "◆")):
        return warning("Требуется внимание", body)
    if body.startswith(("✅", "✓", "⭐", "✦")):
        return success("Операция обработана", body)
    return card("Ответ ZENTRIX", body)


# Persistent game/navigation keyboard. VK group keyboards allow at most 10 rows.
# VK text buttons send their visible label as a regular message, which is resolved
# by menu_command() below.
_MENU_ROWS = (
    (("👤 Профиль", "game", "primary"), ("💰 Баланс", "balance", "secondary")),
    (("📋 Меню", "help", "secondary"), ("❓ Помощь", "help", "secondary")),
)



_MENU_COMMAND_ALIASES = {
    "🏦 Банк": ("bank", []),
    "₿ Биткоин": ("btc", []),
    "🏙️ Город": ("city", []),
    "✈️ Путешествия": ("travel", []),
    "🧑 Персонаж": ("character", []),
    "🛍 Магазин вещей": ("shop", []),
    "🎮 Игры": ("minigames", []),
    "🧰 Работа": ("work", []),
    "🛢 Нефтевышки": ("oil", []),
    "🛒 Купить вышку": ("oil", ["buy"]),
    "⬆️ Улучшить вышку": ("oil", ["upgrade"]),
    "🚗 Гараж": ("garage", []),
    "🚘 Автосалон": ("cars", []),
    "🚙 Купить S1": ("car", ["buy", "sedan"]),
    "🚙 Купить X5": ("car", ["buy", "suv"]),
    "🚙 Купить GT": ("car", ["buy", "sport"]),
    "🏢 Бизнес": ("business", []),
    "🛍 Купить кофейню": ("business", ["buy", "cafe"]),
    "🏪 Купить маркет": ("business", ["buy", "store"]),
    "🏭 Купить завод": ("business", ["buy", "factory"]),
    "⬆️ Улучшить бизнес": ("business", ["upgrade"]),
    "🏆 Топ игроков": ("topmoney", []),
    "📊 Мои предприятия": ("business", []),
    "💎 Донат": ("vip", []),
    "🛡 Модерация": ("help", ["2"]),
    "🎮 Игровой мир": ("game", []),
}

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
