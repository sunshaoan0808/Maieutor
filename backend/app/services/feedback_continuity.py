"""Factual continuity between persisted attempts; never infer long-term mastery."""
import hashlib
from sqlalchemy import select
from app.models.progress import OutputEvaluation
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.question import ReviewSchedule
from app.utils.utc import to_utc_iso

_RANK = {"wrong": 0, "partial": 1, "covered": 2, "correct": 2}


def reference_signature(snapshot):
    # Compare the same reference and rubric, even when no content_hash exists.
    value = "\n".join(str(snapshot.get(k) or "") for k in (
        "chapter_id", "grounding", "reference_text", "rubric"))
    return hashlib.sha256(value.encode()).hexdigest()


def concept_changes(previous, current):
    old = {c["concept_id"]: c for c in previous if c.get("concept_id") is not None}
    changes = []
    for item in current:
        before = old.get(item.get("concept_id"))
        if before is None or before.get("verdict") not in _RANK or item.get("verdict") not in _RANK:
            continue
        delta = _RANK[item["verdict"]] - _RANK[before["verdict"]]
        changes.append({
            "concept_id": item["concept_id"], "name": item.get("name", before.get("name", "")),
            "before": before["verdict"], "after": item["verdict"],
            "change": "improved" if delta > 0 else "needs_attention" if delta < 0 else "unchanged",
        })
    return changes


async def evaluation_comparison(db, uid, row, snapshot):
    previous = await db.scalar(select(OutputEvaluation).where(
        OutputEvaluation.user_id == uid, OutputEvaluation.task_id == row.task_id,
        OutputEvaluation.id < row.id,
    ).order_by(OutputEvaluation.id.desc()).limit(1))
    result = {"comparable": False, "reason": "first_attempt", "changes": []}
    if previous is None:
        return result
    result.update(previous_id=previous.id, previous_at=to_utc_iso(previous.created_at), kind="evaluation")
    meta = previous.assessment_meta or {}
    if previous.output_text == row.output_text:
        result["reason"] = "same_answer"
    elif row.grounding == "task_only":
        result["reason"] = "no_reference"
    elif meta.get("reference_signature") != reference_signature(snapshot):
        result["reason"] = "reference_changed"
    elif previous.evaluator != row.evaluator:
        result["reason"] = "evaluator_changed"
    else:
        changes = concept_changes(previous.concept_results or [], row.concept_results or [])
        result.update(comparable=bool(changes), reason=None if changes else "no_shared_concepts", changes=changes)
    return result


async def evaluation_next_step(db, uid, row):
    weak = [c for c in row.concept_results or [] if c.get("verdict") in ("partial", "wrong", "missing")]
    schedule = await db.scalar(select(ReviewSchedule).where(
        ReviewSchedule.user_id == uid, ReviewSchedule.item_type == "chapter",
        ReviewSchedule.item_id == row.chapter_id, ReviewSchedule.is_archived.is_(False),
        ReviewSchedule.status == "pending",
    ).limit(1)) if row.chapter_id else None
    return {
        "kind": "quiz" if row.chapter_id else "revise",
        "chapter_id": row.chapter_id, "material_id": row.material_id,
        "focus_concepts": [{"id": c["concept_id"], "name": c["name"]} for c in weak],
        "review_at": to_utc_iso(schedule.scheduled_date) if schedule else None,
    }


def _quiz_concepts(items, concepts):
    names = {c["id"]: c["name"] for c in concepts}
    grouped = {}
    for item in items:
        cid = item.get("concept_id")
        if cid not in names or item.get("verdict") not in _RANK:
            continue
        # Multiple questions on one concept: preserve the weakest observed result.
        if cid not in grouped or _RANK[item["verdict"]] < _RANK[grouped[cid]["verdict"]]:
            grouped[cid] = {"concept_id": cid, "name": names[cid], "verdict": item["verdict"]}
    return list(grouped.values())


async def quiz_followup(db, uid, chapter, concepts):
    """Snapshot the latest feedback, constrained to this owner/chapter/source."""
    source_hash = hashlib.sha256(chapter.content.encode()).hexdigest()
    quiz = await db.scalar(select(ChapterQuizAttempt).where(
        ChapterQuizAttempt.user_id == uid, ChapterQuizAttempt.chapter_id == chapter.id,
        ChapterQuizAttempt.status == "completed",
    ).order_by(ChapterQuizAttempt.submitted_at.desc(), ChapterQuizAttempt.id.desc()).limit(1))
    evaluation = await db.scalar(select(OutputEvaluation).where(
        OutputEvaluation.user_id == uid, OutputEvaluation.chapter_id == chapter.id,
    ).order_by(OutputEvaluation.created_at.desc(), OutputEvaluation.id.desc()).limit(1))
    candidates = []
    if quiz and quiz.source_json.get("source_hash") == source_hash:
        candidates.append((quiz.submitted_at, {
            "kind": "quiz", "previous_id": quiz.id, "previous_at": to_utc_iso(quiz.submitted_at),
            "concepts": _quiz_concepts((quiz.grade_json or {}).get("items", []), concepts),
            "avoid_questions": [q["question"] for q in quiz.questions_json],
            "grading_model": quiz.source_json.get("grading_model"),
            "rubric_version": quiz.source_json.get("rubric_version"),
        }))
    if evaluation and (evaluation.assessment_meta or {}).get("chapter_content_hash") == source_hash:
        allowed = {c["id"] for c in concepts}
        candidates.append((evaluation.created_at, {
            "kind": "evaluation", "previous_id": evaluation.id,
            "previous_at": to_utc_iso(evaluation.created_at),
            "concepts": [c for c in evaluation.concept_results or [] if c["concept_id"] in allowed],
            "avoid_questions": [],
        }))
    if not candidates:
        return None
    result = max(candidates, key=lambda item: item[0])[1]
    result["focus_concepts"] = [
        {"id": c["concept_id"], "name": c["name"]}
        for c in result["concepts"] if c["verdict"] in ("partial", "wrong", "missing")
    ][:3]
    return result


def quiz_comparison(source, grade, model):
    previous = source.get("followup")
    result = {"comparable": False, "reason": "first_attempt", "changes": []}
    if not previous:
        return result
    result.update(previous_id=previous["previous_id"], previous_at=previous["previous_at"], kind=previous["kind"])
    if previous["kind"] != "quiz":
        result["reason"] = "practice_mode_changed"
    elif previous.get("grading_model") != model or previous.get("rubric_version") != source["rubric_version"]:
        result["reason"] = "evaluator_changed"
    else:
        changes = concept_changes(previous["concepts"], _quiz_concepts(grade["items"], source.get("concepts", [])))
        result.update(comparable=bool(changes), reason=None if changes else "no_shared_concepts", changes=changes)
    return result
