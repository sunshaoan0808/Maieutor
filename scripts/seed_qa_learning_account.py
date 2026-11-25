"""Seed deterministic *synthetic* learning showcase data for one explicitly identified QA user.

Never creates an account, changes credentials, deletes existing records, or
touches another user's rows. Default is a read-only dry run.

For production test account only:
  docker exec -i mnemox-backend-1 python - --username test \
      --expected-user-id 3 --apply --acknowledge-synthetic-data < scripts/seed_qa_learning_account.py

Use the same command without --apply to preview. Every record is labeled QA;
the complete write is one transaction and repeating --apply is a no-op.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

from sqlalchemy import func, select

if Path(__file__).exists() and Path(__file__).name != "<stdin>":
    root = Path(__file__).resolve().parents[1]
    if str(root / "backend") not in sys.path:
        sys.path.insert(0, str(root / "backend"))

import app.models  # noqa: E402,F401
from app.database import async_session_maker, close_db  # noqa: E402
from app.models.goal import Goal, Task  # noqa: E402
from app.models.learning_event import LearningEvent  # noqa: E402
from app.models.material import Material, Chapter  # noqa: E402
from app.models.memory import UserMemory  # noqa: E402
from app.models.note import Note  # noqa: E402
from app.models.question import Question, QuizRecord, WrongQuestion  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.learning_event_service import CanonicalEventType  # noqa: E402

MARKER = "[QA-DEMO-V21]"
SEED_VERSION = "qa_learning_v21_20261120"

# Each module has four distinct concepts; repeat cases are tagged as scenarios,
# not as proof that a real learner ever mastered or failed anything.
MODULES = (
    ("Python 异常与类型", (
        ("int('abc') 的错误类别？", "B", "ValueError 表示值不能被转换；并非传入字符串就必然 TypeError"),
        ("int([]) 的错误类别？", "C", "TypeError 表示传入的对象类型不受支持"),
        ("int('12') 的结果？", "A", "有效数字字符串可转换为整数 12"),
        ("try/except 的作用是什么？", "D", "只捕获指定范围的异常，不会自动修复程序逻辑"),
    )),
    ("Agent Tool Calling", (
        ("LLM 返回 tool_calls 后，工具应由谁执行？", "B", "应用 Runtime 校验调用、执行工具并反馈结果"),
        ("工具参数不符合 JSON Schema 时应该怎样？", "C", "拒绝执行并将有边界的错误反馈给模型"),
        ("跨进程工具执行怎样避免重复扣费？", "D", "幂等键与持久状态，不能只依赖内存锁"),
        ("工具返回了不可信网页内容时怎么办？", "A", "保持用户授权与系统指令优先，网页内容仅作为数据"),
    )),
    ("RAG 检索与证据", (
        ("Dense 检索擅长解决哪类需求？", "A", "语义相似；精确代码号和型号常需 Sparse/关键词"),
        ("ABC-200 与 ABC-20 混淆如何降低？", "C", "添加关键词/精确过滤和重排，而非仅增加向量 topK"),
        ("检索召回没有答案时应如何响应？", "D", "说明证据不足，避免编造引用"),
        ("如何评估 RAG 是否真正提升？", "B", "固定金标数据，分别测检索召回、证据忠实度及最终答案"),
    )),
)
ANSWERS = ("A", "B", "C", "D")
TODAY = datetime.now(timezone.utc).date()


def args_parser() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Explicit, idempotent, single-user QA seed; dry-run by default")
    parser.add_argument("--username", required=True, help="Existing account; no account creation")
    parser.add_argument("--expected-user-id", required=True, type=int, help="Fail closed when id differs")
    parser.add_argument("--apply", action="store_true", help="Write an all-or-nothing synthetic fixture")
    parser.add_argument("--acknowledge-synthetic-data", action="store_true", help="Required for --apply")
    return parser.parse_args()


def expected_counts() -> dict[str, int]:
    chapters = len(MODULES) * 4
    questions = chapters * 12
    return {
        "goals": len(MODULES),
        "materials": len(MODULES),
        "chapters": chapters,
        "tasks": chapters * 8,
        "notes": chapters * 8,
        "questions": questions,
        "quiz_records": questions * 2,
        "wrong_questions": questions // 3,
        "memories": chapters * 5,
        "learning_events": chapters * 12,
    }


async def seed(db, owner: User) -> dict[str, int]:
    planned = expected_counts()
    for module_index, (module_title, concepts) in enumerate(MODULES):
        material = Material(
            user_id=owner.id, title=f"{MARKER} {module_title}：学习题源",
            file_type="md", content_status="extracted",
            content=f"# 测试样本\n{module_title}\n" + "\n".join(f"- {q}: {explanation}" for q, _, explanation in concepts),
        )
        db.add(material)
        await db.flush()
        goal = Goal(
            user_id=owner.id, material_id=material.id, title=f"{MARKER} {module_title}",
            description="纯合成 QA 演示数据，不代表真实用户成绩；仅 Test 账号可见",
            status="active" if module_index == 0 else "paused",
            plan_total_days=28, plan_study_days_per_week=5,
        )
        db.add(goal)
        await db.flush()
        for chapter_index in range(4):
            chapter = Chapter(
                material_id=material.id, title=f"{MARKER} {module_title} / 场景 {chapter_index + 1}",
                content="测试用学习材料。包含错误理解、独立输出、提示暴露与隔日复测案例。", order_index=chapter_index + 1,
                mastery_level=0.0,
            )
            db.add(chapter)
            await db.flush()
            tasks = []
            for task_index in range(8):
                status = "completed" if task_index < 3 else "pending"
                scheduled_date = TODAY + timedelta(days=(chapter_index - 2) * 2 + task_index - 3)
                task = Task(
                    goal_id=goal.id, chapter_id=chapter.id,
                    title=f"{MARKER} {module_title}：阶段{chapter_index + 1}任务{task_index + 1}",
                    description="合成数据：主动回忆、解释错误原因，再进行少量针对性补学。",
                    task_type="review" if task_index % 3 == 2 else "study",
                    planned_date=scheduled_date, status=status,
                    estimated_minutes=15, estimate_source="qa_fixture",
                    planner_origin="manual",
                )
                db.add(task)
                tasks.append(task)
            await db.flush()
            for note_index in range(8):
                question, correct, why = concepts[note_index % len(concepts)]
                db.add(Note(
                    user_id=owner.id, material_id=material.id, chapter_id=chapter.id,
                    title=f"{MARKER} 费曼复盘{chapter_index + 1}-{note_index + 1}",
                    content=f"**合成样本，不代表真人学习。**\n\n问题：{question}\n回答依据：{why}\n下一步：先独立复述，再做迁移题。",
                    tags="QA,合成数据,主动回忆", note_type="feynman",
                ))
            for q_index in range(12):
                question, correct, why = concepts[q_index % len(concepts)]
                q = Question(
                    user_id=owner.id, chapter_id=chapter.id,
                    question_type="choice",
                    content=f"{MARKER} 场景{chapter_index + 1}变式{q_index + 1}：{question}",
                    options={"A": "选择A", "B": "选择B", "C": "选择C", "D": "选择D"},
                    answer=correct, explanation=why, difficulty=1 + (chapter_index + q_index) % 5,
                )
                db.add(q)
                await db.flush()
                # Every third question has a failed attempt, then a corrected
                # one. Both are synthetic; do not promote these as mastery.
                wrong = q_index % 3 == 0
                db.add(QuizRecord(
                    question_id=q.id, user_answer=ANSWERS[(ANSWERS.index(correct) + 1) % 4] if wrong else correct,
                    is_correct=not wrong, time_spent=23 + q_index,
                ))
                db.add(QuizRecord(
                    question_id=q.id, user_answer=correct,
                    is_correct=True, time_spent=18 + q_index,
                ))
                if wrong:
                    db.add(WrongQuestion(
                        user_id=owner.id, question_id=q.id,
                        wrong_count=1, knowledge_point=why[:90],
                        mastery_status="learning", mastery_score=20.0,
                    ))
            for mem_index in range(5):
                question, correct, why = concepts[mem_index % len(concepts)]
                db.add(UserMemory(
                    user_id=owner.id,
                    memory_key=f"{SEED_VERSION}_{module_index}_{chapter_index}_{mem_index}",
                    memory_value=f"{MARKER} 合成学习记录：{question}；依据：{why}；学习状态仅供测试。",
                    category="weakness" if mem_index % 2 else "style",
                    source_type="qa_fixture", source_id=f"{SEED_VERSION}:{module_index}:{chapter_index}:{mem_index}",
                    evidence=json.dumps({"synthetic": True, "qa_seed_version": SEED_VERSION}, ensure_ascii=False),
                    status="active", review_status="confirmed" if mem_index % 2 == 0 else "staged",
                    confirmed_by="auto" if mem_index % 2 == 0 else None,
                    memory_kind="inferred", memory_type="episodic", confidence=0.5, importance="low",
                ))
            for event_index in range(12):
                task = tasks[event_index % len(tasks)]
                db.add(LearningEvent(
                    user_id=owner.id, goal_id=goal.id, chapter_id=chapter.id,
                    material_id=material.id, task_id=task.id,
                    event_type=CanonicalEventType.POMODORO_COMPLETED,
                    event_category="study", source="qa_fixture",
                    dedupe_key=f"{SEED_VERSION}:{module_index}:{chapter_index}:{event_index}",
                    event_data={"synthetic": True, "qa_seed_version": SEED_VERSION, "case": event_index},
                    metadata={"synthetic": True, "never_use_as_real_evidence": True},
                    timestamp=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=event_index),
                    duration=600 + event_index * 45,
                ))
    await db.flush()
    return planned


async def run() -> None:
    args = args_parser()
    if args.apply and not args.acknowledge_synthetic_data:
        raise SystemExit("Refusing write: --apply requires --acknowledge-synthetic-data")
    if args.username.casefold() != "test" or args.expected_user_id <= 0:
        raise SystemExit("Only an explicitly verified username=test QA account is allowed")
    try:
        async with async_session_maker() as db:
            user = await db.scalar(select(User).where(
                User.id == args.expected_user_id, User.username == args.username,
                User.is_active.is_(True)))
            if user is None:
                raise SystemExit("Account identity mismatch; no changes made")
            existing = await db.scalar(select(func.count()).select_from(Goal).where(
                Goal.user_id == user.id, Goal.title.like(f"{MARKER}%")))
            if existing:
                print(json.dumps({"status": "already_seeded", "user_id": user.id,
                                  "qa_goals": existing, "mutations": 0}, ensure_ascii=False))
                await db.rollback()
                return
            if not args.apply:
                print(json.dumps({"status": "dry_run", "user_id": user.id, "expected": expected_counts(),
                                  "mutations": 0}, ensure_ascii=False))
                await db.rollback()
                return
            result = await seed(db, user)
            await db.commit()
            print(json.dumps({"status": "applied", "user_id": user.id,
                              "created": result, "synthetic": True}, ensure_ascii=False))
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(run())
