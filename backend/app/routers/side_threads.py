"""Owner-scoped API for temporary side-thread term clarifications and Anki conversion."""
from __future__ import annotations

import json
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.chat import ChatConversation
from app.models.material import Material
from app.models.side_thread import ChatSideThread
from app.models.user import User
from app.services.side_thread_service import (
    MAX_SIDE_MESSAGES,
    convert_side_thread_to_anki,
    distill_side_thread,
    generate_side_reply,
    serialize_side_thread,
    stream_side_reply,
)
from app.utils.ai_errors import classify_ai_failure
from app.utils.ownership import get_owned_row
from app.utils.utc import to_utc_iso, utc_now_db

router = APIRouter()


class SideThreadCreate(BaseModel):
    term: str = Field(min_length=1, max_length=200)
    source_excerpt: str | None = Field(default=None, max_length=2000)
    conversation_id: int | None = Field(default=None, ge=1)
    material_id: int | None = Field(default=None, ge=1)
    inject_main_context: bool = True


class SideThreadAskBody(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    prefer_fast: bool = False


class SideThreadSettleBody(BaseModel):
    status: str = Field(default="resolved", pattern="^(resolved|needs_review)$")
    inject_main_context: bool | None = None


class SideThreadPatchBody(BaseModel):
    inject_main_context: bool | None = None
    status: str | None = Field(default=None, pattern="^(open|resolved|needs_review|dismissed)$")
    anki_dismissed: bool | None = None


class SideThreadAnkiBody(BaseModel):
    front: str | None = Field(default=None, max_length=4000)
    back: str | None = Field(default=None, max_length=8000)
    tags: str | None = Field(default=None, max_length=250)


@router.get("")
async def list_side_threads(
    conversation_id: int | None = Query(default=None, ge=1),
    pending_anki: bool = Query(default=False),
    status: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    uid = int(current_user.id)
    query = select(ChatSideThread).where(ChatSideThread.user_id == uid)
    if conversation_id is not None:
        query = query.where(ChatSideThread.conversation_id == conversation_id)
    if status:
        query = query.where(ChatSideThread.status == status)
    if pending_anki:
        query = query.where(
            ChatSideThread.status.in_(("resolved", "needs_review")),
            ChatSideThread.anki_card_id.is_(None),
            ChatSideThread.anki_dismissed.is_(False),
            ChatSideThread.resolution_summary.is_not(None),
        )
    rows = (await db.scalars(query.order_by(ChatSideThread.updated_at.desc()).limit(limit))).all()
    return {"items": [serialize_side_thread(row) for row in rows]}


@router.post("", status_code=201)
async def create_side_thread(
    body: SideThreadCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    uid = int(current_user.id)
    term = body.term.strip()
    if not term:
        raise HTTPException(status_code=422, detail="概念或术语不能为空")

    if body.conversation_id is not None:
        await get_owned_row(db, ChatConversation, body.conversation_id, uid, not_found_detail="对话不存在")
    if body.material_id is not None:
        await get_owned_row(db, Material, body.material_id, uid, not_found_detail="资料不存在")

    now = utc_now_db()
    row = ChatSideThread(
        user_id=uid,
        conversation_id=body.conversation_id,
        material_id=body.material_id,
        term=term,
        source_excerpt=(body.source_excerpt or "").strip()[:1500] or None,
        messages_json=[],
        status="open",
        inject_main_context=body.inject_main_context,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return serialize_side_thread(row)


@router.post("/{thread_id}/messages")
async def ask_side_thread(
    thread_id: int,
    body: SideThreadAskBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    uid = int(current_user.id)
    row = await get_owned_row(db, ChatSideThread, thread_id, uid, not_found_detail="临时追问记录不存在")
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="提问内容不能为空")

    existing = list(row.messages_json) if isinstance(row.messages_json, list) else []
    if len(existing) >= MAX_SIDE_MESSAGES:
        raise HTTPException(status_code=400, detail="当前临时小窗轮数已达上限，请沉淀总结或新开一个小窗")

    try:
        reply_text, model_label = await generate_side_reply(
            db, uid, row, question, prefer_fast=body.prefer_fast,
        )
    except Exception as exc:
        failure = classify_ai_failure(exc)
        status_code = 400 if failure.configuration else 502
        raise HTTPException(
            status_code=status_code,
            detail={
                "code": failure.code,
                "message": failure.message,
                "action": failure.action,
                "upstream_status": failure.upstream_status,
            },
        ) from exc

    now = utc_now_db()
    stamp = to_utc_iso(now)
    existing.append({"role": "user", "content": question, "created_at": stamp})
    existing.append({"role": "assistant", "content": reply_text, "created_at": stamp, "model": model_label})
    row.messages_json = existing
    if row.status in ("dismissed", "resolved", "needs_review"):
        row.status = "open"
    row.updated_at = now
    await db.commit()
    await db.refresh(row)
    return serialize_side_thread(row)


@router.post("/{thread_id}/messages/stream")
async def ask_side_thread_stream(
    thread_id: int,
    body: SideThreadAskBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    uid = int(current_user.id)
    row = await get_owned_row(db, ChatSideThread, thread_id, uid, not_found_detail="临时追问记录不存在")
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="提问内容不能为空")

    existing = list(row.messages_json) if isinstance(row.messages_json, list) else []
    if len(existing) >= MAX_SIDE_MESSAGES:
        raise HTTPException(status_code=400, detail="当前临时小窗轮数已达上限，请沉淀总结或新开一个小窗")

    thread_snapshot = SimpleNamespace(
        id=int(row.id),
        term=row.term,
        source_excerpt=row.source_excerpt,
        messages_json=existing,
    )

    async def event_stream():
        chunks: list[str] = []
        model_label = "primary"
        try:
            async for event in stream_side_reply(
                db, uid, thread_snapshot, question, prefer_fast=body.prefer_fast,
            ):
                if event.get("type") == "started":
                    model_label = str(event.get("model") or model_label)
                    # Release read transaction after provider resolution before waiting on LLM stream.
                    await db.rollback()
                    yield f"data: {json.dumps({'type': 'started', 'model': model_label}, ensure_ascii=False)}\n\n"
                elif event.get("type") == "delta":
                    piece = str(event.get("content") or "")
                    if piece:
                        chunks.append(piece)
                        yield f"data: {json.dumps({'content': piece}, ensure_ascii=False)}\n\n"

            reply_text = "".join(chunks).strip()
            if not reply_text:
                raise ValueError("模型返回空响应，请稍后重试")

            fresh_row = await get_owned_row(db, ChatSideThread, thread_id, uid, not_found_detail="临时追问记录不存在")
            now = utc_now_db()
            stamp = to_utc_iso(now)
            persisted = list(fresh_row.messages_json) if isinstance(fresh_row.messages_json, list) else []
            persisted.append({"role": "user", "content": question, "created_at": stamp})
            persisted.append({"role": "assistant", "content": reply_text, "created_at": stamp, "model": model_label})
            fresh_row.messages_json = persisted
            if fresh_row.status in ("dismissed", "resolved", "needs_review"):
                fresh_row.status = "open"
            fresh_row.updated_at = now
            await db.commit()
            await db.refresh(fresh_row)

            yield f"data: {json.dumps({'type': 'thread', 'thread': serialize_side_thread(fresh_row)}, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        except Exception as exc:
            await db.rollback()
            failure = classify_ai_failure(exc)
            payload = {
                "error": failure.message,
                "code": failure.code,
                "action": failure.action,
                "upstream_status": failure.upstream_status,
            }
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/{thread_id}/settle")
async def settle_side_thread(
    thread_id: int,
    body: SideThreadSettleBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    uid = int(current_user.id)
    row = await get_owned_row(db, ChatSideThread, thread_id, uid, not_found_detail="临时追问记录不存在")
    if body.inject_main_context is not None:
        row.inject_main_context = body.inject_main_context
    await distill_side_thread(db, uid, row, requested_status=body.status)
    await db.commit()
    await db.refresh(row)
    return serialize_side_thread(row)


@router.patch("/{thread_id}")
async def patch_side_thread(
    thread_id: int,
    body: SideThreadPatchBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    uid = int(current_user.id)
    row = await get_owned_row(db, ChatSideThread, thread_id, uid, not_found_detail="临时追问记录不存在")
    if body.inject_main_context is not None:
        row.inject_main_context = body.inject_main_context
    if body.status is not None:
        row.status = body.status
    if body.anki_dismissed is not None:
        row.anki_dismissed = body.anki_dismissed
    row.updated_at = utc_now_db()
    await db.commit()
    await db.refresh(row)
    return serialize_side_thread(row)


@router.post("/{thread_id}/to-anki")
async def side_thread_to_anki(
    thread_id: int,
    body: SideThreadAnkiBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    uid = int(current_user.id)
    row = await get_owned_row(db, ChatSideThread, thread_id, uid, not_found_detail="临时追问记录不存在")
    try:
        card, created = await convert_side_thread_to_anki(
            db, uid, row, front=body.front, back=body.back, tags=body.tags,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(row)
    return {
        "created": created,
        "card": {
            "id": card.id,
            "front": card.front,
            "back": card.back,
            "tags": card.tags,
            "note": card.note,
        },
        "thread": serialize_side_thread(row),
    }


@router.delete("/{thread_id}", status_code=204)
async def delete_side_thread(
    thread_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    uid = int(current_user.id)
    row = await get_owned_row(db, ChatSideThread, thread_id, uid, not_found_detail="临时追问记录不存在")
    await db.delete(row)
    await db.commit()
