"""Knowledge Wiki 增量回写 Obsidian Vault。

把 ``KnowledgeWikiBuilder`` 生成的 Markdown/JSON 文件以「新增 / 更新 / 跳过」的
方式增量写入 Vault 下的单个安全子目录。同步永不删除 Vault 中的既有文件；
不在本次生成列表里的文件只作为 ``stale`` 统计。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.knowledge_wiki_service import KnowledgeWikiBuilder
from app.services.obsidian_sync_service import VaultPathError, validate_vault_path

MAX_SUBDIR_LENGTH = 80
_MANIFEST_NAME = "manifest.json"


class KnowledgeWikiVaultError(ValueError):
    """Vault 路径、子目录或写入目标不合法。"""


def _validate_subdir(subdir: str) -> str:
    """Validate that subdir is one safe path component (no traversal)."""
    if not isinstance(subdir, str):
        raise KnowledgeWikiVaultError("子目录名必须是字符串")
    if not subdir or not subdir.strip():
        raise KnowledgeWikiVaultError("子目录名不能为空")
    if len(subdir) > MAX_SUBDIR_LENGTH:
        raise KnowledgeWikiVaultError(f"子目录名不能超过 {MAX_SUBDIR_LENGTH} 个字符")
    if subdir.startswith("."):
        raise KnowledgeWikiVaultError("子目录名不能以 . 开头")
    if any(ch in subdir for ch in ("/", "\\", "\x00", ".")):
        raise KnowledgeWikiVaultError("子目录名不能包含路径分隔符或 .")
    if ".." in subdir:
        raise KnowledgeWikiVaultError("子目录名不能包含 ..")
    return subdir


def _safe_relative_parts(relative_path: str) -> tuple[str, ...]:
    """Validate a builder output path and return safe path components."""
    raw = str(relative_path or "")
    if not raw or "\x00" in raw or "\\" in raw:
        raise KnowledgeWikiVaultError("生成的文件路径不合法")
    pure = PurePosixPath(raw)
    if pure.is_absolute() or not pure.parts:
        raise KnowledgeWikiVaultError("生成的文件路径不能是绝对路径")
    if any(part in ("", ".", "..") for part in pure.parts):
        raise KnowledgeWikiVaultError("生成的文件路径不能包含路径穿越")
    return pure.parts


def _ensure_within_target(target: Path, dest: Path) -> None:
    try:
        dest.resolve(strict=False).relative_to(target)
    except ValueError as exc:
        raise KnowledgeWikiVaultError("写入路径逃逸出目标目录") from exc


def _check_no_symlink_components(target: Path, parts: tuple[str, ...]) -> Path:
    """Reject symlink directories/files along a target-relative path."""
    current = target
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise KnowledgeWikiVaultError("拒绝写入符号链接目标")
    return current


def _read_existing(dest: Path) -> bytes | None:
    if dest.is_symlink():
        raise KnowledgeWikiVaultError("拒绝写入符号链接目标")
    if dest.exists():
        if not dest.is_file():
            raise KnowledgeWikiVaultError("目标路径已存在且不是普通文件")
        return dest.read_bytes()
    return None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest_equivalent(existing: bytes, incoming: bytes) -> bool:
    """manifest 的 generated_at 每次生成都会变化；其余内容一致视为未变化。"""
    try:
        old_obj = json.loads(existing.decode("utf-8"))
        new_obj = json.loads(incoming.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(old_obj, dict) or not isinstance(new_obj, dict):
        return False
    old_obj = dict(old_obj)
    new_obj = dict(new_obj)
    old_obj.pop("generated_at", None)
    new_obj.pop("generated_at", None)
    return old_obj == new_obj


def _atomic_write(dest: Path, content: bytes) -> None:
    parent = dest.parent
    parent.mkdir(parents=True, exist_ok=True)
    # Re-check after mkdir in case a parent component was a symlink race.
    if dest.is_symlink():
        raise KnowledgeWikiVaultError("拒绝写入符号链接目标")
    fd, tmp_name = tempfile.mkstemp(prefix=".wiki-tmp-", dir=str(parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _count_stale(target: Path, expected: set[str]) -> int:
    if not target.exists():
        return 0
    if target.is_symlink() or not target.is_dir():
        raise KnowledgeWikiVaultError("目标路径不是普通目录")
    stale = 0
    for directory, dirs, files in os.walk(target, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(directory) / d).is_symlink()]
        for name in files:
            rel = (Path(directory) / name).relative_to(target).as_posix()
            if rel not in expected:
                stale += 1
    return stale


async def sync_wiki_vault(
    db: AsyncSession,
    user_id: int,
    vault_path: str,
    *,
    local_request: bool,
    subdir: str = "Maieutor-Wiki",
    dry_run: bool = False,
) -> dict[str, Any]:
    """增量把知识 Wiki 写入 Vault 的 ``subdir`` 目录。"""
    try:
        vault = validate_vault_path(vault_path, local_request=local_request)
    except VaultPathError as exc:
        raise KnowledgeWikiVaultError(str(exc)) from exc

    safe_subdir = _validate_subdir(subdir)
    target = vault / safe_subdir
    if target.is_symlink():
        raise KnowledgeWikiVaultError("目标目录不能是符号链接")
    if target.exists() and not target.is_dir():
        raise KnowledgeWikiVaultError("目标路径已存在且不是目录")
    _ensure_within_target(vault, target)

    builder = KnowledgeWikiBuilder(db, user_id)
    await builder.build()
    files = builder.files

    actions: list[dict[str, str]] = []
    plan: list[tuple[Path, bytes, str]] = []
    created = updated = skipped = 0

    for relative_path in sorted(files.keys()):
        parts = _safe_relative_parts(relative_path)
        dest = _check_no_symlink_components(target, parts)
        _ensure_within_target(target, dest)
        content = files[relative_path]
        existing = _read_existing(dest)

        if existing is None:
            action = "created"
            created += 1
        elif _sha256(existing) == _sha256(content):
            action = "skipped"
            skipped += 1
        elif relative_path == _MANIFEST_NAME and _manifest_equivalent(existing, content):
            action = "skipped"
            skipped += 1
        else:
            action = "updated"
            updated += 1

        actions.append({"path": relative_path, "action": action})
        if action in {"created", "updated"}:
            plan.append((dest, content, action))

    stale = _count_stale(target, set(files.keys()))

    if not dry_run:
        for dest, content, _action in plan:
            _atomic_write(dest, content)

    return {
        "vault_dir": str(target),
        "dry_run": bool(dry_run),
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "stale": stale,
        "files": actions,
    }
