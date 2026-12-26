"""离线课程体检/重切脚本。

用法：
  PYTHONPATH=. python scripts/curriculum_repair_cli.py --dry-run
  PYTHONPATH=. python scripts/curriculum_repair_cli.py --goal-id 1
  PYTHONPATH=. python scripts/curriculum_repair_cli.py --all
"""
from __future__ import annotations

import argparse
import asyncio
import json

from sqlalchemy import select

from app.database import async_session_maker
from app.models.goal import Goal
from app.models.material import Chapter, Material
from app.services.curriculum_quality import audit_curriculum
from app.services.curriculum_repair import repair_material_curriculum


async def run(goal_id: int | None, apply: bool) -> None:
    async with async_session_maker() as db:
        stmt = select(Goal).order_by(Goal.id.asc())
        if goal_id is not None:
            stmt = stmt.where(Goal.id == goal_id)
        goals = list((await db.execute(stmt)).scalars().all())
        for goal in goals:
            if not goal.material_id:
                continue
            material = await db.get(Material, int(goal.material_id))
            if material is None:
                continue
            chapters = list((await db.execute(
                select(Chapter)
                .where(Chapter.material_id == material.id)
                .order_by(Chapter.order_index.asc().nulls_last(), Chapter.id.asc())
            )).scalars().all())
            before = audit_curriculum(material, chapters)
            payload = {
                "goal_id": goal.id,
                "goal_title": goal.title,
                "material_id": material.id,
                "before": {"status": before["status"], "issues": [i["code"] for i in before["issues"]], "metrics": before["metrics"]},
            }
            if not any(issue["severity"] == "block" for issue in before["issues"]):
                payload["changed"] = False
                print(json.dumps(payload, ensure_ascii=False))
                continue
            try:
                summary = await repair_material_curriculum(db, material, chapter_rows=chapters, dry_run=not apply)
            except ValueError as exc:
                payload["error"] = str(exc)
                print(json.dumps(payload, ensure_ascii=False))
                continue
            payload.update({
                "changed": summary.get("changed"),
                "dry_run": not apply,
                "lessons": summary.get("lessons"),
                "after": {
                    "status": summary["after"]["status"],
                    "issues": [i["code"] for i in summary["after"]["issues"]],
                    "metrics": summary["after"]["metrics"],
                } if summary.get("after") else None,
            })
            if apply and summary.get("changed"):
                if goal.course_outcomes:
                    goal.course_outcomes = None
                    payload["outcomes_cleared"] = True
                await db.commit()
            print(json.dumps(payload, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--goal-id", type=int, default=None)
    parser.add_argument("--all", action="store_true", help="处理所有带资料的课程（默认只按 goal-id）")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.goal_id is None and not args.all:
        parser.error("请指定 --goal-id 或 --all")
    asyncio.run(run(args.goal_id, apply=not args.dry_run))


if __name__ == "__main__":
    main()
