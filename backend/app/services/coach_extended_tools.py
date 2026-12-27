"""Extended coach tools: instant pomodoro + confirmed material/concept/task/roadmap writers."""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any
import uuid

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import database
from app.models.concept import Concept, ConceptEdge
from app.models.goal import Goal, Task
from app.models.learning_event import EventType
from app.models.learning_roadmap import LearningRoadmapVersion
from app.models.material import Chapter, Material
from app.models.pomodoro import Pomodoro
from app.models.user import User
from app.services.concept_service import (
    add_edge,
    creates_prerequisite_cycle,
    edge_pair_clause,
    normalize_concept_name,
    upsert_concept,
)
from app.services.event_tracker import EventTracker
from app.services.learning_event_service import record_learning_event
from app.services.learning_roadmap_service import TEMPLATE_VERSION
from app.services.learning_roadmap_templates import direction_for_goal
from app.services.roadmap_canvas_service import new_node, new_stage
from app.services.roadmap_version_service import recompute_summary, sha256
from app.services.task_completion import complete_task
from app.utils.mutation_lock import lock_user_mutation
from app.utils.sync import flush_sync_mutation
from app.utils.utc import to_utc_iso, utc_now_db

_RELATION_TYPE_TO_EDGE_TYPE: dict[str, str] = {
    "prerequisite": "prerequisite_of",
    "part_of": "part_of",
    "contrasts": "contradicts",
    "extends": "related_to",
    "causes": "related_to",
    "related": "related_to",
}

_RELATION_DEFAULT_RATIONALE: dict[str, str] = {
    "extends": "扩展延伸",
    "causes": "因果推导",
}


def _collapse_text(value: Any, max_len: int) -> str:
    return " ".join(str(value or "").split()).strip()[:max_len]


def _serialize_pomodoro(row: Pomodoro) -> dict[str, Any]:
    planned = float(row.planned_duration) if row.planned_duration is not None else float(row.duration)
    return {
        "id": int(row.id),
        "task_name": row.task_name or "",
        "duration": float(row.duration),
        "planned_duration": planned,
        "task_id": int(row.task_id) if row.task_id is not None else None,
        "chapter_id": int(row.chapter_id) if row.chapter_id is not None else None,
        "started_at": to_utc_iso(row.started_at or row.created_at),
    }


async def execute_start_pomodoro_tool(
    user_id: int,
    args: dict[str, Any],
    *,
    sessionmaker=None,
) -> dict[str, Any]:
    """Start an owner-scoped Pomodoro immediately without overwriting a running timer."""
    factory = sessionmaker or database.async_session_maker
    uid = int(user_id)
    task_name = _collapse_text(args.get("task_name"), 120)
    if not task_name:
        raise ValueError("task_name_required")
    duration_minutes = int(args.get("duration_minutes") or 25)
    raw_task_id = args.get("task_id")
    raw_chapter_id = args.get("chapter_id")

    async with factory() as db:
        await lock_user_mutation(db, uid)
        now = utc_now_db()
        cutoff = now - timedelta(hours=3)
        running = await db.scalar(
            select(Pomodoro)
            .where(
                Pomodoro.user_id == uid,
                Pomodoro.ended_at.is_(None),
                Pomodoro.completed.is_(False),
                or_(
                    Pomodoro.started_at >= cutoff,
                    and_(Pomodoro.started_at.is_(None), Pomodoro.created_at >= cutoff),
                ),
            )
            .order_by(Pomodoro.started_at.desc(), Pomodoro.id.desc())
            .limit(1)
        )
        if running is not None:
            return {
                "status": "already_running",
                "pomodoro": _serialize_pomodoro(running),
                "message": "当前已有一个进行中的番茄钟",
            }

        valid_task_id: int | None = None
        if raw_task_id is not None:
            owned_task = await db.scalar(
                select(Task.id)
                .join(Goal, Task.goal_id == Goal.id)
                .where(Task.id == int(raw_task_id), Goal.user_id == uid)
            )
            if owned_task is not None:
                valid_task_id = int(owned_task)

        valid_chapter_id: int | None = None
        if raw_chapter_id is not None:
            owned_chapter = await db.scalar(
                select(Chapter.id)
                .join(Material, Chapter.material_id == Material.id)
                .where(Chapter.id == int(raw_chapter_id), Material.user_id == uid)
            )
            if owned_chapter is not None:
                valid_chapter_id = int(owned_chapter)

        row = Pomodoro(
            user_id=uid,
            task_id=valid_task_id,
            chapter_id=valid_chapter_id,
            task_name=task_name,
            started_at=now,
            client_record_id=str(uuid.uuid4()),
            time_basis="utc",
            duration=float(duration_minutes),
            planned_duration=float(duration_minutes),
            record_origin="recorded",
            completed=False,
        )
        db.add(row)
        await db.flush()
        await db.refresh(row)

        tracker = EventTracker(db, user_id=uid)
        await tracker.track(
            event_type=EventType.POMODORO_START,
            event_data={
                "pomodoro_id": int(row.id),
                "task_name": row.task_name,
                "duration": row.planned_duration,
                "duration_basis": "planned",
                "planned_duration": row.planned_duration,
                "started_at_basis": "recorded",
            },
            chapter_id=row.chapter_id,
            task_id=row.task_id,
            duration=int(duration_minutes * 60),
            source="coach_start_pomodoro",
            dedupe_key=f"pomodoro.started:{row.id}",
            occurred_at=row.started_at,
        )
        await db.commit()
        return {
            "status": "started",
            "pomodoro": _serialize_pomodoro(row),
        }


async def execute_import_material(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Execute a user-confirmed import_material draft via web_material_importer."""
    from app.services.web_material_importer import (
        import_markdown_as_material,
        import_url_as_material,
    )

    uid = int(user_id)
    user = await db.get(User, uid)
    if user is None:
        user = SimpleNamespace(id=uid)

    mode = str(draft.get("mode") or "").strip()
    title = _collapse_text(draft.get("title"), 180)
    folder_path = str(draft.get("folder_path") or "").strip()[:200] or None

    if mode == "url":
        url = str(draft.get("url") or "").strip()
        if not url or not url.lower().startswith(("http://", "https://")):
            raise HTTPException(status_code=422, detail="mode=url 时必须提供以 http:// 或 https:// 开头的链接")
        imported = await import_url_as_material(
            db,
            user,
            url=url,
            title=title or None,
            folder_path=folder_path,
            sync_to_rag=True,
        )
    elif mode == "markdown":
        content = str(draft.get("content") or "")
        if not content.strip():
            raise HTTPException(status_code=422, detail="mode=markdown 时正文内容不能为空")
        source_url = str(draft.get("source_url") or "").strip()[:2000] or None
        imported = await import_markdown_as_material(
            db,
            user,
            title=title,
            content=content,
            folder_path=folder_path,
            source_url=source_url,
            sync_to_rag=True,
        )
    else:
        raise HTTPException(status_code=422, detail="不支持的资料导入模式")

    mat_id = imported.get("id") if isinstance(imported, dict) else getattr(imported, "id", None)
    mat_title = (
        str(imported.get("title") or title)
        if isinstance(imported, dict)
        else str(getattr(imported, "title", None) or title)
    )
    mat_folder = (
        imported.get("folder_path", folder_path)
        if isinstance(imported, dict)
        else getattr(imported, "folder_path", folder_path)
    )
    localized_count = int(
        (imported.get("localized_image_count") if isinstance(imported, dict) else getattr(imported, "localized_image_count", 0))
        or 0
    )
    failed_count = int(
        (imported.get("failed_image_count") if isinstance(imported, dict) else getattr(imported, "failed_image_count", 0))
        or 0
    )
    img_note = f"（已本地化 {localized_count} 张配图）" if localized_count > 0 else ""

    return {
        "status": "created",
        "intent": "import_material",
        "created": {
            "material": {
                "id": int(mat_id) if mat_id is not None else None,
                "title": mat_title,
                "folder_path": mat_folder,
                "localized_image_count": localized_count,
                "failed_image_count": failed_count,
            }
        },
        "route": f"/materials/{int(mat_id)}" if mat_id is not None else "/materials",
        "message": f"已收入资料库：《{mat_title}》{img_note}",
    }


async def execute_add_concept_links(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Upsert user-confirmed concepts and edges into the owner's concept graph."""
    uid = int(user_id)
    await lock_user_mutation(db, uid)

    resolved: dict[str, Concept] = {}
    created_concepts: list[dict[str, Any]] = []
    seen_concept_ids: set[int] = set()

    for raw in (draft.get("concepts") or [])[:8]:
        if not isinstance(raw, dict):
            continue
        name = _collapse_text(raw.get("name"), 80)
        summary = str(raw.get("summary") or "").strip()[:300]
        domain = str(raw.get("domain") or "").strip()[:60] or None
        concept = await upsert_concept(
            db,
            uid,
            name,
            description=summary or None,
            source="manual",
            review_status="confirmed",
        )
        if concept is None:
            continue
        changed = False
        if domain and not concept.domain_tag:
            concept.domain_tag = domain
            changed = True
        if concept.review_status == "pending":
            concept.review_status = "confirmed"
            changed = True
        if changed:
            await db.flush()
        resolved[concept.name_normalized] = concept
        norm_input = normalize_concept_name(name)
        if norm_input:
            resolved[norm_input] = concept
        cid = int(concept.id)
        if cid not in seen_concept_ids:
            seen_concept_ids.add(cid)
            created_concepts.append({
                "id": cid,
                "name": concept.name,
                "summary": concept.description or "",
                "domain": concept.domain_tag,
            })

    async def _resolve_endpoint(raw_name: str) -> Concept | None:
        cleaned = _collapse_text(raw_name, 80)
        norm = normalize_concept_name(cleaned)
        if not norm:
            return None
        if norm in resolved:
            return resolved[norm]
        concept = await upsert_concept(
            db,
            uid,
            cleaned,
            source="manual",
            review_status="confirmed",
        )
        if concept is not None:
            resolved[concept.name_normalized] = concept
            resolved[norm] = concept
            cid = int(concept.id)
            if cid not in seen_concept_ids:
                seen_concept_ids.add(cid)
                created_concepts.append({
                    "id": cid,
                    "name": concept.name,
                    "summary": concept.description or "",
                    "domain": concept.domain_tag,
                })
        return concept

    created_edges: list[dict[str, Any]] = []
    seen_edge_ids: set[int] = set()

    for raw_edge in (draft.get("edges") or [])[:12]:
        if not isinstance(raw_edge, dict):
            continue
        src_concept = await _resolve_endpoint(str(raw_edge.get("source") or ""))
        dst_concept = await _resolve_endpoint(str(raw_edge.get("target") or ""))
        if src_concept is None or dst_concept is None or int(src_concept.id) == int(dst_concept.id):
            continue

        relation_type = str(raw_edge.get("relation_type") or "related").strip()
        edge_type = _RELATION_TYPE_TO_EDGE_TYPE.get(relation_type, "related_to")
        note = str(raw_edge.get("note") or "").strip()[:240]
        rationale_text = note or _RELATION_DEFAULT_RATIONALE.get(relation_type, "")

        await add_edge(
            db,
            uid,
            int(src_concept.id),
            int(dst_concept.id),
            edge_type,
            confidence=0.9,
            source="manual",
            review_status="confirmed",
        )
        edge_row = await db.scalar(
            select(ConceptEdge)
            .where(
                ConceptEdge.user_id == uid,
                ConceptEdge.edge_type == edge_type,
                edge_pair_clause(int(src_concept.id), int(dst_concept.id), edge_type),
            )
            .order_by(ConceptEdge.id.asc())
            .limit(1)
        )
        if edge_row is None:
            continue

        if edge_row.review_status == "rejected":
            if edge_type == "prerequisite_of" and await creates_prerequisite_cycle(
                db, uid, int(edge_row.from_concept_id), int(edge_row.to_concept_id)
            ):
                continue
            edge_row.review_status = "confirmed"
            edge_row.source = "manual"
        if rationale_text and not edge_row.rationale:
            edge_row.rationale = rationale_text
        await db.flush()

        eid = int(edge_row.id)
        if eid not in seen_edge_ids:
            seen_edge_ids.add(eid)
            created_edges.append({
                "id": eid,
                "source": src_concept.name,
                "target": dst_concept.name,
                "from_concept_id": int(edge_row.from_concept_id),
                "to_concept_id": int(edge_row.to_concept_id),
                "relation_type": relation_type,
                "edge_type": edge_row.edge_type,
                "note": edge_row.rationale or "",
            })

    return {
        "status": "created",
        "intent": "add_concept_links",
        "created": {
            "concepts": created_concepts,
            "edges": created_edges,
        },
        "route": "/concepts",
        "message": f"已写入知识星图：{len(created_concepts)} 个概念，{len(created_edges)} 条关系",
    }


async def execute_complete_task(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Mark an owner-verified Task as completed via Maieutor's canonical completion boundary."""
    uid = int(user_id)
    task_id = int(draft["task_id"])
    task = await db.scalar(
        select(Task)
        .join(Goal, Goal.id == Task.goal_id)
        .where(Task.id == task_id, Goal.user_id == uid)
    )
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在或无权操作")

    completion = await complete_task(db, uid, task, source="coach_draft")
    cleaned_note = str(draft.get("note") or "").strip()[:400]
    if cleaned_note:
        existing_desc = (task.description or "").strip()
        if cleaned_note not in existing_desc:
            task.description = f"{existing_desc}\n[完成备注] {cleaned_note}".strip()
    await flush_sync_mutation(db)
    await db.refresh(task)

    goal_counts = await db.execute(
        select(
            func.count(Task.id),
            func.count(Task.id).filter(Task.status == "completed"),
        ).where(Task.goal_id == task.goal_id)
    )
    goal_total, goal_done = goal_counts.one()

    return {
        "status": "created",
        "intent": "complete_task",
        "created": {
            "task": {
                "id": int(task.id),
                "title": task.title,
                "goal_id": int(task.goal_id),
                "status": task.status,
                "completed_at": to_utc_iso(task.completed_at) if task.completed_at else None,
                "newly_completed": completion.newly_completed,
            }
        },
        "day_progress": {
            "done": completion.day_done,
            "total": completion.day_total,
            "all_done_now": completion.day_all_done_now,
        },
        "goal_progress": {
            "done": int(goal_done or 0),
            "total": int(goal_total or 0),
        },
        "route": "/plans",
        "message": f"已完成任务打卡：{task.title}",
    }


async def execute_create_learning_roadmap(
    db: AsyncSession,
    user_id: int,
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Create a real Goal + confirmed initial LearningRoadmapVersion readable by /roadmap."""
    uid = int(user_id)
    await lock_user_mutation(db, uid)

    goal_title = _collapse_text(draft.get("goal_title"), 120)
    if not goal_title:
        raise HTTPException(status_code=422, detail="学习目标标题不能为空")
    goal_description = str(draft.get("goal_description") or "").strip()[:1000]

    valid_material_id: int | None = None
    raw_material_id = draft.get("material_id")
    if raw_material_id is not None:
        owned_mat = await db.scalar(
            select(Material.id).where(
                Material.id == int(raw_material_id),
                Material.user_id == uid,
            )
        )
        if owned_mat is not None:
            valid_material_id = int(owned_mat)

    stages_payload: list[dict[str, Any]] = []
    for raw_stage in (draft.get("stages") or [])[:6]:
        if not isinstance(raw_stage, dict):
            continue
        stage_title = _collapse_text(raw_stage.get("title"), 100)
        if not stage_title:
            continue
        stage_objective = str(raw_stage.get("objective") or "").strip()[:400]
        stage = new_stage(stage_title, objective=stage_objective)
        for raw_node in (raw_stage.get("nodes") or [])[:6]:
            if not isinstance(raw_node, dict):
                continue
            node_title = _collapse_text(raw_node.get("title"), 120)
            if not node_title:
                continue
            node_objective = str(raw_node.get("objective") or "").strip()[:400]
            node_why = str(raw_node.get("why") or "").strip()[:400]
            node = new_node(
                node_title,
                why=node_why or node_objective or f"掌握 {node_title} 的核心概念与实践应用。",
                criteria=node_objective or "独立解释核心原理并通过实际练习验证。",
                required=True,
            )
            node["practice_origin"] = {"kind": "coach_curriculum"}
            stage["nodes"].append(node)
        if stage["nodes"]:
            stages_payload.append(stage)

    if len(stages_payload) < 2:
        raise HTTPException(status_code=422, detail="学习路线至少需要 2 个包含有效节点的阶段")

    goal = Goal(
        user_id=uid,
        material_id=valid_material_id,
        title=goal_title,
        description=goal_description or None,
        status="active",
    )
    db.add(goal)
    await db.flush()
    await db.refresh(goal)

    direction_key = direction_for_goal(goal_title)
    snapshot: dict[str, Any] = {
        "direction": {
            "key": direction_key,
            "title": goal_title,
            "kind": "coach_curriculum",
            "is_preview": False,
            "reason": "由主教练根据学习目标定制，并经用户确认落盘的学习路线。",
        },
        "stages": stages_payload,
        "summary": {},
        "limitations": [
            "这是经你确认的初始学习路线；后续学习证据将自动更新各节点掌握状态。",
        ],
    }
    recompute_summary(snapshot)

    now = utc_now_db()
    input_snapshot = {
        "goal_id": int(goal.id),
        "goal_sync_version": int(goal.sync_version),
        "goal_title": goal.title,
        "diagnostic_run_id": None,
        "diagnostic_revision": None,
        "diagnostic_status": None,
        "base_version_id": None,
        "generated_by": "coach_create_learning_roadmap",
        "generated_at": to_utc_iso(now),
    }
    content_hash = sha256({
        "direction_key": direction_key,
        "template_version": TEMPLATE_VERSION,
        "snapshot": snapshot,
        "input": input_snapshot,
    })
    preview_hash = sha256({
        "content_hash": content_hash,
        "base_version_id": None,
        "goal_sync_version": int(goal.sync_version),
    })

    node_total = int(snapshot["summary"].get("required_total") or 0)
    version_row = LearningRoadmapVersion(
        user_id=uid,
        goal_id=int(goal.id),
        diagnostic_run_id=None,
        base_version_id=None,
        version=1,
        status="active",
        direction_key=direction_key,
        target_level=goal.target_level,
        template_version=TEMPLATE_VERSION,
        generation_reason="coach_create_learning_roadmap",
        input_snapshot=input_snapshot,
        stages_nodes_snapshot=snapshot,
        content_hash=content_hash,
        preview_hash=preview_hash,
        ai_summary=goal_description or f"共 {len(stages_payload)} 个阶段，{node_total} 个核心学习节点。",
        decision={
            "confirmed_by_user": True,
            "source": "coach_draft",
            "confirmed_preview_hash": preview_hash,
        },
        auto_shift_unlocked=False,
        revision=1,
        confirmed_at=now,
    )
    db.add(version_row)
    await db.flush()
    await db.refresh(version_row)

    await record_learning_event(
        db,
        uid,
        "roadmap.version.confirmed",
        source="coach_draft",
        payload={
            "roadmap_version_id": int(version_row.id),
            "roadmap_version": 1,
            "direction_key": direction_key,
            "auto_shift_unlocked": False,
        },
        goal_id=int(goal.id),
        dedupe_key=f"roadmap.version.confirmed:{version_row.id}",
    )

    preview_path = f"/roadmap?goal_id={int(goal.id)}"
    return {
        "status": "created",
        "intent": "create_learning_roadmap",
        "created": {
            "goal": {
                "id": int(goal.id),
                "title": goal.title,
                "material_id": goal.material_id,
            },
            "roadmap_version_id": int(version_row.id),
            "stage_count": len(stages_payload),
            "node_count": node_total,
            "preview_path": preview_path,
        },
        "route": preview_path,
        "message": f"已创建学习目标与路线：《{goal.title}》（{len(stages_payload)} 个阶段，{node_total} 个节点）",
    }
