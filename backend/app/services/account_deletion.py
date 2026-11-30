"""U3 D4 durable, fail-closed account erasure across SQL, vectors and files.

Only an explicit API confirmation or administrator CLI may start a new intent.
The startup/CLI runner may replay a previous, fsynced deletion intent, never
silently create one. Every external and local step is idempotent. A partially
failed step is NOT reported as successfully deleted.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, func, inspect, or_, select, update

from app.database import Base, async_session_maker
from app.models.account import AccountEvent, InviteCode
from app.models.material import Material
from app.models.user import User
from app.services.account_data_graph import (
    NOTE_LINK_PARENT_TABLES, OwnershipError, audit_ownership, audit_schema, classification_map,
    owner_predicate, ownership_counts,
)
from app.services.account_deletion_journal import (
    DeletionJournalError, account_identity, append_stage, lock_fd, read_latest, unlock_fd,
)
from app.services.account_projection_cleanup import (
    clear_user_projections, verify_user_projections_empty,
)
from app.services.account_service import active_admin_count, lock_account_writes
from app.services.background_runner import BackgroundTaskRunner
from app.utils.paths import from_repo_relative, get_data_dir, get_uploads_dir
from app.utils.utc import utc_now_db

logger = logging.getLogger(__name__)
account_deletion_runner = BackgroundTaskRunner("account-deletion", max_concurrency=1)
STAGE_INDEX = {
    "intent": 0, "disabled": 1, "files_collected": 2,
    "external_cleared": 3, "sql_cleared": 4,
    "files_cleared": 5, "completed": 6,
}


def _checkpoint(item: dict[str, Any], stage: str, **extra) -> dict:
    updated = {**item, **extra, "stage": stage}
    if stage != "partial_failed":
        updated["last_success_stage"] = stage
        updated["error_type"] = None
        updated["next_retry_at"] = None
    append_stage(updated)
    return read_latest()[updated["deletion_id"]]


def _success_stage(item: dict) -> str:
    if item["stage"] == "partial_failed":
        return item.get("last_success_stage") or "intent"
    return item["stage"]


@asynccontextmanager
async def _per_user_lock(user_id: int):
    # A cross-process lock prevents CLI replay and multiple workers from
    # deleting the same SQL / filesystem resources concurrently.
    folder = get_data_dir() / "deletion_locks"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / f"{int(user_id)}.lock"
    if path.is_symlink():
        raise DeletionJournalError("deletion lock path is a symlink")
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        await asyncio.to_thread(lock_fd, fd)
        try:
            yield
        finally:
            await asyncio.to_thread(unlock_fd, fd)
    finally:
        os.close(fd)


def _material_relpath(raw: str) -> str:
    root = get_uploads_dir().resolve()
    supplied = Path(raw)
    if supplied.is_absolute():
        source = from_repo_relative(raw)
    elif supplied.parts[:2] == ("data", "uploads"):
        source = root.joinpath(*supplied.parts[2:])
    elif supplied.parts[:1] == ("uploads",):
        source = root.joinpath(*supplied.parts[1:])
    else:
        source = root / supplied
    resolved = source.resolve(strict=False)
    if resolved == root or not resolved.is_relative_to(root):
        raise OwnershipError("material file outside uploads root")
    walk = source
    while walk != walk.parent:
        if walk.is_symlink():
            raise OwnershipError("linked material file path")
        if walk.resolve(strict=False) == root:
            break
        walk = walk.parent
    return resolved.relative_to(root).as_posix()


def _verified_material_path(relpath: str) -> Path:
    root = get_uploads_dir().resolve()
    supplied = Path(relpath)
    if supplied.is_absolute() or ".." in supplied.parts or not supplied.parts:
        raise OwnershipError("unsafe material cleanup path")
    path = root.joinpath(*supplied.parts)
    if path.resolve(strict=False) == root or not path.resolve(strict=False).is_relative_to(root):
        raise OwnershipError("material cleanup outside uploads")
    walker = path
    while walker != walker.parent:
        if walker.is_symlink():
            raise OwnershipError("material cleanup symlink forbidden")
        if walker.resolve(strict=False) == root:
            break
        walker = walker.parent
    return path


async def _collect_material_paths(db, user_id: int) -> list[str]:
    # Reject cross-user filesystem aliases before any SQL or file deletion.
    raw_paths = (await db.scalars(select(Material.file_path).where(
        Material.user_id == user_id, Material.file_path.is_not(None)
    ))).all()
    owned = {_material_relpath(value) for value in raw_paths if value}
    material_ids = (await db.scalars(select(Material.id).where(Material.user_id == user_id))).all()
    # Store directories in the existing journal's relative file_paths allowlist.
    # No new journal fields, absolute paths, or traversal components are needed.
    for material_id in material_ids:
        relative = f"material_assets/{int(material_id)}"
        folder = _verified_material_path(relative)
        if folder.exists():
            for member in folder.rglob("*"):
                if member.is_symlink():
                    raise OwnershipError("linked material asset")
        owned.add(relative)
    other_rows = await db.stream(select(Material.file_path).where(
        Material.user_id != user_id, Material.file_path.is_not(None)))
    async for value in other_rows.scalars():
        if value:
            relative = _material_relpath(value)
            if any(relative == item or relative.startswith(item + "/") for item in owned):
                raise OwnershipError("material source file shared with another account")
    return sorted(owned)


async def _check_reverse_soft_links(db, user_id: int) -> None:
    """Prevent leaving another account's polymorphic link dangling."""
    note_links = Base.metadata.tables["note_links"]
    notes = Base.metadata.tables["notes"]
    for link_type, parent_name in NOTE_LINK_PARENT_TABLES.items():
        parent = Base.metadata.tables[parent_name]
        cross = int(await db.scalar(select(func.count()).select_from(note_links).where(
            note_links.c.link_type == link_type,
            note_links.c.link_id.in_(select(parent.c.id).where(owner_predicate(parent, user_id))),
            ~note_links.c.note_id.in_(select(notes.c.id).where(notes.c.user_id == user_id)),
        )) or 0)
        if cross:
            raise OwnershipError(f"cross-account note link prevents deletion: {link_type}")


async def _check_reverse_self_refs(db, user_id: int) -> None:
    for name, parent_column in (("tasks", "parent_task_id"), ("chapters", "parent_id")):
        table = Base.metadata.tables[name]
        foreign = int(await db.scalar(select(func.count()).select_from(table).where(
            table.c[parent_column].is_not(None),
            table.c[parent_column].in_(select(table.c.id).where(owner_predicate(table, user_id))),
            ~owner_predicate(table, user_id),
        )) or 0)
        if foreign:
            raise OwnershipError(f"{name} cross-account hierarchy prevents deletion")


async def _verify_sql_ownership(db, user_id: int) -> None:
    conn = await db.connection()
    physical = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
    audit_schema(physical)
    await audit_ownership(db, user_id)
    await _check_reverse_soft_links(db, user_id)
    await _check_reverse_self_refs(db, user_id)


async def start_deletion(
    user_id: int, *, actor_user_id: int | None = None,
    factory=None,
) -> dict:
    """Create durable intent and disable the account before returning."""
    factory = factory or async_session_maker
    async with _per_user_lock(user_id):
        async with factory() as db:
            await lock_account_writes(db)
            target = await db.get(User, user_id)
            if target is None:
                raise HTTPException(404, "账号不存在")
            ident = account_identity(target)
            if actor_user_id is not None and int(actor_user_id) != int(user_id):
                actor = await db.get(User, int(actor_user_id))
                if not actor or not actor.is_admin or not actor.is_active:
                    raise HTTPException(403, "需要管理员权限")
            # The last active administrator must remain while other users
            # depend on this site; a sole account may delete itself.
            total = int(await db.scalar(select(func.count()).select_from(User)) or 0)
            if target.is_admin and target.is_active and total > 1 and await active_admin_count(db) <= 1:
                raise HTTPException(409, "你是唯一的管理员。请先把其他用户设为管理员，再注销账号")
            existing = next((item for item in read_latest().values()
                if item["user_id"] == user_id and item["account_created_at"] == ident
                and item["stage"] != "completed"), None)
            if existing:
                job = existing
            else:
                job = {
                    "deletion_id": uuid.uuid4().hex, "user_id": int(user_id),
                    "account_created_at": ident, "stage": "intent",
                    "attempts": 0, "file_paths": [],
                }
                append_stage(job)  # Independent fsync BEFORE disabling.
            if target.is_active:
                target.is_active = False
                target.token_version = int(target.token_version or 0) + 1
            await db.commit()
            if _success_stage(job) == "intent":
                job = _checkpoint(job, "disabled")
    return {"deletion_id": job["deletion_id"], "status": "cleanup_pending"}


async def _check_identity(db, item) -> User | None:
    user = await db.get(User, int(item["user_id"]))
    if user and account_identity(user) != item["account_created_at"]:
        raise DeletionJournalError("account ID reused with different creation time")
    return user


def user_data_deletion_order() -> list:
    """Child-first FK order after excluding retained global and root tables.

    SQLAlchemy's metadata.sorted_tables sees a users <-> invite_codes cycle,
    because each may reference the other. Neither global invites nor User
    participates in the owned-table batch; exclude both before sorting.
    """
    classes = classification_map()
    chosen = {
        t.name: t for t in Base.metadata.tables.values()
        if t.name not in {"users", "account_events"} and classes[t.name].kind != "global"
    }
    visiting: set[str] = set()
    visited: set[str] = set()
    sorted_parents_first = []

    def walk(table):
        if table.name in visited:
            return
        if table.name in visiting:
            raise OwnershipError("FK cycle in user-data deletion order")
        visiting.add(table.name)
        for fk in sorted(table.foreign_keys, key=lambda x: (x.parent.name, x.column.table.name)):
            parent = fk.column.table
            if parent.name in chosen and parent.name != table.name:
                walk(parent)
        visiting.remove(table.name)
        visited.add(table.name)
        sorted_parents_first.append(table)

    for table in sorted(chosen.values(), key=lambda t: t.name):
        walk(table)
    return list(reversed(sorted_parents_first))


async def _delete_sql(db, item) -> None:
    uid = item["user_id"]
    await lock_account_writes(db)
    user = await _check_identity(db, item)
    if user is None:
        return  # May have committed just before a power loss.
    if user.is_active:
        raise DeletionJournalError("account must be disabled before SQL deletion")
    await _verify_sql_ownership(db, uid)
    # Null self-references only for this user's own hierarchy.
    for name, parent in (("chapters", "parent_id"), ("tasks", "parent_task_id")):
        table = Base.metadata.tables[name]
        await db.execute(update(table).where(owner_predicate(table, uid)).values({parent: None}))
    # The audit snapshot table is special but belongs to the user.
    for table in user_data_deletion_order():
        await db.execute(delete(table).where(owner_predicate(table, uid)))
    # Invite notes are administrator-authored and may contain private names:
    # do not retain them as orphaned global rows after their creator deletes.
    # Existing accounts referencing the invitation are detached by SET NULL.
    await db.execute(delete(InviteCode).where(InviteCode.created_by_user_id == uid))
    # Keep non-personal operational actions, strip actor identity and IP.
    events = Base.metadata.tables["account_events"]
    await db.execute(update(events).where(or_(
        events.c.actor_user_id == uid, events.c.target_user_id == uid
    )).values(actor_user_id=None, target_user_id=None, ip=None, detail={}))
    # The account's creation timestamp was compared to the fsynced journal
    # by _check_identity inside this same locked write transaction. SQLite
    # formats an ORM datetime parameter with microseconds while server NOW()
    # stores seconds: comparing them in a DELETE predicate rejects a valid
    # identity. Only id is needed after the lock/identity verification.
    result = await db.execute(delete(User).where(User.id == uid))
    if result.rowcount != 1:
        raise DeletionJournalError("account identity changed during deletion")
    db.add(AccountEvent(actor_user_id=None, target_user_id=None, action="account_deleted",
                        detail={"user_id": uid}))


def _delete_user_directory(root: Path, user_id: int) -> None:
    if root.is_symlink():
        raise OwnershipError("user directory symlink forbidden")
    if not root.exists():
        return
    if not root.is_dir() or root.name != str(int(user_id)):
        raise OwnershipError("unsafe user folder")
    for member in root.rglob("*"):
        if member.is_symlink():
            raise OwnershipError("linked file inside user directory")
    shutil.rmtree(root)
    if root.exists():
        raise OwnershipError("user directory deletion not verified")


async def _assert_no_other_material_uses(db, item) -> None:
    for relpath in item.get("file_paths", []):
        others = await db.stream(select(Material.file_path).where(
            Material.file_path.is_not(None)
        ))
        async for path in others.scalars():
            if path and (_material_relpath(path) == relpath or
                         _material_relpath(path).startswith(relpath + "/")):
                raise OwnershipError("material still referenced after SQL cleanup")
        parts = Path(relpath).parts
        if len(parts) == 2 and parts[0] == "material_assets" and parts[1].isdigit():
            if await db.scalar(select(Material.id).where(Material.id == int(parts[1]))):
                raise OwnershipError("material assets still owned after SQL cleanup")


async def _delete_files(item, *, factory) -> None:
    async with factory() as db:
        await _assert_no_other_material_uses(db, item)
        await db.rollback()
    for relative in item.get("file_paths", []):
        path = _verified_material_path(relative)
        parts = Path(relative).parts
        if len(parts) == 2 and parts[0] == "material_assets" and parts[1].isdigit():
            _delete_user_directory(path, int(parts[1]))
        else:
            path.unlink(missing_ok=True)
        if path.exists():
            raise OwnershipError("material deletion not verified")
    uid = int(item["user_id"])
    _delete_user_directory(get_uploads_dir() / "images" / str(uid), uid)
    _delete_user_directory(get_data_dir() / "exports" / str(uid), uid)


async def resume_deletion(deletion_id: str, *, factory=None) -> dict:
    """Safe to retry after crash, SQL deletion, filesystem deletion or SMTP."""
    factory = factory or async_session_maker
    entry = read_latest().get(deletion_id)
    if not entry:
        raise DeletionJournalError("deletion intent not found")
    uid = int(entry["user_id"])
    async with _per_user_lock(uid):
        entry = read_latest().get(deletion_id)
        if entry["stage"] == "completed":
            return {"deletion_id": deletion_id, "status": "completed"}
        phase = _success_stage(entry)
        try:
            async with factory() as db:
                account = await _check_identity(db, entry)
                if account and account.is_active:
                    await lock_account_writes(db)
                    account.is_active = False
                    account.token_version = int(account.token_version or 0) + 1
                    await db.commit()
                elif account:
                    await db.rollback()
                if account is None and STAGE_INDEX.get(phase, 0) < STAGE_INDEX["files_collected"]:
                    raise DeletionJournalError("account row gone without durable file inventory")
            if STAGE_INDEX.get(phase, 0) < STAGE_INDEX["disabled"]:
                entry = _checkpoint(entry, "disabled")
                phase = "disabled"
            if STAGE_INDEX[phase] < STAGE_INDEX["files_collected"]:
                async with factory() as db:
                    await _verify_sql_ownership(db, uid)
                    paths = await _collect_material_paths(db, uid)
                    await db.rollback()
                entry = _checkpoint(entry, "files_collected", file_paths=paths)
                phase = "files_collected"
            if STAGE_INDEX[phase] < STAGE_INDEX["external_cleared"]:
                await clear_user_projections(uid)
                entry = _checkpoint(entry, "external_cleared")
                phase = "external_cleared"
            if STAGE_INDEX[phase] < STAGE_INDEX["sql_cleared"]:
                async with factory() as db:
                    await _delete_sql(db, entry)
                    await db.commit()
                entry = _checkpoint(entry, "sql_cleared")
                phase = "sql_cleared"
            if STAGE_INDEX[phase] < STAGE_INDEX["files_cleared"]:
                await _delete_files(entry, factory=factory)
                entry = _checkpoint(entry, "files_cleared")
                phase = "files_cleared"
            # Repeated external checks must be independently successful.
            await verify_user_projections_empty(uid)
            async with factory() as db:
                user = await _check_identity(db, entry)
                if user is not None:
                    raise OwnershipError("SQL user still exists")
                leftovers = await ownership_counts(db, uid)
                if any(leftovers.values()):
                    raise OwnershipError("SQL owner-scoped rows remain after deletion")
                await db.rollback()
            entry = _checkpoint(entry, "completed")
            return {"deletion_id": deletion_id, "status": "completed"}
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("U3 deletion failed id=%s stage=%s error_type=%s",
                           deletion_id, phase, type(exc).__name__)
            entry = _checkpoint(
                entry, "partial_failed", last_success_stage=phase,
                attempts=int(entry.get("attempts") or 0) + 1,
                error_type=type(exc).__name__,
                next_retry_at=(utc_now_db() + timedelta(minutes=15)).isoformat() + "Z",
            )
            return {"deletion_id": deletion_id, "status": "cleanup_pending",
                    "error_type": type(exc).__name__}


def pending_deletions() -> list[dict]:
    return [item for item in read_latest().values() if item["stage"] != "completed"]


async def reapply_deletions(*, factory=None) -> list[dict]:
    factory = factory or async_session_maker
    results = []
    for item in read_latest().values():
        uid = item["user_id"]
        async with factory() as db:
            user = await db.get(User, uid)
            if user and account_identity(user) != item["account_created_at"]:
                results.append({"deletion_id": item["deletion_id"], "status": "identity_mismatch_skipped"})
                continue
        # A DB restore can rewind SQL to ANY phase, including after
        # external_cleared / sql_cleared. If matching original User reappears,
        # restart the phase state from durable intent and reconstruct file
        # inventory; otherwise stale later-phase markers would skip SQL deletion.
        if user is not None:
            _checkpoint(item, "intent", last_success_stage="intent", file_paths=[])
        result = await resume_deletion(item["deletion_id"], factory=factory)
        results.append(result)
    return results
