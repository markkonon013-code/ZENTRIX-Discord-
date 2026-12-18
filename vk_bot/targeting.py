from __future__ import annotations

import re
import shlex

# Argument positions are zero-based within the parsed command arguments.
# These are commands whose argument is a VK user ID, not a ticket/appeal ID.
_TARGET_ARGUMENTS = {
    "demoteall": 0,
    "setcurator": 0,
    "delcurator": 0,
    "givevip": 0,
    "notify": 0,
    "givemoney": 0,
    "giverubles": 0,
    "kick": 0,
    "ban": 0,
    "unban": 0,
    "warn": 0,
    "warnings": 0,
    "clearwarn": 0,
    "setnick": 0,
    "delnick": 0,
    "roles": 0,
    "who": 0,
    "gblacklist": 1,
}


def target_argument_index(command: str, args: list[str]) -> int | None:
    """Return the argument position containing a target user for supported commands."""
    command = command.casefold()
    if command == "role":
        return 1 if args and args[0].casefold() in {"set", "remove", "назначить", "снять"} else None
    if command == "sysrole":
        return 1 if args and args[0].casefold() in {"grant", "revoke", "выдать", "снять"} else None
    return _TARGET_ARGUMENTS.get(command)


def parse_target_reference(value: str) -> tuple[str, str] | None:
    """Parse numeric IDs, VK mention markup, and @screen_name references."""
    token = value.strip()
    patterns = (
        (r"^(?:@)?id(\d+)$", "id"),
        (r"^\[id(\d+)\|[^\]]*\]$", "id"),
        (r"^(\d+)$", "id"),
        (r"^@([A-Za-z0-9_.]+)$", "screen_name"),
        (r"^(?:https?://)?(?:www\.)?vk\.com/id(\d+)/?$", "id"),
        (r"^(?:https?://)?(?:www\.)?vk\.com/([A-Za-z0-9_.]+)/?$", "screen_name"),
    )
    for pattern, kind in patterns:
        match = re.fullmatch(pattern, token, flags=re.IGNORECASE)
        if match:
            return kind, match.group(1)
    return None


def rebuild_command(command: str, args: list[str], prefix: str = "/") -> str:
    """Rebuild a command safely while preserving argument boundaries."""
    safe_parts = [
        value if re.fullmatch(r"[\w@./:-]+", value, flags=re.UNICODE) else shlex.quote(value)
        for value in args
    ]
    suffix = " ".join(safe_parts)
    return f"{prefix}{command}" + (f" {suffix}" if suffix else "")
