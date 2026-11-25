"""Account administration fallback for self-hosted sites without SMTP.

Examples:
  python -m app.cli.accounts promote operator
  python -m app.cli.accounts reset-link operator
  python -m app.cli.accounts set-registration invite
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
from urllib.parse import quote

from sqlalchemy import select, update
from starlette.concurrency import run_in_threadpool

from app.auth import hash_password
from app.config import settings
from app.database import async_session_maker
from app.models.account import AccountToken
from app.models.user import User
from app.services.account_service import (
    account_event, active_admin_count, find_user, lock_account_writes,
    new_reset_token, registration_mode, set_registration_mode, validate_new_password,
)
from app.utils.utc import utc_now_db


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Maieutor account administration (U1)")
    subs = p.add_subparsers(dest="command", required=True)
    subs.add_parser("list")
    for name in ("promote", "demote", "reset-link", "set-password"):
        subs.add_parser(name).add_argument("username")
    subs.add_parser("set-registration").add_argument("mode", choices=("open", "invite", "closed"))
    subs.add_parser("delete").add_argument("username")
    subs.choices["delete"].add_argument("--yes", action="store_true", required=True)
    subs.add_parser("reapply-deletions")
    subs.add_parser("list-deletions")
    subs.add_parser("retry-deletion").add_argument("deletion_id")
    return p


async def run(args: argparse.Namespace, password: str | None = None) -> str:
    if args.command in {"delete", "reapply-deletions", "retry-deletion", "list-deletions"}:
        from app.services.account_deletion import (
            pending_deletions, reapply_deletions, resume_deletion, start_deletion,
        )
        from app.services.account_deletion_journal import read_latest
        if args.command == "list-deletions":
            entries = read_latest().values()
            return "\n".join(
                f"{e['deletion_id']} user_id={e['user_id']} stage={e['stage']} attempts={e.get('attempts', 0)}"
                for e in entries
            ) or "No deletion jobs."
        if args.command == "reapply-deletions":
            results = await reapply_deletions(factory=async_session_maker)
            return "\n".join(str(item) for item in results) or "No deletions to replay."
        if args.command == "retry-deletion":
            result = await resume_deletion(args.deletion_id, factory=async_session_maker)
            return str(result)
        if not getattr(args, "yes", False):
            raise ValueError("Account deletion requires --yes.")
        async with async_session_maker() as db:
            user = await find_user(db, args.username)
            if not user:
                raise ValueError("No matching username")
            user_id = int(user.id)
            await db.rollback()
        intent = await start_deletion(user_id, factory=async_session_maker)
        result = await resume_deletion(intent["deletion_id"], factory=async_session_maker)
        return str(result)
    async with async_session_maker() as db:
        async with db.begin():
            if args.command == "list":
                users = (await db.scalars(select(User).order_by(User.id))).all()
                return "\n".join(
                    f"{u.id}\t{u.username}\t{u.email}\tadmin={bool(u.is_admin)}\t"
                    f"active={bool(u.is_active)}\tlast_login={u.last_login_at or 'never'}"
                    for u in users
                )
            await lock_account_writes(db)
            if args.command == "set-registration":
                old, _ = await registration_mode(db)
                await set_registration_mode(db, args.mode, None)
                await account_event(db, "registration_mode_changed",
                                    detail={"via": "cli", "old": old, "new": args.mode})
                return f"Registration mode: {args.mode}"
            user = await find_user(db, args.username)
            if not user:
                raise ValueError("No matching username")
            if args.command in ("promote", "demote"):
                new_value = args.command == "promote"
                if user.is_admin != new_value:
                    if not new_value and user.is_active and await active_admin_count(db) <= 1:
                        raise ValueError("Cannot demote the last active administrator")
                    user.is_admin = new_value
                    await account_event(
                        db, "admin_granted" if new_value else "admin_revoked",
                        target_id=int(user.id), detail={"via": "cli"})
                return f"{user.username}: admin={bool(user.is_admin)}"
            if args.command == "reset-link":
                token, expires = await new_reset_token(db, user)
                await account_event(db, "reset_link_created", target_id=int(user.id),
                                    detail={"via": "cli"})
                url = "/reset-password?token=" + quote(token, safe="")
                if settings.PUBLIC_BASE_URL:
                    url = settings.PUBLIC_BASE_URL.rstrip("/") + url
                return f"One-time password reset link (expires {expires}):\n{url}"
            if args.command == "set-password":
                if password is None:
                    raise ValueError("Password must be entered interactively")
                validate_new_password(password, user.username)
                user.hashed_password = await run_in_threadpool(hash_password, password)
                user.password_changed_at = utc_now_db()
                user.token_version = int(user.token_version or 0) + 1
                user.failed_login_count = 0
                user.login_failed_window_started_at = None
                user.login_locked_until = None
                await db.execute(update(AccountToken).where(
                    AccountToken.user_id == user.id,
                    AccountToken.purpose == "password_reset",
                    AccountToken.used_at.is_(None),
                ).values(used_at=utc_now_db()))
                await account_event(db, "password_reset", target_id=int(user.id),
                                    detail={"via": "cli"})
                return f"Password changed for {user.username}; old sessions revoked."
            raise ValueError("Unsupported command")


def main() -> None:
    args = parser().parse_args()
    password = None
    if args.command == "set-password":
        password = getpass.getpass("New password: ")
        if password != getpass.getpass("Confirm new password: "):
            raise SystemExit("Passwords do not match")
    try:
        print(asyncio.run(run(args, password=password)))
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
