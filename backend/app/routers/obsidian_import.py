"""Obsidian 笔记导入路由。

处理 Obsidian 格式的 Markdown 文件和附件图片：
- 将附件图片保存到 data/uploads/images/
- 把 ![[image.png]] / ![[image.png|400]] / ![alt](relative/path.png) 替换为绝对 URL
"""
from __future__ import annotations

import re
import uuid
from pathlib import PurePosixPath
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from app.middleware.security import is_local_request
from app.utils.paths import ensure_data_dirs, get_user_images_dir
from app.routers.images import _detect_image_extension, _read_limited, _validate_image_content
from app.database import get_db
from app.config import settings
from app.auth import get_current_user
from app.models.user import User
from app.services.obsidian_sync_service import (
    VaultConflictError,
    VaultPathError,
    resolve_vault_conflict,
    sync_vault,
)
from app.services import obsidian_schedule_service as vault_schedule
from app.utils.demo_guard import ensure_not_locked_demo_account
from app.utils.error_safety import redact_sensitive_text
from app.services.knowledge_source_service import register_note_source
router = APIRouter()

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp", "bmp"}
MAX_MARKDOWN_SIZE = 5 * 1024 * 1024
MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024


def _ext_ok(name: str) -> bool:
    return name.rsplit(".", 1)[-1].lower() in ALLOWED_EXTENSIONS if "." in name else False


async def _save_attachment(file: UploadFile, user_id: int) -> tuple[str, str]:
    """Save a validated attachment image into the user's image dir and return (original_name, url)."""
    original = file.filename or "unknown.png"
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"不支持的附件格式: .{ext}")

    data = await _read_limited(file, MAX_ATTACHMENT_SIZE)
    detected_ext = _detect_image_extension(data)
    if detected_ext is None:
        raise HTTPException(status_code=400, detail=f"附件 {original} 不是有效图片")
    if ext in {"jpg", "jpeg"}:
        ext = "jpg"
    if detected_ext != ext:
        raise HTTPException(status_code=400, detail=f"附件 {original} 扩展名与实际内容不一致")
    _validate_image_content(data)

    ensure_data_dirs()
    filename = f"{uuid.uuid4().hex}.{ext}"
    # 按用户目录隔离存储，与 images 路由一致；下载端点按目录校验归属
    dest_dir = get_user_images_dir(user_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename
    dest.write_bytes(data)
    return original, f"/api/uploads/images/{user_id}/{filename}"


def _replace_image_refs(md: str, name_to_url: dict[str, str]) -> tuple[str, list[str]]:
    """Replace Obsidian image references with standard markdown URLs.

    Returns (new_content, warnings).
    """
    warnings: list[str] = []

    def _lookup(name: str) -> str | None:
        # exact match first
        if name in name_to_url:
            return name_to_url[name]
        # try basename (for "attachments/image.png")
        base = PurePosixPath(name).name
        if base in name_to_url:
            return name_to_url[base]
        return None

    # 1) Obsidian wikilink: ![[name]] or ![[name|width]]
    def _wiki_repl(m: re.Match) -> str:
        raw = m.group(1)
        name = raw.split("|")[0].strip()
        url = _lookup(name)
        if url is None:
            warnings.append(f"未找到附件: {name}")
            return m.group(0)
        return f"![{PurePosixPath(name).stem}]({url})"

    md = re.sub(r"!\[\[(.+?)]]", _wiki_repl, md)

    # 2) Standard markdown image with relative path: ![alt](path)
    def _md_repl(m: re.Match) -> str:
        alt = m.group(1)
        path = m.group(2)
        # skip absolute URLs
        if path.startswith(("http://", "https://", "/api/")):
            return m.group(0)
        url = _lookup(path)
        if url is None:
            # try basename
            base = PurePosixPath(path).name
            url = _lookup(base)
        if url is None:
            warnings.append(f"未找到附件: {path}")
            return m.group(0)
        return f"![{alt}]({url})"

    md = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", _md_repl, md)

    return md, warnings


@router.post("/import")
async def import_obsidian_note(
    md_file: UploadFile = File(...),
    attachments: list[UploadFile] = File(default=[]),
    title: str | None = Form(default=None),
    save_to_db: bool = Form(default=True, description="是否自动保存到笔记数据库"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """导入 Obsidian 笔记（.md 文件 + 附件图片）。"""
    md_name = md_file.filename or ""
    if not md_name.lower().endswith(".md"):
        raise HTTPException(status_code=400, detail="只支持导入 .md Markdown 文件")
    if len(attachments) > settings.MAX_OBSIDIAN_ATTACHMENTS:
        raise HTTPException(status_code=400, detail=f"单次最多导入 {settings.MAX_OBSIDIAN_ATTACHMENTS} 个附件")

    # Read markdown content
    raw = await _read_limited(
        md_file,
        MAX_MARKDOWN_SIZE,
        "Markdown 文件大小不能超过 5 MB",
    )
    try:
        md_content = raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            md_content = raw.decode("gbk")
        except UnicodeDecodeError:
            raise HTTPException(status_code=400, detail="无法解码 Markdown 文件，请使用 UTF-8 编码")

    # Determine title
    note_title = title
    if not note_title:
        fname = md_file.filename or "导入笔记"
        note_title = fname.rsplit(".", 1)[0] if "." in fname else fname

    # Save attachments and build mapping
    name_to_url: dict[str, str] = {}
    images_uploaded = 0
    for att in attachments:
        att_name = att.filename or ""
        if not _ext_ok(att_name):
            raise HTTPException(status_code=400, detail=f"不支持的附件格式: {att_name}")
        original, url = await _save_attachment(att, int(current_user.id))
        name_to_url[original] = url
        # also map basename in case of path prefix
        base = PurePosixPath(original).name
        if base != original:
            name_to_url[base] = url
        images_uploaded += 1

    # Replace references
    final_content, warnings = _replace_image_refs(md_content, name_to_url)

    # 自动保存到笔记数据库，避免图片已上传但笔记丢失
    note_id = None
    if save_to_db:
        from app.models.note import Note
        import json as _json
        note = Note(
            user_id=current_user.id,
            title=note_title,
            content=final_content,
            note_type="general",
            tags=_json.dumps(["obsidian-import"]),
        )
        db.add(note)
        await db.flush()
        if settings.KNOWLEDGE_V2_ENABLED:
            await register_note_source(db, user_id=int(current_user.id), note_id=int(note.id))
        await db.refresh(note)
        note_id = note.id

    return {
        "title": note_title,
        "content": final_content,
        "images_uploaded": images_uploaded,
        "warnings": warnings,
        "note_id": note_id,
        "saved_to_db": save_to_db,
    }


class VaultSyncRequest(BaseModel):
    vault_path: str


class VaultConflictResolutionRequest(BaseModel):
    strategy: Literal["keep_local", "use_vault"]


@router.get("/capabilities")
async def obsidian_capabilities(
    request: Request,
    current_user: User = Depends(get_current_user),
):
    """Report whether this deployment can accept server-side Vault paths."""
    del current_user
    allowed = bool((settings.OBSIDIAN_VAULT_ROOT or "").strip()) or (
        settings.ENVIRONMENT.lower() not in {"production", "prod"}
        and is_local_request(request)
    )
    return {"vault_sync": allowed, "file_import": True, "vault_schedules": vault_schedule.schedule_available()}


class VaultScheduleRequest(BaseModel):
    vault_ref: str
    interval_minutes: Literal[30, 60] = 60
    consent: Literal[True]


class VaultScheduleAction(BaseModel):
    action: Literal["pause", "resume", "run_now", "revoke", "set_interval"]
    interval_minutes: Literal[30, 60] | None = None


def require_vault_schedule() -> None:
    if not vault_schedule.schedule_available():
        raise HTTPException(503, "服务器未启用 Vault 定时同步")


@router.get("/sync-vault/schedules")
async def list_vault_schedules(
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    return await vault_schedule.list_schedules(db, current_user.id)


@router.post("/sync-vault/schedules", dependencies=[Depends(require_vault_schedule)])
async def enroll_vault_schedule(
    body: VaultScheduleRequest,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "配置外部 Vault 定时同步")
    if len(body.vault_ref) > 512:
        raise HTTPException(422, "Vault 相对路径过长")
    try:
        return await vault_schedule.enroll(db, current_user.id, body.vault_ref, body.interval_minutes)
    except VaultPathError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/sync-vault/schedules/{connection_id}/actions")
async def control_vault_schedule(
    connection_id: str, body: VaultScheduleAction,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "管理外部 Vault 定时同步")
    if body.action in {"resume", "run_now"}:
        require_vault_schedule()
    return await vault_schedule.control(db, current_user.id, connection_id, body.action, body.interval_minutes)


@router.post("/sync-vault")
async def sync_obsidian_vault(
    body: VaultSyncRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """对本地 Obsidian vault 做增量同步（决策 D6：监听式导入的拉取实现）。

    以 vault 相对路径为幂等键：新文件创建、变化更新、未变跳过；
    同步的笔记自动挂概念图。生产环境或非本机访问时需配置 OBSIDIAN_VAULT_ROOT 白名单。
    """
    ensure_not_locked_demo_account(current_user, "触发外部 Vault 同步")
    try:
        stats = await sync_vault(
            db, int(current_user.id), body.vault_path,
            local_request=is_local_request(request),
        )
    except VaultPathError as exc:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(exc)) from exc
    return stats


@router.post("/sync-vault/conflicts/{note_id}/resolve")
async def resolve_obsidian_vault_conflict(
    note_id: int,
    body: VaultConflictResolutionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Resolve a stored pull conflict without writing anything back to Vault."""
    try:
        return await resolve_vault_conflict(
            db,
            int(current_user.id),
            note_id,
            body.strategy,
        )
    except VaultConflictError as exc:
        raise HTTPException(status_code=404, detail="未找到待解决的 Vault 冲突") from exc
