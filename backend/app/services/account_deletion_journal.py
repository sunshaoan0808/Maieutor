"""D4 independent fsynced deletion intent, durable across SQL snapshot restores.

Append-only records live in the persistent DATA volume, OUTSIDE PostgreSQL
dumps. They are immutable audit events with a limited allowlist of fields, no
usernames, email addresses, plaintext passwords or access tokens. Any corrupt
journal fails closed: it must never be ignored to resurrect an account.
"""
from __future__ import annotations

import json
import os
import re
import stat
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.utils.paths import get_data_dir
from app.utils.utc import to_utc_iso, utc_now_db

STAGES = frozenset({
    "intent", "disabled", "files_collected", "external_cleared",
    "sql_cleared", "files_cleared", "completed", "partial_failed",
})
ALLOWED_KEYS = frozenset({
    "deletion_id", "user_id", "account_created_at", "stage",
    "last_success_stage", "recorded_at", "attempts", "error_type",
    "file_paths", "next_retry_at",
})
_DIGEST_RE = re.compile(r"^[a-f0-9]{32}$")
_ERROR_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,79}$")


class DeletionJournalError(RuntimeError):
    """Journal unavailable or invalid; deletion and app startup must stop."""


def lock_fd(fd: int, *, shared: bool = False) -> None:
    """Cross-process lock; Windows readers also take an exclusive byte lock."""
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
    elif msvcrt is not None:
        # Always lock the same byte, even for an empty file. Windows permits
        # locking beyond EOF, so no sentinel may corrupt the JSONL journal.
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
    else:
        raise DeletionJournalError("cross-process file locking unavailable")


def unlock_fd(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
    elif msvcrt is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        raise DeletionJournalError("cross-process file locking unavailable")


def journal_path() -> Path:
    return get_data_dir() / "account_deletions.jsonl"


def _parent_directory() -> Path:
    return journal_path().parent


def _fsync_parent_directory() -> None:
    if os.name == "nt":  # Windows cannot open/fsync directory handles this way.
        return
    fd = os.open(_parent_directory(), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _open_fd(*, create: bool):
    path = journal_path()
    if path.is_symlink() or path.parent.is_symlink():
        raise DeletionJournalError("deletion journal symlink is forbidden")
    if create:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not create and not path.exists():
        return None
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | (os.O_CREAT if create else 0)
    fd = os.open(path, flags, 0o600)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise DeletionJournalError("deletion journal is not a regular file")
    if os.name != "nt" and stat.S_IMODE(os.fstat(fd).st_mode) & 0o077:
        os.close(fd)
        raise DeletionJournalError("deletion journal must not be group/world readable")
    return fd


def _read_locked(fd: int) -> list[dict[str, Any]]:
    os.lseek(fd, 0, os.SEEK_SET)
    with os.fdopen(os.dup(fd), "r", encoding="utf-8") as file:
        raw_lines = file.readlines()
    records = []
    for index, line in enumerate(raw_lines, start=1):
        if not line.endswith("\n"):
            raise DeletionJournalError(f"truncated journal at line {index}")
        try:
            record = json.loads(line)
        except (ValueError, TypeError) as exc:
            raise DeletionJournalError(f"corrupt deletion journal line {index}") from exc
        _validate(record)
        records.append(record)
    return records


def _validate(record: Any):
    if not isinstance(record, dict) or set(record) - ALLOWED_KEYS:
        raise DeletionJournalError("unknown or malformed deletion journal fields")
    for name in ("deletion_id", "user_id", "account_created_at", "stage", "recorded_at"):
        if not record.get(name):
            raise DeletionJournalError(f"journal missing {name}")
    if not _DIGEST_RE.fullmatch(str(record["deletion_id"])):
        raise DeletionJournalError("invalid deletion id")
    if not isinstance(record["user_id"], int) or record["user_id"] < 1:
        raise DeletionJournalError("invalid deletion account id")
    if record["stage"] not in STAGES:
        raise DeletionJournalError("invalid deletion journal stage")
    paths = record.get("file_paths", [])
    if not isinstance(paths, list):
        raise DeletionJournalError("invalid material path inventory")
    if len(paths) > 100000:
        raise DeletionJournalError("material path inventory too large")
    for value in paths:
        if not isinstance(value, str) or not value or value.startswith(("/", "\\")):
            raise DeletionJournalError("invalid material path")
        parts = Path(value).parts
        if any(part in {".", ".."} for part in parts) or "\x00" in value:
            raise DeletionJournalError("unsafe material path")


def append_stage(record: dict[str, Any]) -> None:
    """Append a complete checkpoint; fsync both file and its directory."""
    item = dict(record)
    item["recorded_at"] = to_utc_iso(utc_now_db())
    _validate(item)
    blob = (json.dumps(item, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8")
    fd = _open_fd(create=True)
    try:
        lock_fd(fd)
        try:
            events = _read_locked(fd)
            prior = [e for e in events if e["deletion_id"] == item["deletion_id"]]
            if prior and (
                prior[-1]["user_id"] != item["user_id"]
                or prior[-1]["account_created_at"] != item["account_created_at"]
            ):
                raise DeletionJournalError("deletion journal identity mismatch")
            if not prior and item["stage"] != "intent":
                raise DeletionJournalError("deletion journal must start with durable intent")
            os.lseek(fd, 0, os.SEEK_END)
            os.write(fd, blob)
            os.fsync(fd)
        finally:
            unlock_fd(fd)
    finally:
        os.close(fd)
    _fsync_parent_directory()


def read_latest() -> dict[str, dict[str, Any]]:
    fd = _open_fd(create=False)
    if fd is None:
        return {}
    try:
        lock_fd(fd, shared=True)
        try:
            records = _read_locked(fd)
        finally:
            unlock_fd(fd)
    finally:
        os.close(fd)
    latest: dict[str, dict[str, Any]] = {}
    for item in records:
        previous = latest.get(item["deletion_id"])
        if previous and (previous["user_id"], previous["account_created_at"]) != (
            item["user_id"], item["account_created_at"]
        ):
            raise DeletionJournalError("deletion account identity changed")
        latest[item["deletion_id"]] = item
    return latest


def account_identity(user: User) -> str:
    if user.created_at is None:
        raise DeletionJournalError("account creation timestamp missing")
    return to_utc_iso(user.created_at)


async def assert_no_restored_accounts(db: AsyncSession) -> None:
    """Block app startup after an old DB restore until replay is completed."""
    entries = read_latest()
    if not entries:
        return
    for item in entries.values():
        user = await db.get(User, item["user_id"])
        if user and account_identity(user) == item["account_created_at"] and user.is_active:
            raise DeletionJournalError(
                "previously deleted user restored from SQL snapshot; run "
                "python -m app.cli.accounts reapply-deletions before startup"
            )
