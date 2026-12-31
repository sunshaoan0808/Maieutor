"""Today's controls change the kernel input; they never substitute a second decision."""
from __future__ import annotations

from datetime import datetime
import re
from typing import Any
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.learning_decision_kernel import project_today_primary_action
from app.services.learning_focus_service import resolve_learning_focus


_TASK_BOILERPLATE_PREFIX_RE = re.compile(
    r"^(?:继续学习任务|继续学习|继续|完成|复习|学习|准备|巩固|练习|预习|回顾|开始)+"
)
_TASK_BOILERPLATE_SUFFIX_RE = re.compile(
    r"(?:学习任务|的任务|任务|学习|练习|复习|准备|巩固|主教练课堂|课堂|对话)+$"
)
_GENERIC_TASK_TOKENS = frozenset(
    {
        "完成", "学习", "任务", "继续", "章节", "复习", "准备", "练习",
        "巩固", "预习", "回顾", "开始", "今天", "今日", "当前",
    }
)
_SECTION_ONLY = re.compile(
    r"(?:第?[零〇一二三四五六七八九十百千万两0-9]+(?:章|节|课|篇|讲|单元|部分)|(?:chapter|lesson|unit|section)\d+)",
    re.I,
)
# Chinese can sit directly beside a name (学习Java基础). Avoid \b, which
# treats both scripts as word characters. Keep punctuation in C++, C# etc.
_TECH_TERM = re.compile(r"[a-z0-9]+(?:[+#]+)?", re.I | re.ASCII)
_SHORT_CJK_LEAD = (
    r"(?:^|[\s「」『』《》【】\[\]()（）:：,，.。!！?？·\-_/\"'`]"
    r"|继续学习任务|继续学习|继续|完成|复习|学习|准备|巩固|练习|预习|回顾|开始|关于|讲解|理解|掌握|梳理|攻克"
    r"|第?[零〇一二三四五六七八九十百千万两0-9]+(?:章|节|课|篇|讲|单元|部分))"
)


def _clean_material_title(raw: str | None) -> str:
    filename = (raw or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    return re.sub(r"\.(?:pdf|docx?|pptx?|md|epub|txt|html?)$", "", filename, flags=re.I).strip()


def _normalize_match_text(text: str | None) -> str:
    return re.sub(
        r"[\s「」『』《》【】\[\]()（）:：,，.。!！?？·\-_/\"'`]+",
        "",
        (text or "").strip().lower(),
    )


def _extract_task_subject(title: str | None) -> str:
    cleaned = re.sub(r"[「」『』\"'`]", " ", (title or "").strip())
    cleaned = " ".join(cleaned.split())
    prev = None
    while cleaned and cleaned != prev:
        prev = cleaned
        cleaned = _TASK_BOILERPLATE_PREFIX_RE.sub("", cleaned).strip()
        cleaned = _TASK_BOILERPLATE_SUFFIX_RE.sub("", cleaned).strip()
    return cleaned


def _extract_subject_tokens(text: str | None) -> list[str]:
    seen: set[str] = set()
    tokens: list[str] = []
    for raw in re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2,}", text or "", re.I):
        tok = raw.lower()
        if tok in _GENERIC_TASK_TOKENS or tok in seen:
            continue
        seen.add(tok)
        tokens.append(tok)
    return tokens


def _text_matches_topic(text: str | None, topic: str | None) -> bool:
    if not text or not topic:
        return False
    norm_text = _normalize_match_text(text)
    if not norm_text:
        return False
    # Pure boilerplate/generic titles (e.g. "学习", "复习", "任务") carry no specific
    # subject and must never match unrelated conversations such as "法语学习".
    subject = _extract_task_subject(topic)
    norm_subject = _normalize_match_text(subject)
    if len(norm_subject) < 2 or norm_subject in _GENERIC_TASK_TOKENS or _SECTION_ONLY.fullmatch(norm_subject):
        return False
    # Check original tokens before any punctuation stripping or substring
    # fallback. Otherwise Java matches JavaScript and SQL matches NoSQL.
    terms = set(_TECH_TERM.findall(subject.lower()))
    if terms and not terms.issubset(_TECH_TERM.findall(text.lower())):
        return False
    # For short 2-char pure-CJK subjects (e.g. "函数", "导数", "数学", "化学"),
    # require a boundary or study verb before the term so compounds like
    # "虚函数", "偏导数", "离散数学", "生物化学" do not trigger false matches.
    if len(norm_subject) == 2 and re.fullmatch(r"[\u4e00-\u9fff]{2}", norm_subject):
        if not re.search(_SHORT_CJK_LEAD + re.escape(norm_subject), text):
            return False
    norm_raw = _normalize_match_text(topic)
    if len(norm_raw) >= 2 and norm_raw in norm_text:
        return True
    if norm_subject in norm_text:
        return True
    tokens = _extract_subject_tokens(subject)
    if len(tokens) >= 2:
        low_text = text.lower()
        return all(tok in low_text for tok in tokens)
    return False


async def _resolve_task_coach_route(
    db: AsyncSession,
    user_id: int,
    *,
    goal_id: int | None,
    task_title: str,
    task_id: int | None = None,
    chapter_id: int | None = None,
    material_id: int | None = None,
    conversation_id: int | None = None,
) -> tuple[str, int | None]:
    """Resolve the best Coach conversation route to continue studying a task.

    Priority: explicit conversation / chapter binding > unambiguous material
    binding > strict task/topic match. Conflicting material or chapter evidence
    is never overridden by shared keywords or recency; when uncertain, fall
    back to the Coach draft entry without auto-sending.
    """
    from app.models.chat import ChatConversation, ChatMessage, ChatProjectMaterial
    from app.models.goal import Goal, Task
    from app.models.material import Chapter, ChapterLearningState, Material
    from app.services.learning_handoff_service import handoff_material_ids

    resolved_goal_id = goal_id
    resolved_chapter_id = chapter_id
    resolved_title = (task_title or "").strip()

    if task_id is not None:
        task_row = await db.scalar(
            select(Task)
            .join(Goal, Goal.id == Task.goal_id)
            .where(Task.id == task_id, Goal.user_id == user_id)
        )
        if task_row is not None:
            if resolved_goal_id is None:
                resolved_goal_id = int(task_row.goal_id)
            if resolved_chapter_id is None and task_row.chapter_id is not None:
                resolved_chapter_id = int(task_row.chapter_id)
            if not resolved_title and task_row.title:
                resolved_title = task_row.title.strip()

    chapter_material_id: int | None = None
    chapter_title = ""
    if resolved_chapter_id is not None:
        ch_row = (
            await db.execute(
                select(Chapter.id, Chapter.material_id, Chapter.title)
                .join(Material, Material.id == Chapter.material_id)
                .where(Chapter.id == resolved_chapter_id, Material.user_id == user_id)
            )
        ).first()
        if ch_row is not None:
            chapter_material_id = int(ch_row.material_id)
            chapter_title = (ch_row.title or "").strip()
        else:
            resolved_chapter_id = None

    material_ids: list[int] = []
    if chapter_material_id is not None:
        material_ids = [chapter_material_id]
    else:
        if resolved_goal_id is not None:
            goal = await db.scalar(
                select(Goal).where(Goal.id == resolved_goal_id, Goal.user_id == user_id)
            )
            if goal is not None:
                try:
                    material_ids = [int(mid) for mid in await handoff_material_ids(db, user_id, goal)]
                except Exception:
                    material_ids = [int(goal.material_id)] if goal.material_id is not None else []
        if material_id is not None and int(material_id) not in material_ids:
            owned_mid = await db.scalar(
                select(Material.id).where(Material.id == material_id, Material.user_id == user_id)
            )
            if owned_mid is not None:
                material_ids.append(int(owned_mid))

    known_material_ids = set(material_ids)

    # Load chapters belonging to the task's known materials to infer chapter scope
    # when the task title names one chapter and to reject sibling-chapter mismatches.
    sibling_chapter_titles: list[str] = []
    if known_material_ids:
        ch_rows = (
            await db.execute(
                select(Chapter.id, Chapter.title)
                .where(Chapter.material_id.in_(known_material_ids))
                .order_by(Chapter.order_index.asc(), Chapter.id.asc())
            )
        ).all()
        if resolved_chapter_id is None and resolved_title and len(ch_rows) > 1:
            matched_chapters = [
                (int(cid), (ctitle or "").strip())
                for cid, ctitle in ch_rows
                if ctitle and _text_matches_topic(resolved_title, ctitle)
            ]
            if len(matched_chapters) == 1:
                resolved_chapter_id, chapter_title = matched_chapters[0]
        if resolved_chapter_id is not None:
            sibling_chapter_titles = [
                (ctitle or "").strip()
                for cid, ctitle in ch_rows
                if int(cid) != resolved_chapter_id and (ctitle or "").strip()
            ]

    msg_activity = (
        select(
            ChatMessage.conversation_id.label("cid"),
            func.max(ChatMessage.created_at).label("last_msg_at"),
        )
        .group_by(ChatMessage.conversation_id)
        .subquery()
    )

    conv_rows = (
        await db.execute(
            select(
                ChatConversation.id,
                ChatConversation.title,
                ChatConversation.material_id,
                ChatConversation.chapter_id,
                ChatConversation.project_id,
                Chapter.material_id.label("chapter_material_id"),
            )
            .join(msg_activity, msg_activity.c.cid == ChatConversation.id)
            .outerjoin(Chapter, Chapter.id == ChatConversation.chapter_id)
            .where(
                ChatConversation.user_id == user_id,
                ChatConversation.is_archived.is_(False),
            )
            .order_by(msg_activity.c.last_msg_at.desc(), ChatConversation.id.desc())
            .limit(200)
        )
    ).all()

    if conv_rows:
        candidate_ids = [int(row.id) for row in conv_rows]
        project_ids = {int(row.project_id) for row in conv_rows if row.project_id is not None}

        project_materials: dict[int, set[int]] = {}
        project_other_material_titles: dict[int, list[str]] = {}
        known_material_titles: list[str] = []
        other_user_material_titles: list[str] = []
        if known_material_ids:
            all_mat_rows = (
                await db.execute(
                    select(Material.id, Material.title).where(Material.user_id == user_id)
                )
            ).all()
            for mid, mtitle in all_mat_rows:
                cleaned_title = _clean_material_title(mtitle)
                if not cleaned_title:
                    continue
                if int(mid) in known_material_ids:
                    known_material_titles.append(cleaned_title)
                else:
                    other_user_material_titles.append(cleaned_title)
        if project_ids:
            pm_rows = (
                await db.execute(
                    select(ChatProjectMaterial.project_id, Material.id, Material.title)
                    .join(Material, Material.id == ChatProjectMaterial.material_id)
                    .where(
                        ChatProjectMaterial.project_id.in_(project_ids),
                        Material.user_id == user_id,
                    )
                )
            ).all()
            for pid, mid, mtitle in pm_rows:
                pid_i, mid_i = int(pid), int(mid)
                project_materials.setdefault(pid_i, set()).add(mid_i)
                if mid_i not in known_material_ids and (mtitle or "").strip():
                    cleaned_title = _clean_material_title(mtitle)
                    if cleaned_title:
                        project_other_material_titles.setdefault(pid_i, []).append(cleaned_title)

        first_user_msg_subq = (
            select(
                ChatMessage.conversation_id.label("cid"),
                func.min(ChatMessage.id).label("first_id"),
            )
            .where(
                ChatMessage.conversation_id.in_(candidate_ids),
                ChatMessage.role == "user",
            )
            .group_by(ChatMessage.conversation_id)
            .subquery()
        )
        opening_rows = (
            await db.execute(
                select(ChatMessage.conversation_id, ChatMessage.content).join(
                    first_user_msg_subq,
                    ChatMessage.id == first_user_msg_subq.c.first_id,
                )
            )
        ).all()
        opening_by_cid = {int(cid): (content or "") for cid, content in opening_rows}

        def _conv_eff_material(row: Any) -> int | None:
            if row.material_id is not None:
                return int(row.material_id)
            if row.chapter_material_id is not None:
                return int(row.chapter_material_id)
            return None

        def _matches_target_text(row: Any) -> bool:
            ctitle = row.title or ""
            opening = opening_by_cid.get(int(row.id), "")
            if resolved_title and (
                _text_matches_topic(ctitle, resolved_title)
                or _text_matches_topic(opening, resolved_title)
            ):
                return True
            if chapter_title and (
                _text_matches_topic(ctitle, chapter_title)
                or _text_matches_topic(opening, chapter_title)
            ):
                return True
            return False

        def _matches_sibling_chapter(row: Any) -> bool:
            if not sibling_chapter_titles:
                return False
            ctitle = row.title or ""
            return any(_text_matches_topic(ctitle, sib) for sib in sibling_chapter_titles)

        def _has_conflict(row: Any) -> bool:
            eff_mat = _conv_eff_material(row)
            if known_material_ids:
                if eff_mat is not None and eff_mat not in known_material_ids:
                    return True
                if eff_mat is None:
                    opening = opening_by_cid.get(int(row.id))
                    if row.project_id is not None:
                        pmats = project_materials.get(int(row.project_id), set())
                        if pmats and pmats.isdisjoint(known_material_ids):
                            return True
                        # Reject conflicting project-only chats before ranking;
                        # the final topic fallback must not admit them again.
                        other_titles = project_other_material_titles.get(int(row.project_id), ())
                        if any(_text_matches_topic(row.title, title) or _text_matches_topic(opening, title)
                               for title in other_titles):
                            return True
                    # Reject unbound conversations that explicitly name another
                    # textbook owned by this user unless they also name the target book.
                    if other_user_material_titles and any(
                        _text_matches_topic(row.title, title) or _text_matches_topic(opening, title)
                        for title in other_user_material_titles
                    ) and not any(
                        _text_matches_topic(row.title, title) or _text_matches_topic(opening, title)
                        for title in known_material_titles
                    ):
                        return True
            if resolved_chapter_id is not None:
                if row.chapter_id is not None and int(row.chapter_id) != resolved_chapter_id:
                    return True
                if row.chapter_id is None and _matches_sibling_chapter(row) and not _matches_target_text(row):
                    return True
            return False

        eligible = [row for row in conv_rows if not _has_conflict(row)]
        eligible_by_id = {int(row.id): row for row in eligible}

        # Tier 1: Explicit conversation or chapter binding.
        if conversation_id is not None and int(conversation_id) in eligible_by_id:
            cid = int(conversation_id)
            return f"/conversations/{cid}", cid

        if resolved_chapter_id is not None:
            last_ch_cid = await db.scalar(
                select(ChapterLearningState.last_conversation_id).where(
                    ChapterLearningState.user_id == user_id,
                    ChapterLearningState.chapter_id == resolved_chapter_id,
                )
            )
            if last_ch_cid is not None and int(last_ch_cid) in eligible_by_id:
                cid = int(last_ch_cid)
                return f"/conversations/{cid}", cid

            for row in eligible:
                if row.chapter_id is not None and int(row.chapter_id) == resolved_chapter_id:
                    cid = int(row.id)
                    return f"/conversations/{cid}", cid

        # Tier 2: Direct material binding or project binding still requires positive
        # task/chapter/topic evidence — sharing a textbook or project alone cannot
        # prove two study sessions belong to the same task.
        if known_material_ids:
            direct_mat_rows = [row for row in eligible if _conv_eff_material(row) in known_material_ids]
            for row in direct_mat_rows:
                if _matches_target_text(row):
                    cid = int(row.id)
                    return f"/conversations/{cid}", cid

            for row in eligible:
                if (row.project_id is not None and _conv_eff_material(row) is None
                        and project_materials.get(int(row.project_id), set()) & known_material_ids
                        and _matches_target_text(row)):
                    cid = int(row.id)
                    return f"/conversations/{cid}", cid

        # Tier 3: Unbound or cross-checked conversation with explicit task/topic match
        # (never bypassing material/chapter conflict filtering above).
        for row in eligible:
            if _matches_target_text(row):
                cid = int(row.id)
                return f"/conversations/{cid}", cid

    prompt = f"继续学习任务「{resolved_title}」" if resolved_title else "继续今天的学习任务"
    return f"/?ask={quote(prompt)}", None


async def resolve_today_primary_action(
    db: AsyncSession, user_id: int, *, now: datetime | None = None,
    available_minutes: int | None = None, exclude_action_id: str | None = None,
    skip_review_today: bool = False, goal_id: int | None = None,
) -> dict[str, Any]:
    if available_minutes is not None and not 0 <= available_minutes <= 1440:
        raise ValueError("available_minutes 必须在 0 到 1440 之间")
    excluded = (exclude_action_id or "").strip() or None
    if excluded and not re.fullmatch(r"(action|micro)-[0-9a-f]{20}", excluded):
        raise ValueError("exclude_action_id 格式无效")
    result = await resolve_learning_focus(
        db, user_id, goal_id=goal_id, now=now, action_only=True, explicit_minutes=available_minutes,
        skip_review_today=skip_review_today, excluded_action_ids=(excluded,) if excluded else (),
    )
    decision = result["_decision"]
    payload = project_today_primary_action(decision, counts=result["counts"])
    action = payload["primary_action"]
    # v1 clients and launch receipts use the domain kind as the reason code.
    action["meta"]["reason_code"] = decision.primary.kind
    if decision.primary.is_micro:
        action["kind"] = "continue_chapter"
    if result["primary_focus"].get("review_group"):
        action["meta"]["review_group"] = result["primary_focus"]["review_group"]
        action["badge"] = result["primary_focus"]["evidence_label"]
    # Task actions prefer the concrete lesson chapter, then the practice form, and
    # only fall back to the Coach conversation when neither route is available.
    if decision.primary.kind in ("continue_task", "prepare_task"):
        from app.models.goal import Goal, Task

        primary = decision.primary
        resolved_goal_id = primary.goal_id
        resolved_chapter_id = primary.chapter_id
        if resolved_chapter_id is None and primary.task_id is not None:
            task_row = (
                await db.execute(
                    select(Task.chapter_id, Task.goal_id)
                    .join(Goal, Goal.id == Task.goal_id)
                    .where(Task.id == primary.task_id, Goal.user_id == user_id)
                )
            ).first()
            if task_row is not None:
                if task_row.chapter_id is not None:
                    resolved_chapter_id = int(task_row.chapter_id)
                if resolved_goal_id is None and task_row.goal_id is not None:
                    resolved_goal_id = int(task_row.goal_id)

        current_route = action.get("route")
        has_practice_route = isinstance(current_route, str) and current_route.startswith("/practice/")
        if resolved_chapter_id is not None and resolved_goal_id is not None:
            if has_practice_route:
                action["meta"]["practice_route"] = current_route
            action["route"] = f"/lesson/{resolved_goal_id}/{resolved_chapter_id}"
            action["meta"].setdefault("chapter_id", int(resolved_chapter_id))
        elif has_practice_route:
            action["meta"]["practice_route"] = current_route
        else:
            coach_route, conv_id = await _resolve_task_coach_route(
                db,
                user_id,
                goal_id=resolved_goal_id,
                task_id=primary.task_id,
                task_title=primary.title,
                chapter_id=resolved_chapter_id,
                material_id=primary.material_id,
                conversation_id=primary.conversation_id,
            )
            if conv_id is not None:
                action["meta"]["conversation_id"] = conv_id
            else:
                action["meta"].pop("conversation_id", None)
            action["route"] = coach_route
    brief = result["rolling_brief"]
    fallback = bool(excluded and decision.action_id == excluded)
    note = "当前没有其他合适的替代学习项，仍保留原推荐；原项目未被永久跳过。" if fallback else ""
    parts = []
    if available_minutes is not None:
        parts.append(f"本次限时 {available_minutes} 分钟")
    if skip_review_today:
        parts.append("今日暂不主动复习")
    if excluded:
        parts.append("暂无其他替代项，已保留原推荐" if fallback else "本轮已换一个（原项保留）")
    if goal_id is not None:
        parts.append(f"已限定目标 #{goal_id}")
    summary = " · ".join(parts)
    return {
        **payload,
        "reason": decision.reason + (f"（{note or summary}）" if parts else ""),
        "evidence": {
            "primary_kind": decision.primary.kind, "priority_tier": decision.primary.priority_tier,
            "evidence_label": action["badge"], "rolling_brief_focus": brief["focus"],
            "estimated_minutes": action["estimated_minutes"], "active_directives": result["active_directives"],
            "excluded_reasons": result["excluded_reasons"],
        },
        "rolling_brief": brief,
        "adjustment_applied": {
            "adjusted": bool(parts), "scope": "today" if skip_review_today else "turn" if parts else "default",
            "available_minutes": available_minutes, "excluded_action_id": excluded,
            "skip_review_today": skip_review_today, "goal_id": goal_id,
            "fallback_to_original": fallback, "fallback_note": note, "summary": summary,
        },
    }
