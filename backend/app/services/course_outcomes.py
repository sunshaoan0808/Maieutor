"""课程级学习目标生成：3–5 条可检验的目标，并绑定对应课时。"""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.chapter_quiz_ai import parse_json
from app.services.curriculum_quality import normalize_course_outcomes
from app.utils.prompt_safety import wrap_untrusted_context


def _lesson_lines(chapters: list) -> str:
    lines: list[str] = []
    for chapter in chapters[:120]:
        objective = ""
        lesson_json = getattr(chapter, "lesson_json", None)
        if isinstance(lesson_json, dict):
            objective = str(lesson_json.get("objective") or "").strip()
        suffix = f"｜本课目标：{objective[:120]}" if objective else ""
        lines.append(f"[{chapter.id}] {chapter.title}{suffix}")
    return "\n".join(lines)


def _prompt(goal, material, chapters: list, language: str) -> str:
    course = wrap_untrusted_context(
        "Course structure",
        _lesson_lines(chapters),
        source=f"goal:{getattr(goal, 'id', '')}",
    )
    return f"""You are designing a short, teachable course from a source book or paper.

Write in the same language as the learner ({language}).
Return STRICT JSON only:
{{"outcomes":[{{"text":"one measurable learning outcome starting with 能/Can","lesson_ids":[chapter ids]}}]}}

Rules:
- Return exactly 3 to 5 outcomes for the WHOLE course, not per chapter.
- Every outcome must be observable and checkable (explain / choose / diagnose / calculate / design), not vague ("understand the book").
- Cover the course from foundation to application; do not duplicate the same outcome.
- lesson_ids MUST contain only the numeric ids shown in square brackets and point to the lessons that support this outcome.
- Ground every outcome in the supplied course structure. Do not invent chapters.

Course title: {getattr(goal, "title", "")}
Material title: {getattr(material, "title", "") if material else ""}
{course}"""


async def generate_course_outcomes(provider, goal, material, chapters: list, language: str = "zh") -> list[dict]:
    last_error: Exception | None = None
    for _attempt in range(2):
        try:
            raw = await provider.chat(
                messages=[{"role": "user", "content": _prompt(goal, material, chapters, language)}],
                system_prompt=language,
            )
            parsed = parse_json(raw)
            outcomes = normalize_course_outcomes(parsed, [int(chapter.id) for chapter in chapters])
            return outcomes
        except Exception as exc:  # noqa: BLE001 - same fail-closed retry policy as lesson packs
            last_error = exc
    raise ValueError("课程目标生成失败") from last_error


async def generate_and_store_course_outcomes(
    db: AsyncSession,
    goal,
    material,
    chapters: list,
    provider,
    language: str = "zh",
) -> list[dict]:
    outcomes = await generate_course_outcomes(provider, goal, material, chapters, language)
    goal.course_outcomes = outcomes
    await db.flush()
    return outcomes
