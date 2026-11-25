"""Import learner-supplied keyed questions into an owned source, without creating attempts."""
import csv
import io

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.outcome import GoalOutcomePolicy
from app.models.question import Question
from app.services.concept_service import link_concept, upsert_concept
from app.services.outcome_service import objective_answer_matches, policy_for

HEADERS = {"题目": "question", "参考答案": "answer", "答案": "answer", "选项": "options",
           "解析": "explanation", "知识点": "concept"}
BANK_CHAPTER = "练习题库"


def read_bank(raw: str) -> list[dict]:
    reader = csv.reader(io.StringIO(raw.lstrip("\ufeff"), newline=""), strict=True)
    try:
        columns = [HEADERS.get(s.strip(), s.strip().lower()) for s in next(reader, [])]
        if (not {"question", "answer"}.issubset(columns) or len(columns) != len(set(columns))
                or set(columns) - set(HEADERS.values())):
            raise HTTPException(422, "CSV 表头需要题目和参考答案，可选列为选项、解析、知识点。")
        items = []
        for row in reader:
            if not any(s.strip() for s in row):
                continue
            if len(row) != len(columns) or len(items) >= 80:
                raise HTTPException(422, "请检查 CSV 各行列数，每次最多导入 80 题。")
            item = dict(zip(columns, (s.strip() for s in row)))
            if (not item["question"] or not item["answer"] or len(item["question"]) > 4000
                    or len(item["answer"]) > 1000 or len(item.get("explanation", "")) > 4000
                    or len(item.get("concept", "")) > 100 or any("\x00" in s for s in row)):
                raise HTTPException(422, "请检查题目和参考答案是否填写，以及各列长度。")
            options = [s.strip() for s in item.get("options", "").split("|")] if item.get("options") else []
            if options:
                if (not 2 <= len(options) <= 12 or not all(options) or any(len(o) > 500 for o in options)
                        or len(set(o.casefold() for o in options)) != len(options)):
                    raise HTTPException(422, "选择题需要 2 至 12 个不同选项，用竖线分隔。")
                probe = Question(question_type="choice", options=options, answer=item["answer"])
                if sum(objective_answer_matches(probe, opt) for opt in options) != 1:
                    raise HTTPException(422, "选择题参考答案须唯一对应一个选项。")
            items.append({**item, "options": options or None})
    except csv.Error as exc:
        raise HTTPException(422, "CSV 格式无法读取，请使用 UTF-8 编码并检查引号。") from exc
    if not items:
        raise HTTPException(422, "CSV 中还没有题目。")
    return items


async def import_practice_bank(db: AsyncSession, uid: int, task: Task, goal: Goal, raw: str) -> dict:
    items = read_bank(raw)
    policy = await policy_for(db, uid, goal.id)
    material_id = (policy.source_material_id if policy else None) or goal.material_id
    chapter = None
    if task.chapter_id:
        chapter = await db.scalar(select(Chapter).join(Material).where(
            Chapter.id == task.chapter_id, Material.user_id == uid,
        ))
        if chapter is None or (material_id and chapter.material_id != material_id):
            raise HTTPException(409, "任务章节与目标题源不一致，请在目标验收设置中核对资料。")
        material_id = chapter.material_id
    if material_id is None:
        material = Material(user_id=uid, title=(goal.title[:160] + " · " + BANK_CHAPTER), file_type="txt",
                            content=raw.lstrip("\ufeff"), content_status="extracted")
        db.add(material)
        await db.flush()
        material_id = material.id
        goal.material_id = material_id
    elif not await db.scalar(select(Material.id).where(Material.user_id == uid, Material.id == material_id)):
        raise HTTPException(404, "关联资料不存在")
    if chapter is None:
        chapter = await db.scalar(select(Chapter).where(
            Chapter.material_id == material_id, Chapter.title == BANK_CHAPTER,
        ).order_by(Chapter.id).limit(1))
        if chapter is None:
            chapter = Chapter(material_id=material_id, title=BANK_CHAPTER)
            db.add(chapter)
            await db.flush()
    if policy is None:
        db.add(GoalOutcomePolicy(goal_id=goal.id, user_id=uid, source_material_id=material_id, mode="source_based"))
    elif policy.source_material_id is None:
        policy.source_material_id = material_id
    existing = {q.content.strip(): q for q in await db.scalars(select(Question).where(
        Question.user_id == uid, Question.chapter_id == chapter.id,
        Question.content.in_({item["question"] for item in items}),
    ).order_by(Question.id))}
    added = 0
    for item in items:
        prompt, key, options = item["question"], item["answer"], item["options"]
        question = existing.get(prompt)
        if question is not None:
            if (question.options or None) != options or not objective_answer_matches(question, key):
                raise HTTPException(409, "同一题目已有不同的选项或参考答案，请核对后重新导入。")
            continue
        question = Question(user_id=uid, chapter_id=chapter.id, content=prompt,
                            question_type="choice" if options else "fill_blank", options=options,
                            answer=key, explanation=item.get("explanation") or None)
        db.add(question)
        existing[prompt] = question
        added += 1
        if item.get("concept"):
            await db.flush()
            concept = await upsert_concept(db, uid, item["concept"], source="structure")
            if concept:
                await link_concept(db, uid, concept.id, "question", question.id)
    await db.flush()
    return {"first_question_id": existing[items[0]["question"]].id, "added": added, "duplicates": len(items) - added, "material_id": material_id}
