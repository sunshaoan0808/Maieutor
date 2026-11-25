"""Atomic V2 import; stdin is validated structured curriculum JSON.

Without --apply this rolls back. Never touches existing Task rows or evidence.
"""
import argparse
import asyncio
import json
import re
import sys

from sqlalchemy import select, func
from app.database import async_session_maker
from app.models.goal import Goal, Task
from app.models.learning_roadmap import LearningRoadmapVersion
from app.services.roadmap_canvas_service import import_canvas, save_canvas
from app.services.roadmap_version_service import confirm_draft, current_view, node_keys

CURRICULUM = "ai_app_agent_rag_v2_20261115"
PRECEDENCE = {"R01": ["A06"], "G01": ["R06"], "D01": ["G06"],
              "E01": ["D04"], "I01": ["D04"]}
START = ["A02", "A03", "A05"]


def annotate(route: dict) -> None:
    assert [len(s["nodes"]) for s in route["stages"]] == [6, 6, 6, 4, 5, 3]
    for i, stage in enumerate(route["stages"], 1):
        stage["key"] = f"v2_S{i}"
        stage["curriculum_stage"] = f"S{i}"
        stage["optional_for_p0_graduation"] = i == 5
        for node in stage["nodes"]:
            match = re.match(r"^([ARGDEI]\d{2}) · ", node["title"])
            assert match, node["title"]
            code = match.group(1)
            assert bool(node["required"]) == (i != 5)
            node["key"] = "v2_" + code
            node["curriculum_code"] = code
            level = re.search(r"目标等级：(L[0-4](?:→L[0-4])?)", node["why"])
            node["target_level"] = level.group(1) if level else "综合实测"
            node["confirmed_prerequisites"] = ["v2_" + x for x in PRECEDENCE.get(code, [])]
            node["suggested_prerequisites"] = []
            node["status"] = "needs_diagnosis"
            node["status_label"] = "待实测"
            node["status_reason"] = "V2 导入不构成独立考核证据"
            node["evidence"] = []
            node["evidence_counts"] = {"direct": 0, "indirect_or_manual": 0,
                                       "independent_high_confidence": 0}
            node["review_due"] = False
            node["task_count"] = 0
    route["curriculum_id"] = CURRICULUM
    route["curriculum_source"] = "docs/learning/2026-11-15_ai-application-engineering-learning-roadmap-v2.md"
    route["preferred_entry_order"] = ["v2_" + x for x in START]
    route["graduation_policy"] = {
        "p0": ["S1", "S2", "S3", "S4", "S6"], "p1_optional": ["S5"],
        "S6_after": "S4", "strict_safety_tests": True,
        "competence": "independent_explanation+real_code+tests+transfer+later_retest",
    }


async def execute(data: dict, *, user_id: int, goal_id: int,
                  expected_active: int = 0, apply: bool = False) -> dict:
    stages = data["stages"]
    if [len(s["nodes"]) for s in stages] != [6, 6, 6, 4, 5, 3]:
        raise RuntimeError("must be the approved 6-stage 30-node plan")
    codes = [n["title"].split(" · ")[0] for stage in stages for n in stage["nodes"]]
    if len(set(codes)) != 30 or codes[:3] != ["A01", "A02", "A03"]:
        raise RuntimeError("curriculum code mismatch")
    async with async_session_maker() as db:
        goal = await db.scalar(select(Goal).where(Goal.id == goal_id, Goal.user_id == user_id))
        if not goal or "AI" not in goal.title:
            raise RuntimeError("wrong owner or goal")
        active = await db.scalar(select(LearningRoadmapVersion).where(
            LearningRoadmapVersion.user_id == user_id,
            LearningRoadmapVersion.goal_id == goal_id,
            LearningRoadmapVersion.status == "active",
        ))
        if (active.id if active else 0) != expected_active:
            raise RuntimeError("active version changed; refusing to overwrite")
        task_count = await db.scalar(select(func.count(Task.id)).where(Task.goal_id == goal_id))
        draft = await import_canvas(db, user_id, goal_id, json.dumps(data, ensure_ascii=False),
                                    direction_key="ai_application", use_ai_parse=False)
        reviewed = await save_canvas(db, user_id, draft["id"], draft["revision"],
                                     annotate, reason="user_approved_learning_v2")
        snap = reviewed["route"]
        if len(node_keys(snap)) != 30 or len(set(node_keys(snap))) != 30:
            raise RuntimeError("node keys conflict")
        if snap["summary"]["required_total"] != 25 or snap["summary"]["mastered"] != 0:
            raise RuntimeError("P0 or mastery corrupted")
        result = {
            "mode": "apply" if apply else "dry-run", "goal_id": goal_id,
            "owner_id": user_id, "version": reviewed["version"],
            "counts": [len(s["nodes"]) for s in snap["stages"]],
            "required": snap["summary"]["required_total"], "mastered": snap["summary"]["mastered"],
            "first_lessons": START, "next_node": snap["summary"]["next_node_key"],
            "task_count_before": task_count, "draft_id": reviewed["id"],
        }
        if apply:
            done = await confirm_draft(db, user_id, reviewed["id"],
                                        expected_revision=reviewed["revision"],
                                        preview_hash=reviewed["preview_hash"],
                                        auto_shift_unlocked=False)
            assert done["status"] == "active"
            await db.commit()
            async with async_session_maker() as check:
                live = await current_view(check, user_id, goal_id=goal_id)
                after = await check.scalar(select(func.count(Task.id)).where(Task.goal_id == goal_id))
                assert live and live["confirmed"] and live["summary"]["required_total"] == 25
                assert [len(s["nodes"]) for s in live["stages"]] == [6, 6, 6, 4, 5, 3]
                assert after == task_count, "existing tasks changed"
                result.update({"active_id": done["id"], "confirmed": True,
                               "task_count_after": after,
                               "live_next_node": live["summary"]["next_node_key"]})
        else:
            await db.rollback()
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", type=int, required=True)
    parser.add_argument("--goal-id", type=int, required=True)
    parser.add_argument("--expected-active", type=int, default=0)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.apply and (args.user_id, args.goal_id) != (1, 2):
        raise RuntimeError("approved production target is user 1 / goal 2 only")
    result = asyncio.run(execute(json.load(sys.stdin), user_id=args.user_id,
                                 goal_id=args.goal_id,
                                 expected_active=args.expected_active, apply=args.apply))
    print(json.dumps(result, ensure_ascii=False, indent=2))
