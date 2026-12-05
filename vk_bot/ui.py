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
