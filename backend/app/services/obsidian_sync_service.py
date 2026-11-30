"""Obsidian vault 增量同步（决策 D6）：监听式导入的拉取实现。

以 vault 内相对路径为幂等键（notes.source_path）做增量 upsert：
- 新文件 → 创建笔记；内容变化 → 更新；未变化 → 跳过。
- 同步后的新/变更笔记自动挂概念图（联想引擎入口之一）。
- 单文件失败只计数不中断；本函数即后续 watchdog 实时监听要调用的同步核心。

安全边界：vault 路径由 `validate_vault_path` 校验——生产环境必须配置
`OBSIDIAN_VAULT_ROOT` 白名单根目录；开发/桌面本地环境允许任意本地目录
（后端运行在用户自己的机器上，与现有本地上传同一信任模型）。
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
import asyncio
import os
import stat
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.note import Note
from app.services.knowledge_source_service import delete_source, register_note_source
from app.utils.error_safety import redact_sensitive_text, safe_exception_summary
from app.utils.mutation_lock import lock_user_mutation

logger = logging.getLogger(__name__)

MAX_FILES_PER_SYNC = 500
MAX_NOTE_CHARS = 200_000
MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024
_SKIP_DIR_PREFIXES = (".",)  # .obsidian / .trash / .git 等
_SYNC_ACTIVE = "active"
_SYNC_MISSING = "missing"
_SYNC_CONFLICT = "conflict"
_CONFLICT_STRATEGIES = {"keep_local", "use_vault"}


class VaultPathError(ValueError):
    """vault 路径不合法或不被允许。"""


class VaultConflictError(ValueError):
    """vault 冲突不存在或解决策略无效。"""


class VaultFileError(ValueError):
    """单个 vault 文件不适合安全同步。"""


def validate_vault_path(vault_path: str, *, local_request: bool = True) -> Path:
    """校验并解析 vault 路径（生产环境强制白名单根目录）。

    Without OBSIDIAN_VAULT_ROOT any readable directory on the server could be
    imported, so that mode is limited to requests made from the server itself
    (desktop app, local development). Remote callers need the whitelist.
    """
    raw = str(vault_path or "").strip()
    if not raw:
        raise VaultPathError("vault 路径不能为空")
    path = Path(raw).expanduser()
    try:
        path = path.resolve()
    except OSError as exc:
        raise VaultPathError(f"vault 路径无法解析：{exc}") from exc

    root_setting = (settings.OBSIDIAN_VAULT_ROOT or "").strip()
    if root_setting:
        root = Path(root_setting).expanduser().resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            raise VaultPathError("vault 路径不在允许的根目录内") from exc
    elif settings.ENVIRONMENT.lower() in {"prod", "production"}:
        raise VaultPathError("生产环境需先配置 OBSIDIAN_VAULT_ROOT 才能使用 vault 同步")
    elif not local_request:
        raise VaultPathError("未配置 OBSIDIAN_VAULT_ROOT 时，只能在运行启问的这台电脑上同步 vault")

    if not path.is_dir():
        raise VaultPathError("vault 路径不存在或不是目录")
    return path


def _filesystem_identity(path: Path) -> str:
    """Return an identifier stable across same-volume renames and moves."""
    stat = path.stat()
    return f"{int(stat.st_dev)}:{int(stat.st_ino)}"


def _read_vault_markdown(vault: Path, file_path: Path) -> str:
    """Read one safe, complete UTF-8 Markdown file without silent truncation."""
    if file_path.is_symlink():
        raise VaultFileError("符号链接文件不允许同步")

    try:
        resolved = file_path.resolve(strict=True)
        resolved.relative_to(vault)
    except FileNotFoundError as exc:
        raise VaultFileError("文件在读取前已发生变化") from exc
    except ValueError as exc:
        raise VaultFileError("文件不在 Vault 授权目录内") from exc

    if not resolved.is_file():
        raise VaultFileError("不是可读取的普通文件")

    with resolved.open("rb") as source:
        raw = source.read(MAX_NOTE_CHARS * 4 + 1)
    return _decode_markdown(raw)


def _decode_markdown(raw: bytes) -> str:
    if len(raw) > MAX_NOTE_CHARS * 4:
        raise VaultFileError("文件内容超过单篇同步上限")

    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise VaultFileError("文件不是 UTF-8 编码") from exc
    if len(content) > MAX_NOTE_CHARS:
        raise VaultFileError("文件内容超过单篇同步上限")
    return content


def _failure_summary(source_path: str, exc: Exception) -> dict[str, str]:
    reason = redact_sensitive_text(exc) if isinstance(exc, VaultFileError) else "文件读取失败"
    return {"source_path": source_path, "reason": reason}


def _snapshot_hash(title: str, content: str) -> str:
    payload = f"{title}\0{content}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _note_snapshot_hash(note: Note) -> str:
    return _snapshot_hash(str(note.title or ""), str(note.content or ""))


def _clear_conflict(note: Note) -> None:
    note.source_conflict_title = None
    note.source_conflict_content = None
    note.source_conflict_hash = None
    note.source_conflict_vault_id = None
    note.source_conflict_file_id = None


def _conflict_summary(note: Note) -> dict[str, Any]:
    return {
        "note_id": int(note.id),
        "title": str(note.title or "未命名笔记"),
        "source_path": str(note.source_path or ""),
    }


async def _attach_notes_to_concepts(
    db: AsyncSession,
    user_id: int,
    notes: list[Note],
) -> None:
    for note in notes:
        try:
            from app.services.association_service import attach_note_to_concepts

            await attach_note_to_concepts(db, user_id, note)
        except Exception as exc:
            logger.warning("vault 笔记挂图失败 note_id=%s err=%s", note.id, safe_exception_summary(exc))


@dataclass
class VaultScan:
    vault_id: str
    files: list[tuple[str, str, str, str, str]] = field(default_factory=list)
    scanned: int = 0
    truncated: bool = False
    failures: list[dict[str, str]] = field(default_factory=list)


def _scan_failure(error: OSError) -> None:
    raise error


def _read_at(dir_fd: int, name: str) -> tuple[str, str]:
    if stat.S_ISLNK(os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mode):
        raise VaultFileError("符号链接文件不允许同步")
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd), "rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise VaultFileError("不是可读取的普通文件")
        raw = source.read(MAX_NOTE_CHARS * 4 + 1)
        after = os.fstat(source.fileno())
        if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
            raise VaultFileError("文件在读取时已发生变化")
    return f"{before.st_dev}:{before.st_ino}", _decode_markdown(raw)


def scan_vault(vault: Path, *, root_fd: int | None = None) -> VaultScan:
    """Collect a bounded snapshot before opening the mutation transaction."""
    root_stat = os.fstat(root_fd) if root_fd is not None else vault.stat()
    snapshot = VaultScan(f"{root_stat.st_dev}:{root_stat.st_ino}")
    if root_fd is None:
        walk = (
            (Path(directory).relative_to(vault), dirs, files, None)
            for directory, dirs, files in os.walk(vault, onerror=_scan_failure)
        )
    else:
        walk = (
            (Path(directory), dirs, files, dir_fd)
            for directory, dirs, files, dir_fd in
            os.fwalk(".", onerror=_scan_failure, dir_fd=root_fd)
        )
    total_bytes = 0
    known_ids: set[str] = set()
    try:
        for directory, dirs, files, dir_fd in walk:
            dirs[:] = sorted(d for d in dirs if not d.startswith(_SKIP_DIR_PREFIXES))
            for name in sorted(files):
                if not name.endswith(".md"):
                    continue
                if snapshot.scanned >= MAX_FILES_PER_SYNC:
                    snapshot.truncated = True
                    return snapshot
                relative = directory / name
                source_path = relative.as_posix()
                snapshot.scanned += 1
                try:
                    if dir_fd is None:
                        path = vault / relative
                        content = _read_vault_markdown(vault, path)
                        file_id = _filesystem_identity(path)
                    else:
                        file_id, content = _read_at(dir_fd, name)
                    if file_id in known_ids:
                        continue
                    total_bytes += len(content.encode("utf-8"))
                    if total_bytes > MAX_SNAPSHOT_BYTES:
                        snapshot.truncated = True
                        return snapshot
                    known_ids.add(file_id)
                    title = relative.stem[:200] or "未命名笔记"
                    snapshot.files.append((source_path, title, content, file_id, _snapshot_hash(title, content)))
                except (OSError, VaultFileError) as exc:
                    snapshot.failures.append(_failure_summary(source_path, exc))
    except OSError as exc:
        snapshot.failures.append(_failure_summary("", exc))
    return snapshot


async def sync_vault(
    db: AsyncSession,
    user_id: int,
    vault_path: str,
    *,
    local_request: bool = True,
) -> dict[str, Any]:
    """Pull one vault snapshot without deleting or overwriting user changes."""
    vault = validate_vault_path(vault_path, local_request=local_request)
    scan = await asyncio.to_thread(scan_vault, vault)
    await lock_user_mutation(db, user_id)
    return await apply_vault_scan(db, user_id, scan)


async def apply_vault_scan(db: AsyncSession, user_id: int, scan: VaultScan, *,
                           seen_file_ids: set[str] | None = None) -> dict[str, Any]:
    """Apply a snapshot inside the caller's account mutation transaction."""
    vault_id = scan.vault_id

    existing_result = await db.execute(
        select(Note).where(Note.user_id == user_id, Note.source_path.is_not(None))
    )
    existing_notes = list(existing_result.scalars().all())
    notes_by_identity: dict[str, Note] = {
        str(note.source_file_id): note
        for note in existing_notes
        if note.source_vault_id == vault_id and note.source_file_id
    }
    legacy_notes_by_path: dict[str, Note] = {
        str(note.source_path): note
        for note in existing_notes
        if note.source_path and not note.source_vault_id and not note.source_file_id
    }
    vault_notes_by_identity = dict(notes_by_identity)

    stats: dict[str, Any] = {
        "scanned": scan.scanned,
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "failed": len(scan.failures),
        "truncated": scan.truncated,
        "renamed": 0,
        "missing": 0,
        "conflicted": 0,
        "conflicts": [],
        "failures": scan.failures,
    }
    changed_notes: list[Note] = []
    missing_notes: list[Note] = []
    seen_file_ids = set(seen_file_ids or ())

    for source_path, title, content, file_id, incoming_hash in scan.files:
        seen_file_ids.add(file_id)
        note = notes_by_identity.get(file_id)
        matched_legacy_path = note is None and source_path in legacy_notes_by_path
        if note is None:
            note = legacy_notes_by_path.get(source_path)
        if note is None:
            note = Note(
                user_id=user_id,
                title=title,
                content=content,
                note_type="general",
                tags="[]",
                source_path=source_path,
                source_vault_id=vault_id,
                source_file_id=file_id,
                source_sync_hash=incoming_hash,
                source_sync_state=_SYNC_ACTIVE,
            )
            db.add(note)
            await db.flush()
            notes_by_identity[file_id] = note
            vault_notes_by_identity[file_id] = note
            stats["created"] += 1
            changed_notes.append(note)
        else:
            was_missing = note.source_sync_state == _SYNC_MISSING
            previous_path = str(note.source_path or "")
            if previous_path != source_path:
                note.source_path = source_path
                stats["renamed"] += 1

            if matched_legacy_path:
                # A relative path alone is not enough evidence to overwrite a
                # legacy local note: it may be a different vault, or have
                # diverged before stable file identity was introduced.
                if _note_snapshot_hash(note) != incoming_hash:
                    note.source_sync_state = _SYNC_CONFLICT
                    note.source_conflict_title = title
                    note.source_conflict_content = content
                    note.source_conflict_hash = incoming_hash
                    note.source_conflict_vault_id = vault_id
                    note.source_conflict_file_id = file_id
                    stats["conflicted"] += 1
                    stats["conflicts"].append(_conflict_summary(note))
                    continue

                note.source_vault_id = vault_id
                note.source_file_id = file_id
                notes_by_identity[file_id] = note
                vault_notes_by_identity[file_id] = note
                note.source_sync_hash = incoming_hash
                note.source_sync_state = _SYNC_ACTIVE
                _clear_conflict(note)
                stats["skipped"] += 1
                continue

            note.source_vault_id = vault_id
            note.source_file_id = file_id
            notes_by_identity[file_id] = note
            vault_notes_by_identity[file_id] = note

            baseline_hash = str(note.source_sync_hash or _note_snapshot_hash(note))
            remote_changed = incoming_hash != baseline_hash
            # Local content only matters when the vault changed; skip hashing
            # large unchanged notes on every scheduled pass.
            local_changed = remote_changed and _note_snapshot_hash(note) != baseline_hash
            if remote_changed and local_changed:
                note.source_sync_state = _SYNC_CONFLICT
                note.source_conflict_title = title
                note.source_conflict_content = content
                note.source_conflict_hash = incoming_hash
                stats["conflicted"] += 1
                stats["conflicts"].append(_conflict_summary(note))
            elif remote_changed:
                note.title = title
                note.content = content
                note.source_sync_hash = incoming_hash
                note.source_sync_state = _SYNC_ACTIVE
                _clear_conflict(note)
                stats["updated"] += 1
                changed_notes.append(note)
            else:
                note.source_sync_state = _SYNC_ACTIVE
                _clear_conflict(note)
                stats["skipped"] += 1
                if was_missing:
                    changed_notes.append(note)

    # A partial or failed scan cannot distinguish an unseen file from a deleted
    # file, so retain the last known state until a complete scan succeeds.
    if not stats["truncated"] and stats["failed"] == 0:
        for file_id, note in vault_notes_by_identity.items():
            if file_id not in seen_file_ids and note.source_sync_state not in {_SYNC_MISSING, _SYNC_CONFLICT}:
                note.source_sync_state = _SYNC_MISSING
                stats["missing"] += 1
                missing_notes.append(note)

    await _attach_notes_to_concepts(db, user_id, changed_notes)

    if settings.KNOWLEDGE_V2_ENABLED:
        for note in changed_notes:
            await register_note_source(db, user_id=int(user_id), note_id=int(note.id))
        for note in missing_notes:
            await delete_source(
                db,
                user_id=int(user_id),
                source_type="note",
                source_record_id=int(note.id),
            )

    await db.flush()
    return stats


async def resolve_vault_conflict(
    db: AsyncSession,
    user_id: int,
    note_id: int,
    strategy: str,
) -> dict[str, Any]:
    """Resolve a stored pull-sync conflict without performing a vault write."""
    selected = str(strategy or "").strip()
    if selected not in _CONFLICT_STRATEGIES:
        raise VaultConflictError("不支持的冲突解决策略")

    result = await db.execute(
        select(Note).where(
            Note.id == note_id,
            Note.user_id == user_id,
            Note.source_sync_state == _SYNC_CONFLICT,
        )
    )
    note = result.scalar_one_or_none()
    if note is None or not note.source_conflict_hash:
        raise VaultConflictError("未找到待解决的 vault 冲突")

    if selected == "use_vault":
        note.title = note.source_conflict_title or note.title
        note.content = note.source_conflict_content or ""
        await _attach_notes_to_concepts(db, user_id, [note])

    if (
        not note.source_vault_id
        and note.source_conflict_vault_id
        and note.source_conflict_file_id
    ):
        note.source_vault_id = note.source_conflict_vault_id
        note.source_file_id = note.source_conflict_file_id

    # Keep the accepted vault revision as the new comparison baseline. A later
    # vault edit will surface as a new conflict if the local note still differs.
    note.source_sync_hash = note.source_conflict_hash
    note.source_sync_state = _SYNC_ACTIVE
    _clear_conflict(note)
    await db.flush()
    if settings.KNOWLEDGE_V2_ENABLED:
        await register_note_source(db, user_id=int(user_id), note_id=int(note.id))
    return {
        "ok": True,
        "note_id": int(note.id),
        "strategy": selected,
        "title": str(note.title or "未命名笔记"),
        "source_path": str(note.source_path or ""),
    }
