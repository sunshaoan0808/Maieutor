"""Guard sensitive mutations on shared/locked demonstration accounts."""
from __future__ import annotations

from fastapi import HTTPException

from app.config import settings
from app.models.user import User


def is_locked_demo_account(user: User | None) -> bool:
    """Return True when the authenticated user is configured as a locked demo account."""
    if user is None:
        return False
    raw = str(getattr(settings, "LOCKED_DEMO_USERNAMES", "") or "")
    if not raw.strip():
        return False
    locked = {
        item.strip().casefold()
        for item in raw.split(",")
        if item.strip()
    }
    return str(getattr(user, "username", "") or "").strip().casefold() in locked


def ensure_not_locked_demo_account(user: User | None, action_label: str = "此敏感操作") -> None:
    """Block credential, account, or external-binding mutations on locked demo accounts."""
    if is_locked_demo_account(user):
        raise HTTPException(
            status_code=403,
            detail=f"演示账号已锁定{action_label}；如需自定义配置或管理账号，请注册个人账号使用。",
        )
