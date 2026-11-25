"""Stage-A roadmap draft/version persistence and confirmed-route projection."""
from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.factory import AIProviderFactory
from app.models.learning_roadmap import DiagnosticRun, LearningRoadmapVersion
from app.services.learning_event_service import record_learning_event
from app.services.learning_roadmap_service import current_roadmap
from app.services.roadmap_diagnostic_service import (
    RoadmapDiagnosticConflict,
    owned_goal,
    owned_run,
    safe_coverage,
)
from app.utils.mutation_lock import lock_user_mutation
from app.utils.prompt_safety import wrap_untrusted_context
from app.utils.utc import to_utc_iso, utc_now_db

STATUS_RANK = {
    "needs_diagnosis": 0,
    "not_started": 1,
    "learning": 2,
    "needs_validation": 3,
    "mastered": 4,
}


class RoadmapVersionConflict(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


async def owned_version(
    db: AsyncSession, user_id: int, version_id: int,
) -> LearningRoadmapVersion:
    row = await db.scalar(select(LearningRoadmapVersion).where(
        LearningRoadmapVersion.id == version_id,
        LearningRoadmapVersion.user_id == user_id,
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="路线草案不存在")
    return row


def recompute_summary(route: dict[str, Any]) -> None:
    stages = route.get("stages", [])
    required = [node for stage in stages for node in stage.get("nodes", []) if node.get("required")]
    current_stage = next(
        (stage for stage in stages if any(
            node.get("required") and node.get("status") != "mastered"
            for node in stage.get("nodes", [])
        )),
        stages[-1] if stages else None,
    )
    for stage in stages:
        nodes = [node for node in stage.get("nodes", []) if node.get("required")]
        stage["status"] = (
            "mastered"
            if nodes and all(node.get("status") == "mastered" for node in nodes)
            else "learning"
            if any(node.get("status") != "needs_diagnosis" for node in nodes)
            else "needs_diagnosis"
        )
    next_node = None
    if current_stage:
        candidates = [
            node for node in current_stage.get("nodes", [])
            if node.get("required") and node.get("status") != "mastered"
        ]
        order = {"needs_validation": 0, "learning": 1, "needs_diagnosis": 2, "not_started": 3}
        if candidates:
            priority = route.get("preferred_entry_order") or []
            pending_priority = next((node for key in priority for node in candidates
                                    if node.get("key") == key), None)
            next_node = pending_priority or min(
                candidates,
                key=lambda node: (
                    order.get(node.get("status"), 10),
                    current_stage["nodes"].index(node),
                ),
            )
    summary = route.setdefault("summary", {})
    summary.update({
        "required_total": len(required),
        "mastered": sum(node.get("status") == "mastered" for node in required),
        "with_direct_evidence": sum(
            bool(node.get("evidence_counts", {}).get("direct")) for node in required
        ),
        "current_stage_key": current_stage.get("key") if current_stage else None,
        "next_node_key": next_node.get("key") if next_node else None,
    })


def overlay_diagnostic(candidate: dict[str, Any], run: DiagnosticRun | None) -> dict[str, Any]:
    result = copy.deepcopy(candidate)
    coverage = safe_coverage(run) if run else {}
    for stage in result.get("stages", []):
        for node in stage.get("nodes", []):
            diagnostic = coverage.get(node.get("key"))
            if not diagnostic or diagnostic.get("status") != "answered":
                continue
            evaluation = diagnostic.get("evaluation") if isinstance(diagnostic.get("evaluation"), dict) else {}
            verdict = evaluation.get("verdict")
            diag_status = None
            if verdict == "correct":
                diag_status = "needs_validation"
                reason = "摸底回答基本正确，但它仍是一次文本/口头诊断；还需要真实练习或跨天复测。"
            elif verdict in {"partial", "incorrect"}:
                diag_status = "learning"
                reason = "摸底发现了具体缺口；这会调整学习策略，但不会改变已确认的学习方向。"
            else:
                reason = "原回答已保存，但缺少可靠评价，因此继续保持保守状态。"
            if diag_status and STATUS_RANK.get(diag_status, 0) > STATUS_RANK.get(node.get("status"), 0):
                node["status"] = diag_status
                node["status_label"] = {"learning": "学习中", "needs_validation": "待验收"}[diag_status]
                node["status_reason"] = reason
            node["diagnostic_evidence"] = {
                "run_id": int(run.id) if run else None,
                "answer_event_id": diagnostic.get("answer_event_id"),
                "verdict": verdict,
                "score": evaluation.get("score"),
                "reliability": evaluation.get("reliability"),
                "feedback": evaluation.get("feedback"),
                "dimension": diagnostic.get("dimension"),
                "hint_used": diagnostic.get("hint_used"),
            }
    recompute_summary(result)
    return result


def draft_snapshot(route: dict[str, Any]) -> dict[str, Any]:
    return {
        "direction": copy.deepcopy(route.get("direction")),
        "stages": copy.deepcopy(route.get("stages", [])),
        "summary": copy.deepcopy(route.get("summary", {})),
        "limitations": copy.deepcopy(route.get("limitations", [])),
    }


def node_keys(snapshot: dict[str, Any]) -> list[str]:
    return [
        str(node.get("key"))
        for stage in snapshot.get("stages", [])
        for node in stage.get("nodes", [])
        if node.get("key")
    ]


def diff_snapshots(base: dict[str, Any] | None, current: dict[str, Any]) -> dict[str, Any]:
    base = base or {}
    before = node_keys(base)
    after = node_keys(current)
    before_set, after_set = set(before), set(after)
    return {
        "direction_changed": (
            (base.get("direction") or {}).get("key")
            not in {None, (current.get("direction") or {}).get("key")}
        ),
        "from_direction": (base.get("direction") or {}).get("key"),
        "to_direction": (current.get("direction") or {}).get("key"),
        "added_node_keys": [key for key in after if key not in before_set],
        "removed_node_keys": [key for key in before if key not in after_set],
        "order_changed": bool(
            before
            and [key for key in before if key in after_set]
            != [key for key in after if key in before_set]
        ),
    }


def version_dict(
    row: LearningRoadmapVersion,
    *,
    diff: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "goal_id": int(row.goal_id),
        "diagnostic_run_id": int(row.diagnostic_run_id) if row.diagnostic_run_id else None,
        "base_version_id": int(row.base_version_id) if row.base_version_id else None,
        "version": int(row.version),
        "status": row.status,
        "direction_key": row.direction_key,
        "target_level": row.target_level,
        "template_version": row.template_version,
        "generation_reason": row.generation_reason,
        "preview_hash": row.preview_hash,
        "content_hash": row.content_hash,
        "ai_summary": row.ai_summary,
        "auto_shift_unlocked": bool(row.auto_shift_unlocked),
        "revision": int(row.revision),
        "created_at": to_utc_iso(row.created_at),
        "confirmed_at": to_utc_iso(row.confirmed_at) if row.confirmed_at else None,
        "route": copy.deepcopy(row.stages_nodes_snapshot),
        "diff": diff,
    }


async def ai_draft_summary(
    db: AsyncSession,
    user_id: int,
    route: dict[str, Any],
    coverage: dict[str, Any],
) -> tuple[str, str]:
    fallback = (
        f"这是一份基于当前目标和摸底证据生成的候选路线。"
        f"目前 {route['summary']['required_total']} 个必修节点中，"
        f"{route['summary']['mastered']} 个已有充分掌握证据；其余节点按证据保守安排。"
    )
    compact = {
        "direction": route.get("direction", {}).get("title"),
        "stages": [
            {
                "title": stage.get("title"),
                "nodes": [
                    {
                        "title": node.get("title"),
                        "status": node.get("status"),
                        "diagnostic": (node.get("diagnostic_evidence") or {}).get("verdict"),
                    }
                    for node in stage.get("nodes", [])
                ],
            }
            for stage in route.get("stages", [])
        ],
        "diagnostic_answered": sum(
            1
            for key, value in coverage.items()
            if not key.startswith("_") and value.get("status") == "answered"
        ),
    }
    try:
        provider = await AIProviderFactory.create_provider(db=db, user_id=user_id, scenario="coach")
        provider.max_output_tokens = min(int(getattr(provider, "max_output_tokens", 500) or 500), 500)
        safe = wrap_untrusted_context(
            "Validated roadmap projection",
            canonical_json(compact),
            source="roadmap-rules",
        )
        result = await provider.chat(
            [{"role": "user", "content": (
                f"{safe}\n请用中文写 2~4 句路线说明：为什么先学这些、哪些仍需验证。"
                "不要改变方向、不要新增节点、不要声称待诊断内容已经掌握。"
            )}],
            system_prompt="你只能解释经过规则校验的路线，不能修改路线结构或能力事实。",
            temperature=0.2,
        )
        cleaned = " ".join(str(result or "").split())[:1200]
        return (cleaned or fallback, "coach_model" if cleaned else "rules")
    except Exception:
        return fallback, "rules"


async def create_draft(
    db: AsyncSession,
    user_id: int,
    *,
    goal_id: int,
    diagnostic_run_id: int | None,
    direction_key: str = "auto",
    use_ai_summary: bool = True,
) -> dict[str, Any]:
    goal = await owned_goal(db, user_id, goal_id)
    run = None
    if diagnostic_run_id is not None:
        run = await owned_run(db, user_id, diagnostic_run_id)
        if int(run.goal_id) != goal_id:
            raise HTTPException(status_code=422, detail="摸底记录与目标不匹配")
        direction = run.direction_key
    else:
        direction = direction_key

    candidate = await current_roadmap(
        db,
        user_id,
        goal_id=goal_id,
        direction_key=direction,
    )
    if candidate is None:
        raise HTTPException(status_code=404, detail="目标不存在")
    candidate = overlay_diagnostic(candidate, run)
    if candidate.get("goal") is None:
        candidate["goal"] = {"id": int(goal.id), "title": goal.title}
    snapshot = draft_snapshot(candidate)
    coverage = safe_coverage(run) if run else {}
    summary, generated_by = (
        await ai_draft_summary(db, user_id, candidate, coverage)
        if use_ai_summary
        else ("已按当前目标、先修关系与个人证据生成候选路线；无证据节点保持待诊断。", "rules")
    )

    await lock_user_mutation(db, user_id)
    active = await db.scalar(select(LearningRoadmapVersion).where(
        LearningRoadmapVersion.user_id == user_id,
        LearningRoadmapVersion.goal_id == goal_id,
        LearningRoadmapVersion.status == "active",
    ))
    # When editing an already confirmed route, the new draft MUST start from
    # that exact snapshot, not from the generic direction template. Otherwise
    # a one-node modification can silently erase the user's custom curriculum.
    if active is not None and run is None and direction in {"auto", active.direction_key}:
        snapshot = copy.deepcopy(active.stages_nodes_snapshot)
        summary = "已复制当前已确认的学习路线；可以只编辑需要调整的节点，确认之前不会更新正式路线。"
        generated_by = "active_version_copy"
    older_drafts = (await db.scalars(select(LearningRoadmapVersion).where(
        LearningRoadmapVersion.user_id == user_id,
        LearningRoadmapVersion.goal_id == goal_id,
        LearningRoadmapVersion.status == "draft",
    ))).all()
    for older in older_drafts:
        older.status = "superseded"
        older.revision = int(older.revision) + 1

    seq = int(await db.scalar(select(func.max(LearningRoadmapVersion.version)).where(
        LearningRoadmapVersion.user_id == user_id,
        LearningRoadmapVersion.goal_id == goal_id,
    )) or 0) + 1
    input_snapshot = {
        "goal_id": goal_id,
        "goal_sync_version": int(goal.sync_version),
        "goal_title": goal.title,
        "diagnostic_run_id": int(run.id) if run else None,
        "diagnostic_revision": int(run.revision) if run else None,
        "diagnostic_status": run.status if run else None,
        "base_version_id": int(active.id) if active else None,
        "generated_by": generated_by,
        "generated_at": to_utc_iso(utc_now_db()),
    }
    content_hash = sha256({
        "direction_key": candidate["direction"]["key"],
        "template_version": candidate.get("template_version"),
        "snapshot": snapshot,
        "input": input_snapshot,
    })
    preview_hash = sha256({
        "content_hash": content_hash,
        "base_version_id": int(active.id) if active else None,
        "goal_sync_version": int(goal.sync_version),
    })
    row = LearningRoadmapVersion(
        user_id=user_id,
        goal_id=goal_id,
        diagnostic_run_id=int(run.id) if run else None,
        base_version_id=int(active.id) if active else None,
        version=seq,
        status="draft",
        direction_key=str(candidate["direction"]["key"]),
        target_level=goal.target_level,
        template_version=str(candidate.get("template_version") or "2026-11-14-v1"),
        generation_reason="diagnostic" if run else "goal_and_existing_evidence",
        input_snapshot=input_snapshot,
        stages_nodes_snapshot=snapshot,
        content_hash=content_hash,
        preview_hash=preview_hash,
        ai_summary=summary,
        auto_shift_unlocked=False,
        revision=1,
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    base_snapshot = active.stages_nodes_snapshot if active else None
    return version_dict(row, diff=diff_snapshots(base_snapshot, snapshot))


async def get_draft(db: AsyncSession, user_id: int, draft_id: int) -> dict[str, Any]:
    row = await owned_version(db, user_id, draft_id)
    base = None
    if row.base_version_id:
        base_row = await db.scalar(select(LearningRoadmapVersion).where(
            LearningRoadmapVersion.id == row.base_version_id,
            LearningRoadmapVersion.user_id == user_id,
        ))
        base = base_row.stages_nodes_snapshot if base_row else None
    return version_dict(row, diff=diff_snapshots(base, row.stages_nodes_snapshot))


async def dismiss_draft(db: AsyncSession, user_id: int, draft_id: int) -> dict[str, Any]:
    await lock_user_mutation(db, user_id)
    row = await owned_version(db, user_id, draft_id)
    if row.status in {"dismissed", "superseded"}:
        return version_dict(row)
    if row.status != "draft":
        raise RoadmapVersionConflict("DRAFT_NOT_PENDING", "该路线已不是待确认草案。")
    row.status = "dismissed"
    row.revision = int(row.revision) + 1
    await db.flush()
    return version_dict(row)


async def confirm_draft(
    db: AsyncSession,
    user_id: int,
    draft_id: int,
    *,
    expected_revision: int,
    preview_hash: str,
    auto_shift_unlocked: bool,
    direction_change_acknowledged: bool = False,
) -> dict[str, Any]:
    await lock_user_mutation(db, user_id)
    row = await owned_version(db, user_id, draft_id)
    if row.status != "draft":
        raise RoadmapVersionConflict("DRAFT_NOT_PENDING", "该路线已不是待确认草案。")
    if int(row.revision) != int(expected_revision):
        raise RoadmapVersionConflict("DRAFT_REVISION_CHANGED", "草案已经变化，请刷新后重新确认。")
    if row.preview_hash != preview_hash:
        raise RoadmapVersionConflict("DRAFT_PREVIEW_CHANGED", "草案预览已变化，请重新查看后确认。")

    goal = await owned_goal(db, user_id, int(row.goal_id))
    snapshot = row.input_snapshot if isinstance(row.input_snapshot, dict) else {}
    if int(snapshot.get("goal_sync_version") or 0) != int(goal.sync_version):
        raise RoadmapVersionConflict("GOAL_CHANGED", "学习目标已变化，请重新生成路线草案。")

    active = await db.scalar(select(LearningRoadmapVersion).where(
        LearningRoadmapVersion.user_id == user_id,
        LearningRoadmapVersion.goal_id == row.goal_id,
        LearningRoadmapVersion.status == "active",
    ))
    if active is not None and int(active.id) != int(row.id):
        if active.direction_key != row.direction_key and not direction_change_acknowledged:
            raise RoadmapVersionConflict(
                "DIRECTION_CHANGE_REQUIRES_ACK",
                "学习方向发生变化，请查看差异并明确确认后再保存。",
            )
        active.status = "archived"
        active.archived_at = utc_now_db()
        active.revision = int(active.revision) + 1
        await db.flush()

    row.status = "active"
    row.auto_shift_unlocked = bool(auto_shift_unlocked)
    row.decision = {
        "confirmed_by_user": True,
        "auto_shift_unlocked": bool(auto_shift_unlocked),
        "confirmed_preview_hash": preview_hash,
    }
    row.confirmed_at = utc_now_db()
    row.revision = int(row.revision) + 1
    await record_learning_event(
        db,
        user_id,
        "roadmap.version.confirmed",
        source="roadmap_stage_a",
        payload={
            "roadmap_version_id": int(row.id),
            "roadmap_version": int(row.version),
            "direction_key": row.direction_key,
            "auto_shift_unlocked": bool(auto_shift_unlocked),
        },
        goal_id=int(row.goal_id),
        dedupe_key=f"roadmap.version.confirmed:{row.id}",
    )
    await db.flush()
    return version_dict(row)


def merge_active_snapshot(snapshot: dict[str, Any], live: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(snapshot)
    live_nodes = {
        node.get("key"): node
        for stage in live.get("stages", [])
        for node in stage.get("nodes", [])
        if node.get("key")
    }
    for stage in result.get("stages", []):
        for node in stage.get("nodes", []):
            dynamic = live_nodes.get(node.get("key"))
            if not dynamic:
                continue
            if STATUS_RANK.get(dynamic.get("status"), 0) > STATUS_RANK.get(node.get("status"), 0):
                node["status"] = dynamic.get("status")
                node["status_label"] = dynamic.get("status_label")
                node["status_reason"] = dynamic.get("status_reason")
            for field in (
                "review_due",
                "concept_ids",
                "dimensions",
                "evidence",
                "evidence_counts",
                "task_count",
                "confirmed_prerequisites",
                "blocked",
                "dependency_warning",
            ):
                if field in dynamic:
                    node[field] = copy.deepcopy(dynamic[field])

    result["goal"] = copy.deepcopy(live.get("goal"))
    result["goal_options"] = copy.deepcopy(live.get("goal_options", []))
    result["template_version"] = live.get("template_version")
    result["generated_at"] = live.get("generated_at")
    result["read_only"] = True
    result["confirmed"] = True
    result["limitations"] = list(dict.fromkeys([
        *list(result.get("limitations") or []),
        "学习方向与核心阶段/节点来自用户已确认路线版本；新证据只更新节点状态，不静默改写路线结构。",
    ]))
    recompute_summary(result)
    return result


async def current_view(
    db: AsyncSession,
    user_id: int,
    *,
    goal_id: int | None = None,
    direction_key: str = "auto",
) -> dict[str, Any] | None:
    candidate = await current_roadmap(
        db,
        user_id,
        goal_id=goal_id,
        direction_key=direction_key,
    )
    if candidate is None:
        return None
    candidate["confirmed"] = False
    candidate["active_version"] = None
    if direction_key != "auto" or not candidate.get("goal"):
        return candidate

    actual_goal_id = int(candidate["goal"]["id"])
    active = await db.scalar(select(LearningRoadmapVersion).where(
        LearningRoadmapVersion.user_id == user_id,
        LearningRoadmapVersion.goal_id == actual_goal_id,
        LearningRoadmapVersion.status == "active",
    ))
    if active is None:
        return candidate

    live = await current_roadmap(
        db,
        user_id,
        goal_id=actual_goal_id,
        direction_key=active.direction_key,
        preserve_goal_binding=True,
    )
    if live is None:
        return candidate
    merged = merge_active_snapshot(active.stages_nodes_snapshot, live)
    merged["goal"] = copy.deepcopy(candidate.get("goal"))
    merged["goal_options"] = copy.deepcopy(candidate.get("goal_options", []))
    snapshot_direction = (
        (active.stages_nodes_snapshot or {}).get("direction")
        if isinstance(active.stages_nodes_snapshot, dict)
        else {}
    ) or {}
    merged["direction"] = {
        **copy.deepcopy(snapshot_direction or live.get("direction") or {}),
        "key": active.direction_key,
        "is_preview": False,
        "reason": (
            f"这是你已确认的学习路线 v{active.version}；"
            "学习证据可以更新节点状态，但不会自动改变方向和核心节点。"
        ),
    }
    merged["active_version"] = {
        "id": int(active.id),
        "version": int(active.version),
        "direction_key": active.direction_key,
        "confirmed_at": to_utc_iso(active.confirmed_at) if active.confirmed_at else None,
        "auto_shift_unlocked": bool(active.auto_shift_unlocked),
    }
    return merged
