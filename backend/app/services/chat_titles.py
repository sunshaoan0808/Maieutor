"""Language-independent placeholder titles; never use UI translations as state."""
from __future__ import annotations

PLACEHOLDER_TITLES = frozenset({"", "新对话", "New chat"})


def is_placeholder_title(title: str | None) -> bool:
    return str(title or "").strip() in PLACEHOLDER_TITLES
