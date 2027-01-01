"""问答洞见 / PDF 裁边 / 金句卡 / 阅读蒸馏路由（自 materials.py 拆出，切片 2：纯搬移，行为零变更）。"""
import asyncio
import json
from fastapi import Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional
from ..auth import get_current_user
from ..database import get_db
from ..models.highlight import MaterialHighlight
from ..models.material import Material
from ..models.user import User
from ..services import insight_service, quote_card as quote_card_service
from ..utils import pdf_crop
from ..utils.ownership import get_owned_row
from ..utils.paths import from_repo_relative

from fastapi import APIRouter

router = APIRouter()


# ---------------------------------------------------------------------------
# 问答洞见 / PDF 裁边数据 / 金句卡
# ---------------------------------------------------------------------------


class InsightCreate(BaseModel):
    """手动沉淀一条洞见：答案必填，问题可选。"""

    answer: str = Field(min_length=1, max_length=8000)
    question: Optional[str] = Field(default=None, max_length=2000)
    chapter_id: Optional[int] = None


async def _owned_material(db: AsyncSession, material_id: int, user_id: int) -> Material:
    """按 owner 取资料，别人的资料按不存在处理（404）。"""
    return await get_owned_row(
        db, Material, material_id, user_id, not_found_detail="资料不存在"
    )


@router.get("/{material_id}/insights")
async def list_material_insights(
    material_id: int,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """本资料下的问答洞见，按时间倒序。"""
    await _owned_material(db, material_id, int(current_user.id))
    rows = await insight_service.list_insights(
        db, user_id=int(current_user.id), material_id=material_id, limit=limit
    )
    return {"items": [insight_service.insight_to_dict(row) for row in rows], "total": len(rows)}


@router.post("/{material_id}/insights", status_code=201)
async def create_material_insight(
    material_id: int,
    body: InsightCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """把一段回答手动沉淀成洞见（同一段内容重复提交不会产生第二条）。"""
    await _owned_material(db, material_id, int(current_user.id))
    row = await insight_service.save_insight(
        db,
        user_id=int(current_user.id),
        material_id=material_id,
        answer=body.answer,
        question=body.question,
        chapter_id=body.chapter_id,
        kind="manual",
    )
    if row is None:
        raise HTTPException(status_code=400, detail="内容为空")
    await db.commit()
    return insight_service.insight_to_dict(row)


@router.delete("/insights/{insight_id}", status_code=204)
async def delete_material_insight(
    insight_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除一条洞见；别人的洞见按不存在处理（404）。"""
    deleted = await insight_service.delete_insight(
        db, user_id=int(current_user.id), insight_id=insight_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="洞见不存在")
    await db.commit()
    return Response(status_code=204)


@router.get("/{material_id}/page-crops")
async def get_material_page_crops(
    material_id: int,
    refresh: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PDF 每页裁边框；首次请求时算一次并落库，之后直接读缓存。"""
    material = await _owned_material(db, material_id, int(current_user.id))
    if not pdf_crop.page_crops_enabled():
        return {"enabled": False, "pages": {}}

    crops = {} if refresh else pdf_crop.parse_crops(material.page_crop_json)
    if refresh or not crops:
        if (material.file_type or "").lower() != "pdf":
            return {"enabled": True, "pages": {}}
        path = from_repo_relative(material.file_path) if material.file_path else None
        if path is None or not path.is_file():
            return {"enabled": True, "pages": {}}
        crops = await asyncio.to_thread(pdf_crop.detect_page_crops, path)
        serialized = pdf_crop.serialize_crops(crops)
        if serialized:
            material.page_crop_json = serialized
            await db.commit()
    return {"enabled": True, "pages": crops, "page_count": material.page_count}


@router.get("/highlights/{highlight_id}/card.png")
async def get_highlight_quote_card(
    highlight_id: int,
    theme: str = "amber",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """把一条高亮渲染成 1080×1440 金句卡 PNG。"""
    highlight = await db.scalar(
        select(MaterialHighlight).where(
            MaterialHighlight.id == highlight_id,
            MaterialHighlight.user_id == int(current_user.id),
        )
    )
    if highlight is None:
        raise HTTPException(status_code=404, detail="高亮不存在")
    material = await db.get(Material, highlight.material_id)
    source = (material.title if material else "") or "《未命名资料》"
    page_label = ""
    locator = highlight.locator
    if locator:
        try:
            payload = json.loads(locator)
            page_no = payload.get("p")
            if isinstance(page_no, int) and page_no > 0:
                page_label = f"第 {page_no} 页"
        except (ValueError, TypeError):
            page_label = ""
    if not page_label:
        page_label = (highlight.note or "").strip()[:24]

    try:
        png = await asyncio.to_thread(
            quote_card_service.render_quote_card,
            quote=highlight.quote,
            source=f"《{source}》{(' · ' + page_label) if page_label else ''}",
            theme=theme,
            date_label=highlight.created_at.strftime("%Y-%m-%d") if highlight.created_at else "",
        )
    except ValueError:
        raise HTTPException(status_code=400, detail="高亮内容为空，无法生成卡片")
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/{material_id}/distillation")
async def get_material_distillation_overview(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return silently distilled book, chapter, and exam playbooks for an owned material."""
    from sqlalchemy import select as sa_select
    from app.models.material_distillation import MaterialDistillation
    from app.services.material_distillation_service import (
        extract_difficulty_profile,
        get_legacy_distillation_upgrade_status,
        get_material_distillation_progress,
        prefer_current_extractor_version_order,
        resolve_material_difficulty_profile,
    )
    from app.utils.utc import to_utc_iso

    material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    rows = list((await db.scalars(
        sa_select(MaterialDistillation)
        .where(
            MaterialDistillation.user_id == int(current_user.id),
            MaterialDistillation.material_id == int(material.id),
            MaterialDistillation.status.notin_(("reverted", "disabled")),
        )
        .order_by(
            prefer_current_extractor_version_order(),
            MaterialDistillation.updated_at.desc(),
            MaterialDistillation.id.desc(),
        )
    )).all())
    book = None
    document = None
    exam = None
    chapters = []
    seen_ch: set[int] = set()
    for r in rows:
        item_payload = r.payload_json or {}
        item_dp = extract_difficulty_profile(item_payload)
        item = {
            "id": int(r.id),
            "scope": r.scope,
            "chapter_id": r.chapter_id,
            "extractor_version": r.extractor_version,
            "status": r.status,
            "summary_index": r.summary_index,
            "payload": item_payload,
            "difficulty_profile": item_dp,
            "updated_at": to_utc_iso(r.updated_at),
        }
        if r.scope == "book" and book is None:
            book = item
        elif r.scope == "document" and document is None:
            document = item
        elif r.scope == "exam" and exam is None:
            exam = item
        elif r.scope == "chapter" and r.chapter_id is not None and int(r.chapter_id) not in seen_ch:
            seen_ch.add(int(r.chapter_id))
            chapters.append(item)

    top_difficulty_profile = resolve_material_difficulty_profile(
        book_payload=(book["payload"] if book else None),
        document_payload=(document["payload"] if document else None),
        chapter_payloads=[ch["payload"] for ch in chapters],
    )

    progress = await get_material_distillation_progress(
        db,
        int(current_user.id),
        int(material.id),
        material=material,
    )
    upgrade_status = await get_legacy_distillation_upgrade_status(
        db,
        int(current_user.id),
        material_id=int(material.id),
    )
    return {
        "material_id": int(material.id),
        "title": material.title,
        "ready": bool(book or document or exam or chapters),
        "difficulty_profile": top_difficulty_profile,
        "book": book,
        "document": document,
        "exam": exam,
        "chapters": chapters,
        "progress": progress,
        "upgrade_info": {
            "current_version": upgrade_status["current_version"],
            "has_legacy_upgrade": bool(upgrade_status["has_legacy_upgrades"]),
            "legacy_item_count": int(upgrade_status["legacy_item_count"]),
            "protected_human_confirmed_count": int(upgrade_status["protected_human_confirmed_count"]),
            "estimated_total_tokens": int(upgrade_status["estimated_total_tokens"]),
            "is_upgrading": bool(upgrade_status["is_upgrading"]),
            "running_count": int(upgrade_status["running_count"]),
            "queued_count": int(upgrade_status["queued_count"]),
            "queued_or_running_count": int(upgrade_status["queued_or_running_count"]),
            "upgrade_percent": int(upgrade_status["upgrade_percent"]),
        },
    }


class MaterialDistillationTriggerBody(BaseModel):
    chapter_id: Optional[int] = None


@router.post("/{material_id}/distillation/trigger")
async def trigger_material_distillation(
    material_id: int,
    body: Optional[MaterialDistillationTriggerBody] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Prioritize distilling a specific chapter (Priority 0) or kick off whole-book/exam distillation."""
    from sqlalchemy import select as sa_select
    from ..models.material import Chapter
    from ..services.material_service import MaterialService
    from app.services.coach_idle_digest_worker import trigger_idle_digest_wakeup
    from app.services.doc_role_service import effective_role
    from app.services.material_distillation_service import (
        content_hash as _trig_hash,
        queue_book_background_chapters,
        queue_chapter_distillation,
    )

    material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    uid = int(current_user.id)
    target_chapter_id = body.chapter_id if body is not None else None
    queued_count = 0

    if target_chapter_id is not None:
        ch = await db.scalar(
            sa_select(Chapter).where(
                Chapter.id == int(target_chapter_id),
                Chapter.material_id == int(material.id),
            )
        )
        if ch is None:
            raise HTTPException(status_code=404, detail="章节不存在")
        ch_text = str(ch.content or "").strip()
        if ch.content_status == "scanned" and len(ch_text) < 40:
            raise HTTPException(status_code=400, detail="当前章节为纯扫描页，请先执行 OCR 提取文字")
        if len(ch_text) < 40 and ch.page_start is not None and ch.page_end is not None:
            try:
                service = MaterialService(db)
                hydrated = await service.ensure_chapter_content(int(material.id), int(ch.id), uid)
                ch_text = str(hydrated.get("content") or "").strip()
            except Exception:
                ch_text = str(ch.content or "").strip()
        s_hash = _trig_hash(ch_text) if len(ch_text) >= 40 else ""
        if await queue_chapter_distillation(
            db,
            uid,
            int(material.id),
            int(ch.id),
            source_hash_val=s_hash,
            priority=0,
            force_retry=True,
            force_worthy=True,
        ):
            queued_count += 1
        queued_count += await queue_book_background_chapters(
            db,
            uid,
            int(material.id),
            exclude_chapter_ids=(int(ch.id),),
            initial_delay_seconds=2,
            stagger_seconds=0,
        )
        await db.commit()
        trigger_idle_digest_wakeup("distill_chapter_trigger")
    elif effective_role(material) == "exam" and (material.content or "").strip():
        from app.services.exam_distillation_service import queue_exam_distillation
        if await queue_exam_distillation(
            db,
            uid,
            int(material.id),
            source_hash_val=_trig_hash(material.content),
            force_retry=True,
        ):
            queued_count += 1
        await db.commit()
        trigger_idle_digest_wakeup("distill_exam_trigger")
    else:
        queued_count += await queue_book_background_chapters(
            db,
            uid,
            int(material.id),
            initial_delay_seconds=0,
            stagger_seconds=0,
            force_retry=True,
            force_worthy=True,
        )
        await db.commit()
        trigger_idle_digest_wakeup("distill_book_trigger")

    overview = await get_material_distillation_overview(material_id, db=db, current_user=current_user)
    return {
        **overview,
        "queued_count": queued_count,
    }


@router.post("/{material_id}/distillation/cancel")
async def cancel_material_distillation_endpoint(
    material_id: int,
    body: Optional[MaterialDistillationTriggerBody] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Cancel pending or in-flight background distillation jobs for a material or chapter."""
    from app.services.material_distillation_service import cancel_material_distillation

    material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    target_chapter_id = body.chapter_id if body is not None else None
    res = await cancel_material_distillation(
        db,
        int(current_user.id),
        int(material.id),
        chapter_id=target_chapter_id,
    )
    await db.commit()
    overview = await get_material_distillation_overview(material_id, db=db, current_user=current_user)
    return {
        **overview,
        "cancelled_count": int(res.get("cancelled_count") or 0),
    }


@router.post("/{material_id}/distillation/disable")
async def disable_material_distillation_endpoint(
    material_id: int,
    body: Optional[MaterialDistillationTriggerBody] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Disable/clear already-completed distillation results so Coach/quiz stop using them."""
    from app.services.material_distillation_service import disable_material_distillation

    material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    target_chapter_id = body.chapter_id if body is not None else None
    res = await disable_material_distillation(
        db,
        int(current_user.id),
        int(material.id),
        chapter_id=target_chapter_id,
    )
    await db.commit()
    overview = await get_material_distillation_overview(material_id, db=db, current_user=current_user)
    return {
        **overview,
        "cancelled_count": int(res.get("cancelled_count") or 0),
        "disabled_count": int(res.get("disabled_count") or 0),
    }


@router.get("/{material_id}/distillation/export-skill")
async def export_material_distillation_skill(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Export the material's silently distilled knowledge/playbook as a portable Agent Skills SKILL.md."""
    from fastapi.responses import PlainTextResponse
    from app.services.material_distillation_service import export_material_distillation_skill_md

    overview = await get_material_distillation_overview(material_id, db=db, current_user=current_user)
    if not overview["ready"]:
        # Kickstart priority background distillation so the user doesn't wait in vain.
        try:
            material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
            from app.services.coach_idle_digest_worker import trigger_idle_digest_wakeup
            from app.services.doc_role_service import effective_role
            from app.services.material_distillation_service import (
                content_hash as _exp_hash,
                queue_book_background_chapters,
            )
            if effective_role(material) == "exam" and (material.content or "").strip():
                from app.services.exam_distillation_service import queue_exam_distillation
                await queue_exam_distillation(
                    db, int(current_user.id), int(material.id),
                    source_hash_val=_exp_hash(material.content),
                )
            else:
                await queue_book_background_chapters(
                    db, int(current_user.id), int(material.id),
                    initial_delay_seconds=0, stagger_seconds=10,
                )
            await db.commit()
            trigger_idle_digest_wakeup("distill_export_kickstart")
        except Exception:
            await db.rollback()
        raise HTTPException(status_code=404, detail="已为你加入后台静默蒸馏队列，通常几十秒即可完成，请稍后再点导出")
    chapter_items = [
        {"chapter_id": c["chapter_id"], "status": c["status"], "concepts": (c.get("payload") or {}).get("concepts") or []}
        for c in overview["chapters"]
    ]
    md = export_material_distillation_skill_md(
        overview["title"],
        book_distill=overview["book"],
        document_distill=overview.get("document"),
        chapter_distills=chapter_items,
        exam_distill=overview["exam"],
    )
    return PlainTextResponse(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="material-{material_id}-SKILL.md"'},
    )
