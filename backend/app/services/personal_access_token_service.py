"""Hashed, scoped, revocable personal tokens for static-header MCP clients.

The raw secret is returned only once; no endpoint, audit log or export can reproduce it.
The service is flush-only: HTTP and MCP request boundaries own commits.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.personal_access_token import PersonalAccessToken
from app.models.user import User
from app.services.oauth_service import SUPPORTED_SCOPES, secret_hash
from app.utils.utc import to_utc_iso, utc_now_db

PERSONAL_TOKEN_PREFIX = "mxp_"
_ALLOWED_LIFETIMES = {30, 90, 0}
_LAST_USED_RESOLUTION = timedelta(minutes=1)


@dataclass(frozen=True)
class PersonalTokenGrant:
    user_id: int
    scopes: frozenset[str]


def token_view(row: PersonalAccessToken) -> dict:
    now = utc_now_db()
    return {
        "id": row.id, "name": row.name, "token_hint": row.token_hint,
        "scopes": row.scopes.split(),
        "created_at": to_utc_iso(row.created_at),
        "expires_at": to_utc_iso(row.expires_at) if row.expires_at else None,
        "last_used_at": to_utc_iso(row.last_used_at) if row.last_used_at else None,
        "revoked_at": to_utc_iso(row.revoked_at) if row.revoked_at else None,
        "status": "revoked" if row.revoked_at else "expired" if row.expires_at and row.expires_at <= now else "active",
    }


async def create_personal_token(
    db: AsyncSession, *, user_id: int, name: str,
    scopes: tuple[str, ...], lifetime_days: int,
) -> tuple[PersonalAccessToken, str]:
    if lifetime_days not in _ALLOWED_LIFETIMES:
        raise ValueError("Invalid personal token lifetime")
    clean_name = name.strip()
    if not 1 <= len(clean_name) <= 100:
        raise ValueError("Invalid personal token name")
    allowed = set(SUPPORTED_SCOPES)
    if not scopes or any(scope not in allowed for scope in scopes):
        raise ValueError("Invalid personal token scopes")
    selected = tuple(scope for scope in SUPPORTED_SCOPES if scope in set(scopes))
    now = utc_now_db()
    raw = PERSONAL_TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = PersonalAccessToken(
        user_id=user_id, token_hash=secret_hash(raw), token_hint=raw[:12],
        name=clean_name, scopes=" ".join(selected), created_at=now,
        expires_at=(now + timedelta(days=lifetime_days)) if lifetime_days else None,
    )
    db.add(row)
    await db.flush()
    return row, raw


async def list_personal_tokens(db: AsyncSession, *, user_id: int) -> list[dict]:
    rows = (await db.scalars(select(PersonalAccessToken).where(
        PersonalAccessToken.user_id == user_id,
    ).order_by(PersonalAccessToken.id.desc()).limit(100))).all()
    return [token_view(row) for row in rows]


async def revoke_personal_token(db: AsyncSession, *, user_id: int, token_id: int) -> bool:
    result = await db.execute(update(PersonalAccessToken).where(
        PersonalAccessToken.id == token_id,
        PersonalAccessToken.user_id == user_id,
        PersonalAccessToken.revoked_at.is_(None),
    ).values(revoked_at=utc_now_db()).execution_options(synchronize_session=False))
    return bool(result.rowcount)


async def authenticate_personal_token(db: AsyncSession, token: str) -> PersonalTokenGrant | None:
    if not token.startswith(PERSONAL_TOKEN_PREFIX) or len(token) > 200:
        return None
    found = (await db.execute(select(PersonalAccessToken, User).join(
        User, User.id == PersonalAccessToken.user_id,
    ).where(PersonalAccessToken.token_hash == secret_hash(token)))).first()
    if found is None:
        return None
    row, user = found
    now = utc_now_db()
    if row.revoked_at is not None or (row.expires_at is not None and row.expires_at <= now) or not user.is_active:
        return None
    if row.last_used_at is None or now - row.last_used_at >= _LAST_USED_RESOLUTION:
        await db.execute(update(PersonalAccessToken).where(
            PersonalAccessToken.id == row.id, PersonalAccessToken.revoked_at.is_(None),
        ).values(last_used_at=now).execution_options(synchronize_session=False))
    return PersonalTokenGrant(user_id=int(row.user_id), scopes=frozenset(row.scopes.split()))
