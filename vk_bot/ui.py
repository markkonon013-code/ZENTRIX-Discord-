"""Consistent Russian message formatting for ZENTRIX VK responses."""

from __future__ import annotations


BRAND = "ZENTRIX"


def card(title: str, body: str, footer: str | None = None, icon: str = "◆") -> str:
    """Build a compact, readable VK message card."""
    parts = [f"{icon} {BRAND} · {title}", "", body.strip()]
    if footer:
        parts.extend(["", footer.strip()])
    return "\n".join(parts)


def success(title: str, body: str, footer: str | None = None) -> str:
    return card(title, body, footer, "✓")


def warning(title: str, body: str, footer: str | None = None) -> str:
    return card(title, body, footer, "⚠")


def error(title: str, body: str, footer: str | None = None) -> str:
    return card(title, body, footer, "⛔")


def section(title: str, lines: list[str], footer: str | None = None) -> str:
    return card(title, "\n".join(lines) if lines else "Нет данных для отображения.", footer)


def response(message: str) -> str:
    """Apply the shared ZENTRIX layout to any command response exactly once."""
    body = message.strip()
    if not body:
        return ""
    first_line = body.splitlines()[0]
    if first_line.startswith(("◆ ZENTRIX ·", "✓ ZENTRIX ·", "⚠ ZENTRIX ·", "⛔ ZENTRIX ·")):
        return body

    lowered = body.casefold()
    if body.startswith(("⛔", "❌")) or any(
        phrase in lowered
        for phrase in ("недостаточно прав", "не удалось", "использование:", "укажите коррект", "нельзя ")
    ):
        return error("Проверка доступа или данных", body)
    if body.startswith(("⚠", "❗")):
        return warning("Требуется внимание", body)
    if body.startswith(("✅", "✓", "⭐")):
        return success("Операция обработана", body)
    return card("Ответ ZENTRIX", body)
