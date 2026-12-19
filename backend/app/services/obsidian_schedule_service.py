"""Opt-in, account-scoped scheduling of a server-mounted Markdown Vault."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
import hashlib
import logging
import os
from pathlib import Path, PurePosixPath
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.external_connector import ConnectorConnection
from app.models.obsidian_sync_schedule import ObsidianSyncSchedule as Schedule
from app.models.user import User
from app.services.external_connector_service import get_connection, revoke_connection
from app.services.obsidian_sync_service import VaultPathError, VaultScan, apply_vault_scan, scan_vault
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db

logger = logging.getLogger(__name__)
PROVIDER = "obsidian_server"
CAPABILITY = "vault:read"
LEASE_SECONDS = 300
POLL_SECONDS = 10
MAX_IDLE_POLL_SECONDS = 60
SUMMARY_FIELDS = ("scanned", "created", "updated", "skipped", "failed", "truncated", "renamed", "missing", "conflicted")


def schedule_available() -> bool:
    if not settings.OBSIDIAN_SCHEDULE_ENABLED or not settings.OBSIDIAN_SCHEDULE_ROOT.strip():
        return False
    if not hasattr(os, "fwalk") or not hasattr(os, "O_NOFOLLOW"):
        return False
    try:
        root = Path(settings.OBSIDIAN_SCHEDULE_ROOT).expanduser().resolve()
        legacy = settings.OBSIDIAN_VAULT_ROOT.strip()
        if legacy:
            manual_root = Path(legacy).expanduser().resolve()
            if root.is_relative_to(manual_root) or manual_root.is_relative_to(root):
                return False
        return root.is_dir()
    except (OSError, ValueError, RuntimeError):
        return False


def _normalize_ref(raw: str) -> str:
    value = raw.strip()
    if value == ".":
        return value
    parts = value.split("/")
    if not value or any(part.startswith(".") or not part for part in parts):
        raise VaultPathError("请输入账号挂载目录内的 Vault 相对路径")
    if any(char in value for char in ("\\", ":", "\0")):
        raise VaultPathError("请输入账号挂载目录内的 Vault 相对路径")
    return PurePosixPath(value).as_posix()


@contextmanager
def _open_owned_vault(user_id: int, ref: str):
    """Pin each directory with a descriptor to prevent symlink swaps."""
    if not schedule_available():
        raise VaultPathError("服务器未启用此同步方式")
    parts = () if ref == "." else _normalize_ref(ref).split("/")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(Path(settings.OBSIDIAN_SCHEDULE_ROOT).expanduser().resolve(), flags)
    try:
        for component in (str(user_id), *parts):
            child = os.open(component, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        yield directory
    finally:
        os.close(directory)


def _identity_hash(device: int, inode: int) -> str:
    return hashlib.sha256(f"{device}:{inode}".encode()).hexdigest()


def _mounted_identity(user_id: int, ref: str) -> str:
    with _open_owned_vault(user_id, ref) as fd:
        info = os.fstat(fd)
        return _identity_hash(info.st_dev, info.st_ino)


def _view(schedule: Schedule, connection: ConnectorConnection) -> dict:
    def iso(value):
        return to_utc_iso(value) if value else None

    return {
        "connection_id": schedule.connection_id,
        "display_name": connection.display_name,
        "status": connection.status,
        "interval_minutes": schedule.interval_minutes,
        "next_run_at": iso(schedule.next_run_at) if connection.status == "active" else None,
        "last_attempt_at": iso(schedule.last_attempt_at),
        "last_success_at": iso(schedule.last_success_at),
        "last_summary": schedule.last_summary,
        "last_error_code": schedule.last_error_code,
        "running": connection.status == "active" and schedule.lease_until is not None and schedule.lease_until > utc_now_db(),
    }


async def list_schedules(db: AsyncSession, user_id: int) -> list[dict]:
    result = await db.execute(
        select(Schedule, ConnectorConnection)
        .join(ConnectorConnection, and_(Schedule.connection_id == ConnectorConnection.id,
                                        Schedule.user_id == ConnectorConnection.user_id))
        .where(Schedule.user_id == user_id, ConnectorConnection.provider_type == PROVIDER)
        .order_by(Schedule.connection_id)
    )
    return [_view(schedule, connection) for schedule, connection in result]


async def enroll(db: AsyncSession, user_id: int, vault_ref: str, interval: int) -> dict:
    ref = _normalize_ref(vault_ref)
    try:
        identity = await asyncio.to_thread(_mounted_identity, user_id, ref)
    except OSError as exc:
        raise VaultPathError("无法访问账号挂载目录内的 Vault") from exc

    await lock_user_mutation(db, user_id)
    connection = await db.scalar(select(ConnectorConnection).where(
        ConnectorConnection.user_id == user_id,
        ConnectorConnection.provider_type == PROVIDER,
        ConnectorConnection.source_identity_hash == identity,
    ).with_for_update())
    if connection is None:
        connection = ConnectorConnection(
            user_id=user_id, provider_type=PROVIDER, source_identity_hash=identity,
            display_name=PurePosixPath(ref).name[:100] or "Obsidian Vault",
            allowed_capabilities=[CAPABILITY],
        )
        db.add(connection)
        await db.flush()
        schedule = Schedule(connection_id=connection.id, user_id=user_id, vault_ref=ref,
                            interval_minutes=interval, next_run_at=utc_now_db())
        db.add(schedule)
    else:
        schedule = await db.scalar(select(Schedule).where(
            Schedule.user_id == user_id, Schedule.connection_id == connection.id,
        ).with_for_update())
        needs_enrollment = schedule is None
        if needs_enrollment:
            schedule = Schedule(connection_id=connection.id, user_id=user_id, vault_ref=ref,
                                interval_minutes=interval, next_run_at=utc_now_db())
            db.add(schedule)
        if needs_enrollment or (connection.status, schedule.vault_ref, schedule.interval_minutes) != ("active", ref, interval):
            connection.consent_revision += 1
            connection.status = "active"
            connection.allowed_capabilities = [CAPABILITY]
            connection.revoked_at = None
            schedule.vault_ref = ref
            schedule.interval_minutes = interval
            schedule.lease_token = schedule.lease_until = None
            schedule.next_run_at = utc_now_db()
    await db.flush()
    return _view(schedule, connection)


async def control(db: AsyncSession, user_id: int, connection_id: str, action: str, interval: int | None) -> dict:
    await lock_user_mutation(db, user_id)
    connection = await get_connection(db, user_id, connection_id, for_update=True)
    schedule = await db.scalar(select(Schedule).where(
        Schedule.user_id == user_id, Schedule.connection_id == connection_id,
    ).with_for_update())
    if schedule is None or connection.provider_type != PROVIDER:
        raise HTTPException(404, "Vault 调度不存在")
    if action == "revoke":
        await revoke_connection(db, user_id, connection_id)
        schedule.lease_token = schedule.lease_until = None
    elif connection.status in {"revoked", "expired"}:
        raise HTTPException(409, "请重新授权 Vault")
    elif action == "pause" and connection.status != "paused":
        connection.status = "paused"
        connection.consent_revision += 1
        schedule.lease_token = schedule.lease_until = None
    elif action == "resume" and connection.status != "active":
        connection.status = "active"
        connection.consent_revision += 1
        schedule.next_run_at = utc_now_db()
    elif action == "run_now":
        if connection.status != "active":
            raise HTTPException(409, "请先恢复同步")
        if schedule.lease_until is None or schedule.lease_until <= utc_now_db():
            schedule.next_run_at = utc_now_db()
    elif action == "set_interval":
        if interval is None:
            raise HTTPException(422, "请选择 30 或 60 分钟")
        schedule.interval_minutes = interval
        if schedule.last_attempt_at:
            schedule.next_run_at = schedule.last_attempt_at + timedelta(minutes=interval)
    await db.flush()
    return _view(schedule, connection)


@dataclass(frozen=True)
class Claim:
    connection_id: str
    user_id: int
    vault_ref: str
    lease_token: str
    identity_hash: str
    consent_revision: int


async def claim_due(db: AsyncSession) -> Claim | None:
    now = utc_now_db()
    due = (Schedule.next_run_at <= now,
           or_(Schedule.lease_until.is_(None), Schedule.lease_until <= now))
    candidate = (
        select(Schedule.connection_id)
        .join(ConnectorConnection, ConnectorConnection.id == Schedule.connection_id)
        .join(User, User.id == Schedule.user_id)
        .where(*due, User.is_active.is_(True), ConnectorConnection.provider_type == PROVIDER,
               ConnectorConnection.status == "active")
        .order_by(Schedule.next_run_at, Schedule.connection_id)
        .limit(1)
    )
    if db.get_bind().dialect.name == "postgresql":
        candidate = candidate.with_for_update(of=Schedule, skip_locked=True)
    token = str(uuid4())
    row = (await db.execute(
        update(Schedule).where(Schedule.connection_id == candidate.scalar_subquery(), *due)
        .values(lease_token=token, lease_until=now + timedelta(seconds=LEASE_SECONDS), last_attempt_at=now)
        .returning(Schedule.connection_id, Schedule.user_id, Schedule.vault_ref)
    )).one_or_none()
    if row is None:
        return None
    connection = await db.get(ConnectorConnection, row.connection_id)
    if connection.status != "active" or CAPABILITY not in connection.allowed_capabilities:
        await db.execute(update(Schedule).where(Schedule.connection_id == row.connection_id).values(
            lease_token=None, lease_until=None, next_run_at=now + timedelta(minutes=10),
        ))
        return None
    return Claim(row.connection_id, row.user_id, row.vault_ref, token,
                 connection.source_identity_hash, connection.consent_revision)


def _read_claim(claim: Claim) -> VaultScan:
    with _open_owned_vault(claim.user_id, claim.vault_ref) as fd:
        info = os.fstat(fd)
        if _identity_hash(info.st_dev, info.st_ino) != claim.identity_hash:
            raise VaultPathError("Vault 已移动或替换，请重新授权")
        return scan_vault(Path("."), root_fd=fd)


async def finish_claim(db: AsyncSession, claim: Claim, scan: VaultScan | None, error: str | None, *,
                       final: bool = True, totals: dict | None = None,
                       seen_file_ids: set[str] | None = None) -> bool:
    await lock_user_mutation(db, claim.user_id)
    connection = await db.get(ConnectorConnection, claim.connection_id, with_for_update=True)
    schedule = await db.get(Schedule, claim.connection_id, with_for_update=True)
    active_owner = await db.scalar(select(User.id).where(User.id == claim.user_id, User.is_active.is_(True)))
    if schedule is None or schedule.user_id != claim.user_id or schedule.lease_token != claim.lease_token:
        return False
    now = utc_now_db()
    if schedule.lease_until <= now:
        return False
    if (not active_owner or connection is None or connection.user_id != claim.user_id
            or connection.status != "active" or connection.consent_revision != claim.consent_revision
            or CAPABILITY not in connection.allowed_capabilities):
        schedule.lease_token = schedule.lease_until = None
        return False
    if scan is not None:
        stats = await apply_vault_scan(db, claim.user_id, scan, seen_file_ids=seen_file_ids)
        if totals is not None:
            for key in SUMMARY_FIELDS:
                if key != "truncated":
                    totals[key] = totals.get(key, 0) + stats[key]
            totals["truncated"] = scan.truncated
            stats = totals
        schedule.last_summary = {key: stats[key] for key in SUMMARY_FIELDS}
        if not final:
            return True
        if stats["failed"] or stats["truncated"]:
            error = "partial_scan"
        else:
            schedule.last_success_at = now
    schedule.last_error_code = error
    schedule.lease_token = schedule.lease_until = None
    # A bounded/truncated snapshot is useful partial work, not a transient
    # transport error. Repeating the same first 500 files every ten minutes
    # cannot turn it into a complete scan.
    schedule.next_run_at = now + timedelta(minutes=(
        min(10, schedule.interval_minutes) if error and error != "partial_scan"
        else schedule.interval_minutes))
    return True


async def run_once(session_factory) -> bool:
    async with session_factory.begin() as db:
        claim = await claim_due(db)
    if claim is None:
        return False
    scan = None
    error = None
    try:
        scan = await asyncio.to_thread(_read_claim, claim)
    except (OSError, VaultPathError):
        error = "vault_unavailable"
    try:
        if scan is None:
            async with session_factory.begin() as db:
                await finish_claim(db, claim, None, error)
        else:
            # Each batch rechecks account ownership, consent and the lease.
            # Never commit inside apply_vault_scan: its public caller still
            # owns its transaction. Only the scheduler owns these boundaries.
            from dataclasses import replace
            batch_size = 50
            totals = {}
            seen = {item[3] for item in scan.files}
            offsets = list(range(0, len(scan.files), batch_size)) or [0]
            for offset in offsets:
                final = offset == offsets[-1]
                batch = replace(scan, files=scan.files[offset:offset + batch_size],
                    scanned=(scan.scanned if final else 0),
                    failures=(scan.failures if final else []),
                    truncated=(scan.truncated if final else True))
                async with session_factory.begin() as db:
                    if not await finish_claim(db, claim, batch, error, final=final,
                                              totals=totals, seen_file_ids=seen):
                        break
    except Exception as exc:
        logger.warning("Vault synchronization failed (%s)", type(exc).__name__)
        async with session_factory.begin() as db:
            await finish_claim(db, claim, None, "sync_failed")
    return True


async def run_scheduler(session_factory) -> None:
    base_interval = max(0.1, float(POLL_SECONDS))
    max_idle_interval = max(base_interval, float(MAX_IDLE_POLL_SECONDS))
    current_interval = base_interval
    while True:
        had_work = False
        try:
            had_work = bool(await run_once(session_factory))
        except Exception as exc:
            logger.warning("Vault scheduling failed (%s)", type(exc).__name__)
        current_interval = (
            base_interval if had_work else min(max_idle_interval, current_interval * 2.0)
        )
        await asyncio.sleep(current_interval)
