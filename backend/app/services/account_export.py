"""U3 bounded ZIP export with a durable job and owner-checked DB snapshot."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import shutil
import time
import unicodedata
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, select, text
from app.config import settings
from app.database import Base, async_session_maker
from app.models.account_export import AccountExport
from app.models.daily_plan import DailyPlan
from app.models.highlight import MaterialHighlight
from app.models.material import Material
from app.models.note import Note
from app.models.period_plan import PeriodPlan
from app.models.question import WrongQuestion
from app.models.reading_state import MaterialReadingProgress
from app.models.user import User
from app.services.account_data_graph import (
    EXPORT_DENY_COLUMNS, EXPORT_EXCLUDED_TABLES, OwnershipError,
    audit_ownership, audit_schema, classification_map, owner_predicate,
    redact_export_json, secret_columns_without_policy,
)
from app.services.knowledge_wiki_service import write_knowledge_wiki_zip
from app.services.background_runner import BackgroundTaskRunner
from app.services.notification_service import record_notification
from app.utils.paths import from_repo_relative, get_data_dir, get_uploads_dir, get_user_images_dir
from app.utils.utc import utc_now_db, to_utc_iso

logger = logging.getLogger(__name__)
account_export_runner = BackgroundTaskRunner("account-export", max_concurrency=2)

STUDY_VAULT_VERSION = 1
STUDY_VAULT_MAX_ROWS = 20_000
MATERIAL_CONTENT_MAX_CHARS = 200_000
# 学习数据包只包含可带走的个人学习内容；账号/配置/凭据由 account 导出负责。
STUDY_VAULT_TABLES = (
    ("materials", Material),
    ("material_highlights", MaterialHighlight),
    ("notes", Note),
    ("wrong_questions", WrongQuestion),
    ("daily_plans", DailyPlan),
    ("period_plans", PeriodPlan),
    ("material_reading_progress", MaterialReadingProgress),
)


def export_root() -> Path:
    return get_data_dir() / "exports"


def export_file_path(user_id: int, job_id: int) -> Path:
    if int(user_id) <= 0 or int(job_id) <= 0:
        raise OwnershipError("invalid export identifiers")
    return export_root() / str(int(user_id)) / f"export-{int(job_id)}.zip"


def validated_export_file(user_id: int, job_id: int) -> Path:
    root = export_root().resolve()
    path = export_file_path(user_id, job_id)
    if not path.resolve(strict=False).is_relative_to(root) or path.is_symlink():
        raise OwnershipError("export path outside allowed root")
    if path.exists() and not path.is_file():
        raise OwnershipError("export not a regular file")
    return path


def safe_upload_path(value: str | Path) -> Path:
    source = from_repo_relative(str(value))
    resolved = source.resolve(strict=False)
    uploads = get_uploads_dir().resolve()
    if not resolved.is_relative_to(uploads) or resolved == uploads:
        raise OwnershipError("material path outside uploads root")
    while source != source.parent:
        if source.is_symlink():
            raise OwnershipError("symlink inside uploaded path")
        if source.resolve(strict=False) == uploads:
            break
        source = source.parent
    if not resolved.is_file():
        raise OwnershipError("material source file missing")
    return resolved


def _serialize(value: Any) -> Any:
    if isinstance(value, datetime):
        return to_utc_iso(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"base64": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, (list, dict)):
        return redact_export_json(value)
    return value


def sanitized_row(row, table_name: str) -> dict:
    result = {}
    for name, value in row._mapping.items():
        if f"{table_name}.{name}" in EXPORT_DENY_COLUMNS:
            result[name] = "***"
        elif isinstance(value, str) and (
            name.endswith("payload") or name.endswith("metadata")
            or name.endswith("settings") or name.endswith("config")
        ):
            try:
                result[name] = json.dumps(redact_export_json(json.loads(value)), ensure_ascii=False)
            except (ValueError, TypeError):
                result[name] = "***"
        else:
            result[name] = _serialize(value)
    return result


def safe_filename(title: str) -> str:
    name = unicodedata.normalize("NFC", title or "untitled")
    name = "".join("_" if ch in '/\\:\x00' or ord(ch) < 32 or ord(ch) == 127
                   else ch for ch in name).strip(" .")[:80].strip(" .")
    return name if name and name not in (".", "..") else "untitled"


def note_markdown(note: Note) -> bytes:
    try:
        tags = json.loads(note.tags or "[]")
        if not isinstance(tags, list):
            tags = []
    except (ValueError, TypeError):
        tags = []
    data = {
        "title": note.title or "",
        "tags": tags,
        "created_at": to_utc_iso(note.created_at) if note.created_at else None,
        "updated_at": to_utc_iso(note.updated_at) if note.updated_at else None,
    }
    # Valid JSON scalars are also safe YAML front matter values.
    header = "---\n" + "".join(
        f"{key}: {json.dumps(value, ensure_ascii=False)}\n" for key, value in data.items()
    ) + "---\n\n"
    return (header + (note.content or "")).encode("utf-8")


def zip_disk_file(archive: zipfile.ZipFile, src: Path, member: str, budget) -> None:
    if src.is_symlink() or not src.is_file():
        raise OwnershipError("unsafe or missing file")
    budget(src.stat().st_size)
    with src.open("rb") as input_file, archive.open(member, "w") as output_file:
        shutil.copyfileobj(input_file, output_file, 1024 * 1024)


async def write_zip(db, user_id: int, destination: Path) -> tuple[int, dict]:
    """Stream table JSONL from a single DB snapshot, without loading it in memory."""
    dialect = db.bind.dialect.name
    if dialect == "postgresql":
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
    else:
        await db.execute(text("SELECT 1"))
    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise OwnershipError("user disabled during export")
    if secret_columns_without_policy():
        raise OwnershipError("sensitive export fields missing policy")
    conn = await db.connection()
    physical = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
    audit_schema(physical)
    report = await audit_ownership(db, user_id)
    started = time.monotonic()
    bytes_seen = 0

    def budget(size):
        nonlocal bytes_seen
        bytes_seen += size
        if bytes_seen > settings.ACCOUNT_EXPORT_MAX_BYTES:
            raise OwnershipError("export_size_limit_exceeded")
        if time.monotonic() - started > settings.ACCOUNT_EXPORT_MAX_SECONDS:
            raise OwnershipError("export_time_limit_exceeded")

    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    manifest = {
        "format_version": 1, "app_version": settings.APP_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "user_id": int(user_id), "username": user.username,
        "tables": {}, "files": {"materials": 0, "images": 0, "material_assets": 0},
    }
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        archive.writestr("README.txt", (
            "启问 Maieutor 数据导出 / Your account data export\n"
            "data: database records (JSON Lines), notes: Markdown files\n"
            "files/materials: original uploads; files/images: your images\n"
            "不包含系统密码、登录令牌和 API Key。\n"
            "Passwords, login tokens and API keys are excluded.\n"
            "你手动输入的聊天、笔记内容仍会包含在导出里，请妥善保管。\n"
            "Any text you supplied to chats or notes is included; protect this archive.\n"
        ))
        for name, info in sorted(classification_map().items()):
            if info.kind == "global" or name in {"account_events", "review_schedule_merge_audit"}:
                continue
            if name in EXPORT_EXCLUDED_TABLES:
                continue
            table = Base.metadata.tables[name]
            count = 0
            async_rows = await db.stream(select(table).where(owner_predicate(table, user_id)))
            with archive.open(f"data/{name}.jsonl", "w") as output:
                async for row in async_rows:
                    data = (json.dumps(sanitized_row(row, name), ensure_ascii=False, default=str) + "\n").encode()
                    budget(len(data))
                    output.write(data)
                    count += 1
            manifest["tables"][name] = count
            if count != report[name]["rows_for_user"]:
                raise OwnershipError(f"export row count changed: {name}")
        rows = await db.stream(select(Material.id, Material.file_path).where(
            Material.user_id == user_id, Material.file_path.is_not(None)))
        async for item_id, path_value in rows:
            source = safe_upload_path(path_value)
            zip_disk_file(archive, source,
                          f"files/materials/{item_id}-{safe_filename(source.name)}", budget)
            manifest["files"]["materials"] += 1
        material_ids = await db.stream_scalars(select(Material.id).where(Material.user_id == user_id))
        async for item_id in material_ids:
            assets = get_uploads_dir() / "material_assets" / str(int(item_id))
            if assets.parent.is_symlink() or assets.is_symlink():
                raise OwnershipError("linked material assets directory")
            for source in assets.rglob("*"):
                budget(0)
                if source.is_symlink():
                    raise OwnershipError("linked material asset")
                if source.is_file():
                    source = safe_upload_path(source)
                    relative = source.relative_to(assets.resolve()).as_posix()
                    zip_disk_file(archive, source,
                                  f"files/material_assets/{item_id}/{relative}", budget)
                    manifest["files"]["material_assets"] += 1
        images_dir = get_user_images_dir(user_id)
        if images_dir.exists():
            if images_dir.is_symlink():
                raise OwnershipError("linked user images directory")
            for source in sorted(images_dir.rglob("*")):
                if source.is_symlink():
                    raise OwnershipError("linked image in upload tree")
                if source.is_file():
                    rel = source.relative_to(images_dir)
                    arc = "files/images/" + "/".join(safe_filename(x) for x in rel.parts)
                    zip_disk_file(archive, source, arc, budget)
                    manifest["files"]["images"] += 1
        notes = await db.stream(select(Note).where(Note.user_id == user_id).order_by(Note.id))
        names = set()
        async for note in notes.scalars():
            stem = safe_filename(note.title or "untitled")
            name = stem
            nth = 1
            while name.casefold() in names:
                nth += 1
                name = f"{stem[:70]} ({nth})"
            names.add(name.casefold())
            content = note_markdown(note)
            budget(len(content))
            archive.writestr(f"notes/{name}.md", content)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return destination.stat().st_size, manifest


def study_vault_row(row, table_name: str) -> dict:
    data = sanitized_row(row, table_name)
    if table_name == "materials":
        content = data.get("content")
        truncated = isinstance(content, str) and len(content) > MATERIAL_CONTENT_MAX_CHARS
        if truncated:
            data["content"] = content[:MATERIAL_CONTENT_MAX_CHARS]
        data["content_truncated"] = truncated
    return data


async def write_study_vault_zip(db, user_id: int, destination: Path) -> tuple[int, dict]:
    """导出单个用户可带走的学习资料、笔记与进度，按表最多 20000 行。"""
    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise OwnershipError("user disabled during export")
    started = time.monotonic()
    bytes_seen = 0

    def budget(size: int) -> None:
        nonlocal bytes_seen
        bytes_seen += size
        if bytes_seen > settings.ACCOUNT_EXPORT_MAX_BYTES:
            raise OwnershipError("export_size_limit_exceeded")
        if time.monotonic() - started > settings.ACCOUNT_EXPORT_MAX_SECONDS:
            raise OwnershipError("export_time_limit_exceeded")

    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    truncated: list[str] = []
    manifest = {
        "kind": "study_vault",
        "version": STUDY_VAULT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": counts,
        "truncated": truncated,
    }
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        for name, model in STUDY_VAULT_TABLES:
            table = model.__table__
            rows = await db.stream(
                select(table).where(table.c.user_id == int(user_id)).order_by(table.c.id)
            )
            count = 0
            cut = False
            with archive.open(f"{name}.json", "w") as output:
                output.write(b"[")
                try:
                    async for row in rows:
                        if count >= STUDY_VAULT_MAX_ROWS:
                            cut = True
                            break
                        encoded = json.dumps(
                            study_vault_row(row, name), ensure_ascii=False, default=str
                        ).encode("utf-8")
                        if count:
                            output.write(b",")
                            budget(1)
                        output.write(encoded)
                        budget(len(encoded))
                        count += 1
                finally:
                    await rows.close()
                output.write(b"]")
            counts[name] = count
            if cut:
                truncated.append(name)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return destination.stat().st_size, manifest


def export_archive_kind(path: Path) -> str:
    """读取 manifest 判断导出类型，供下载文件名使用。"""
    try:
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        if isinstance(manifest, dict):
            kind = manifest.get("kind")
            if kind == "study_vault":
                return "study_vault"
            if kind == "knowledge_wiki":
                return "knowledge_wiki"
    except (KeyError, ValueError, OSError, zipfile.BadZipFile):
        pass
    return "account"


async def run_export_job(job_id: int, user_id: int, *, factory=None, kind: str = "account") -> None:
    factory = factory or async_session_maker
    path = validated_export_file(user_id, job_id)
    temp = path.with_suffix(f".{uuid.uuid4().hex}.partial")
    try:
        async with factory() as db:
            job = await db.get(AccountExport, job_id)
            user = await db.get(User, user_id)
            if not job or job.user_id != user_id or job.status != "pending" or not user or not user.is_active:
                return
            job.status = "running"
            await db.commit()
        async with factory() as db:
            try:
                if kind == "study_vault":
                    size, _ = await write_study_vault_zip(db, user_id, temp)
                elif kind == "knowledge_wiki":
                    size, _ = await write_knowledge_wiki_zip(db, user_id, temp)
                else:
                    size, _ = await write_zip(db, user_id, temp)
            finally:
                await db.rollback()
        async with factory() as db:
            from app.services.account_service import lock_account_writes
            await lock_account_writes(db)
            job = await db.get(AccountExport, job_id)
            user = await db.get(User, user_id)
            if not job or job.status != "running" or not user or not user.is_active:
                raise OwnershipError("account disabled before publication")
            if shutil.disk_usage(path.parent).free < size + 4 * 1024 * 1024:
                raise OwnershipError("insufficient_export_disk_space")
            os.replace(temp, path)
            job.status = "ready"
            job.file_path = str(path)
            job.size_bytes = size
            job.finished_at = utc_now_db()
            job.expires_at = job.finished_at + timedelta(hours=settings.ACCOUNT_EXPORT_RETENTION_HOURS)
            if kind == "study_vault":
                title = "学习数据包导出已完成"
            elif kind == "knowledge_wiki":
                title = "知识 Wiki 导出已完成"
            else:
                title = "数据导出已完成"
            await record_notification(
                db, user_id, kind="account", title=title,
                body=f"{settings.ACCOUNT_EXPORT_RETENTION_HOURS} 小时内可以在 设置 → 账号 里下载。",
                route="/settings?section=account", action_label="去下载",
                dedupe_key=f"account-export:{job_id}", source_type="account_export", source_id=str(job_id),
            )
            await db.commit()
    except BaseException as exc:
        temp.unlink(missing_ok=True)
        if isinstance(exc, asyncio.CancelledError):
            raise
        logger.warning("Account export failed id=%s error_type=%s", job_id, type(exc).__name__)
        async with factory() as db:
            job = await db.get(AccountExport, job_id)
            if job and job.user_id == user_id and job.status in ("pending", "running"):
                job.status = "failed"
                job.error = type(exc).__name__[:80]
                job.finished_at = utc_now_db()
                user = await db.get(User, user_id)
                if user and user.is_active:
                    await record_notification(
                        db, user_id, kind="account", title="数据导出失败，请稍后重试。",
                        route="/settings?section=account", dedupe_key=f"account-export:{job_id}",
                        source_type="account_export", source_id=str(job_id),
                    )
                await db.commit()


async def cleanup_exports(*, factory=None, restart_recovery: bool = False) -> None:
    factory = factory or async_session_maker
    async with factory() as db:
        now = utc_now_db()
        expired = (await db.scalars(select(AccountExport).where(
            AccountExport.status == "ready", AccountExport.expires_at <= now
        ))).all()
        for job in expired:
            validated_export_file(job.user_id, job.id).unlink(missing_ok=True)
            job.status = "expired"
            job.file_path = None
        if restart_recovery:
            # Another app worker may still own a fresh job. Only stale jobs
            # older than the maximum allowed export duration can be reclaimed.
            stuck = (await db.scalars(select(AccountExport).where(
                AccountExport.status.in_(("pending", "running")),
                AccountExport.created_at < now - timedelta(seconds=settings.ACCOUNT_EXPORT_MAX_SECONDS),
            ))).all()
            for job in stuck:
                job.status = "failed"
                job.error = "ProcessRestarted"
                job.finished_at = now
        await db.commit()
