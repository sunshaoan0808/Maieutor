"""Create the optional first exercise. Only the learner can produce an attempt."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.i18n import user_locale
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.outcome import GoalOutcomePolicy
from app.models.question import Question
from app.services.concept_service import link_concept, upsert_concept
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import utc_today

STARTER_KEY = "practice:retrieval:v1"
SAMPLE = {
    "zh-CN": (
        "检索样题 · 召回与排序",
        "召回先确定候选文档，排序只会改变这批文档的顺序。先查看候选清单，再看排序和截断位置。",
        [
            ("检索 ABC-200 时，正确手册不在固定的 50 个候选中。只换重排模型能找回它吗？", ["能", "不能"], "不能"),
            ("正确条款已在候选里，但排名第 28，回答模型只读前五条。优先检查哪一步？", ["候选排序和截断", "扩大首轮候选数量"], "候选排序和截断"),
            ("换一份资料后，正确段落始终没进入候选清单。先检查哪一步？", ["调整已有候选的排序", "索引和候选召回"], "索引和候选召回"),
        ],
    ),
    "en-US": (
        "Retrieval practice · Recall and ranking",
        "Retrieval selects candidate documents. Reranking changes their order. Check candidate membership before ranking and truncation.",
        [
            ("The ABC-200 manual is absent from a fixed pool of 50 candidates. Can a new reranker recover it?", ["Yes", "No"], "No"),
            ("The correct clause ranks 28th in the candidate pool. Only the top five reach the model. What do you check first?", ["Ranking and truncation", "Increase the first-stage candidate count"], "Ranking and truncation"),
            ("A new source passage never enters the candidate pool. What do you inspect first?", ["Reorder the existing candidates", "Indexing and retrieval"], "Indexing and retrieval"),
        ],
    ),
}


async def open_starter_practice(db: AsyncSession, uid: int) -> dict[str, int]:
    await lock_user_mutation(db, uid)
    found = await db.scalar(select(Task).join(Goal).where(
        Goal.user_id == uid, Task.planning_idempotency_key == STARTER_KEY,
    ).order_by(Task.id).limit(1))
    if found is not None:
        return {"task_id": found.id, "goal_id": found.goal_id}

    title, note, items = SAMPLE.get(await user_locale(db, uid), SAMPLE["zh-CN"])
    material = Material(user_id=uid, title=title, file_type="txt", content=note, content_status="extracted")
    db.add(material)
    await db.flush()
    chapter = Chapter(material_id=material.id, title=title, content=note, order_index=0)
    goal = Goal(user_id=uid, material_id=material.id, title=title, status="active")
    db.add_all([chapter, goal])
    await db.flush()
    task = Task(goal_id=goal.id, chapter_id=chapter.id, title=title, task_type="practice",
                planned_date=utc_today(), estimated_minutes=3, planner_origin="starter_practice",
                planning_idempotency_key=STARTER_KEY)
    db.add_all([task, GoalOutcomePolicy(goal_id=goal.id, user_id=uid, mode="source_based",
                source_material_id=material.id, daily_remediation_limit=1, retest_delay_days=2)])
    for prompt, options, key in items:
        db.add(Question(user_id=uid, chapter_id=chapter.id, question_type="choice",
                        content=prompt, options=options, answer=key, explanation=note))
    concept = await upsert_concept(db, uid, title, source="structure")
    if concept is not None:
        await link_concept(db, uid, concept.id, "chapter", chapter.id)
    await db.flush()
    return {"task_id": task.id, "goal_id": goal.id}
