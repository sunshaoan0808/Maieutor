"""自然语言写入流程（自 app.services.agent_service 拆出，切片 2）。

纯搬移：`has_explicit_write_veto`、`may_propose_write`、`_heuristic_write_intent`、
`_detect_agent_write_intent`、`_annotate_write_draft_duplicates`、
`build_agent_write_draft`、`execute_agent_write_draft` 与 `_EXPLICIT_DRAFT_VETO`。
行为零变更；`agent_service.py` 重新导出全部符号。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.i18n import language_instruction, user_locale
from app.models.daily_plan import DailyPlan
from app.models.goal import Goal, Task
from app.models.note import Note
from app.services.agent_service_helpers import (
    UNFINISHED_TASK_STATUSES,
    _NOTE_REQUEST,
    _POLITE_WRITE,
    _WRITE_PREFIX,
    _WRITE_VETO,
    _classify_note,
    _compact_text,
    _extract_json_object,
    _extract_plan_items,
    _goal_task_draft_from_message,
    _normalize_match_text,
    _parse_agent_date,
    _sanitize_write_intent,
    _similar_text,
    write_request_kind,
)
from app.services.knowledge_source_service import register_note_source
from app.services.plan_integrity_service import render_plan
from app.services.user_today import user_today
from app.utils.mutation_lock import lock_user_mutation

logger = logging.getLogger(__name__)

_EXPLICIT_DRAFT_VETO = re.compile(
    r'(?:^|[，,。；;\s])(?:算了|取消)(?:吧|好了)?(?:[，,。；;!！]|$)|'
    r'(?:不(?:用|要|必|需要|想|许)?|(?<![识区辨鉴判甄分特个级类性告辞道离永久阔派国界组班科门差之])别(?!人|的|处|样)|无需|勿)(?:再|帮我|给我|做任何)*'
    r'(?:记(?:笔记|录|下)|写入|保存|存到|(?:创建|新建|添加)(?:一条|一篇|一个|个)?(?:笔记|任务|目标|计划|日程|待办|todo)|(?:加入|加到|添加到|写到|放到)(?:今天|今日|明天|明日)?的?(?:计划|日程|待办|任务|笔记|todo))|'
    r'\b(?:cancel|never mind|(?:do not|don\'t|never)\s+(?:save|record|create|add|write))\b',
    re.I,
)



def has_explicit_write_veto(message: str) -> bool:
    """Return True only when the user explicitly refuses writing/saving in this turn."""
    from app.services.learning_directives import strip_quoted_spans

    text = strip_quoted_spans((message or '').strip()).strip()
    if not text:
        return False
    return bool(_EXPLICIT_DRAFT_VETO.search(text))



def may_propose_write(message: str, intent: str) -> bool:
    """A model may fulfil a distinct request after teaching, subject to later vetoes."""
    from app.services.learning_directives import strip_quoted_spans

    text = strip_quoted_spans(message)
    if _WRITE_VETO.search(text) or re.match(r'^(?:比如|例如|如果|假设|翻译|举例|假如|translate\b|if\b)', text, re.I):
        return False
    return any(write_request_kind(clause) == intent for clause in re.split(
        r'[。；;\n]|(?:[,，]\s*)?(?:然后|再帮我|并且|顺便|\band then\b)\s*', text, flags=re.I))

def _heuristic_write_intent(message: str, today: date) -> dict[str, Any]:
    text = (message or '').strip()
    kind = write_request_kind(text)
    if polite := _POLITE_WRITE.match(text):
        text = text[polite.end():].rstrip('吗呢?？。 ')
    if kind == 'create_note':
        request = _WRITE_PREFIX.sub('', text, count=1)
        content = _NOTE_REQUEST.sub('', request, count=1).lstrip(' \t\n:：，,-')
        if not content or request.startswith(('把', '将')):
            return {'intent': 'none', 'confidence': 0.0, 'summary': '', 'draft': {}}
        # Strip an optional destination, but never strip words inside the
        # supplied note (for example a note about how to take notes).
        content = re.sub(r'^(?:到|进)(?:我的)?笔记[里中]?[:：,，]\s*', '', content) or content
        title = _compact_text(content.splitlines()[0], 48) or "对话笔记"
        note_type, tags = _classify_note(content, text)
        if "对话记录" not in tags:
            tags.append("对话记录")
        return {
            "intent": "create_note",
            "confidence": 0.78,
            "summary": f"创建{tags[0] if tags else '笔记'}「{title}」",
            "draft": {
                "title": title,
                "content": content,
                "note_type": note_type,
                "tags": tags[:12],
            },
        }

    if kind == 'add_daily_plan_items':
        tasks = _extract_plan_items(text, today)
        return {
            "intent": "add_daily_plan_items",
            "confidence": 0.82,
            "summary": f"加入 {len(tasks)} 条到当天计划",
            "draft": {
                "date": tasks[0]["planned_date"] if tasks else today.isoformat(),
                "items": tasks,
                "also_create_tasks": False,
            },
        }

    if kind == 'create_goal_tasks':
        draft = _goal_task_draft_from_message(text, today)
        goal_title = draft["goal_title"]
        tasks = draft["tasks"]

        return {
            "intent": "create_goal_tasks",
            "confidence": 0.7,
            "summary": f"创建/复用目标「{goal_title}」，并安排 {len(tasks)} 个任务",
            "draft": draft,
        }

    return {"intent": "none", "confidence": 0.0, "summary": "", "draft": {}}

async def _detect_agent_write_intent(db: AsyncSession, user_id: int, message: str, today: date) -> dict[str, Any]:
    prompt = (
        "判断用户是否在请求你写入学习系统数据。只在用户明确要求记录、保存、创建、添加、安排时返回写入意图；"
        "普通提问、讨论、解释、聊天必须返回 none。\n"
        "支持三类写入：create_note（笔记/灵感/想法）、add_daily_plan_items（用户确认后创建正式任务并同步计划文档）、create_goal_tasks（创建目标与任务）。\n"
        "如果用户说“今天的任务/计划/待办是...”，优先返回 add_daily_plan_items，而不是 create_goal_tasks。\n"
        "note_type 只能使用 general|idea|method|summary|question|resource。\n"
        "输出严格 JSON，不要 Markdown：\n"
        "{"
        "\"intent\":\"none|create_note|add_daily_plan_items|create_goal_tasks\","
        "\"confidence\":0.0,"
        "\"summary\":\"简短中文摘要\","
        "\"note\":{\"title\":\"\",\"content\":\"\",\"note_type\":\"general|idea|method|summary|question|resource\",\"tags\":[\"\"]},"
        "\"plan\":{\"date\":\"YYYY-MM-DD|今天|明天\",\"items\":[{\"title\":\"\",\"description\":\"\",\"task_type\":\"learn|review|practice|summarize\",\"planned_date\":\"YYYY-MM-DD|今天|明天\"}],\"also_create_tasks\":false},"
        "\"goal\":{\"title\":\"\",\"description\":\"\",\"tasks\":[{\"title\":\"\",\"description\":\"\",\"task_type\":\"learn|review|practice|summarize\",\"planned_date\":\"YYYY-MM-DD|今天|明天\"}]}"
        "}\n"
        f"今天日期：{today.isoformat()}\n"
        f"用户消息：{message[:3000]}"
    )
    provider = None
    try:
        from app.ai.factory import AIProviderFactory

        from app.services.silent_ai_policy import call_silent_chat

        provider = await AIProviderFactory.create_provider(db=db, scenario="agent_planner", user_id=user_id)
        raw = await call_silent_chat(
            provider,
            [{"role": "user", "content": prompt}],
            system_prompt="你是学习系统的安全工具路由器，只输出 JSON。\n" + language_instruction(await user_locale(db, user_id)),
            temperature=0.1,
            base_max_tokens=800,
            reasoning_max_tokens=2000,
            timeout=max(1.0, float(getattr(settings, "AGENT_LLM_PLANNER_TIMEOUT_SECONDS", 12.0) or 12.0)),
        )
        return _sanitize_write_intent(_extract_json_object(raw or ""), message, today)
    except Exception as exc:
        logger.info("Agent write intent detection fell back to heuristics: %s", exc)
        return _heuristic_write_intent(message, today)
    finally:
        from app.ai.base import close_provider_safely

        await close_provider_safely(provider)

async def _annotate_write_draft_duplicates(db: AsyncSession, user_id: int, intent: dict[str, Any]) -> dict[str, Any]:
    intent = json.loads(json.dumps(intent, ensure_ascii=False))
    draft = intent.get("draft") or {}
    duplicates: list[str] = []
    if intent.get("intent") == "create_note":
        title_key = _normalize_match_text(draft.get("title"))
        content_key = _normalize_match_text(draft.get("content"))
        result = await db.execute(select(Note).where(Note.user_id == user_id).order_by(Note.updated_at.desc()).limit(50))
        for note in result.scalars().all():
            if _normalize_match_text(note.title) == title_key or (content_key and _normalize_match_text(note.content) == content_key):
                duplicates.append(f"可能已存在同名/同内容笔记：{note.title}")
                draft["duplicate_note_id"] = note.id
                break
    elif intent.get("intent") == "add_daily_plan_items":
        plan_date = str(draft.get("date") or (await user_today(db, user_id)).isoformat())[:10]
        draft["date"] = plan_date
        result = await db.execute(select(DailyPlan).where(DailyPlan.user_id == user_id, DailyPlan.date == plan_date))
        row = result.scalar_one_or_none()
        existing_content = await render_plan(db, row) if row else ""
        existing_lines = [re.sub(r"^[-*]\s*\[[ xX]\]\s*", "", line).strip() for line in existing_content.splitlines()]
        existing_lines = [re.sub(r"^[📖📝⚠️❌✅💡\s]+", "", line).strip() for line in existing_lines if line.strip()]
        for item in draft.get("items") or []:
            if not isinstance(item, dict):
                continue
            title = _compact_text(item.get("title"), 120)
            item["title"] = title
            item["planned_date"] = str(item.get("planned_date") or plan_date)[:10]
            item["duplicate"] = any(_similar_text(title, line) for line in existing_lines)
            if item["duplicate"]:
                duplicates.append(f"跳过当天计划重复项：{title}")
        if row:
            draft["existing_plan_id"] = row.id
    elif intent.get("intent") == "create_goal_tasks":
        goal_title = str(draft.get("goal_title") or "")
        goal_key = _normalize_match_text(goal_title)
        result = await db.execute(select(Goal).where(Goal.user_id == user_id, Goal.status == "active"))
        goals = list(result.scalars().all())
        matched_goal = next((g for g in goals if _normalize_match_text(g.title) == goal_key), None)
        if matched_goal:
            draft["existing_goal_id"] = matched_goal.id
            duplicates.append(f"将复用已有目标：{matched_goal.title}")
            task_result = await db.execute(select(Task).where(Task.goal_id == matched_goal.id))
            existing_tasks = list(task_result.scalars().all())
            existing_keys = {
                (_normalize_match_text(t.title), t.planned_date.isoformat() if t.planned_date else "")
                for t in existing_tasks
            }
            for task in draft.get("tasks") or []:
                if not isinstance(task, dict):
                    continue
                key = (_normalize_match_text(task.get("title")), str(task.get("planned_date") or ""))
                task["duplicate"] = key in existing_keys
                if task["duplicate"]:
                    duplicates.append(f"跳过重复任务：{task.get('title')}")
        else:
            draft["existing_goal_id"] = None
            for task in draft.get("tasks") or []:
                if isinstance(task, dict):
                    task["duplicate"] = False
    intent["draft"] = draft
    intent["duplicate_warnings"] = duplicates
    intent["requires_confirmation"] = intent.get("intent") in {"create_note", "create_goal_tasks", "add_daily_plan_items"}
    return intent

async def build_agent_write_draft(db: AsyncSession, user_id: int, message: str) -> dict[str, Any]:
    today = await user_today(db, user_id)
    heuristic = _heuristic_write_intent(message, today)
    if heuristic['intent'] != 'none' or write_request_kind(message) == 'none':
        return await _annotate_write_draft_duplicates(db, user_id, heuristic)
    detected = await _detect_agent_write_intent(db, user_id, message, today)
    return await _annotate_write_draft_duplicates(db, user_id, detected)

async def execute_agent_write_draft(db: AsyncSession, user_id: int, intent: str, draft: dict[str, Any]) -> dict[str, Any]:
    # These two new intents reuse existing creation services, including review
    # scheduling, owner checks and learning events. They are only called by a
    # user-confirmed endpoint, never by the model runtime.
    if intent == 'create_review_cards':
        from app.routers.anki import AnkiCardCreate, create_card
        from types import SimpleNamespace
        cards = []
        for raw in (draft.get('cards') or [])[:20]:
            body = AnkiCardCreate(
                front=str(raw.get('front', '')).strip(),
                back=str(raw.get('back', '')).strip(),
                tags=str(raw.get('tags') or ''), note='由用户确认的教练草案')
            cards.append(await create_card(
                body=body, idempotency_key=None, db=db,
                current_user=SimpleNamespace(id=user_id)))
        return {'status': 'created', 'intent': intent,
                'created': {'cards': [{'id': c['id'], 'front': c['front']} for c in cards]},
                'route': '/anki', 'message': f'已新增 {len(cards)} 张复习卡'}

    if intent == 'add_wrong_question':
        from app.routers.wrong_questions import WrongQuestionCreate, create_wrong_question
        from types import SimpleNamespace
        data = {k: draft.get(k) for k in ('content', 'chapter_id', 'answer',
                                          'explanation', 'knowledge_point')}
        response = await create_wrong_question(
            body=WrongQuestionCreate(**{k: v for k, v in data.items() if v is not None}),
            idempotency_key=None, db=db,
            current_user=SimpleNamespace(id=user_id))
        return {'status': 'created', 'intent': intent,
                'created': {'wrong_question': {'id': response['id']}},
                'route': '/wrong-questions', 'message': '已新增错题'}

    if intent == 'import_material':
        from app.services.coach_extended_tools import execute_import_material

        return await execute_import_material(db, user_id, draft)

    if intent == 'add_concept_links':
        from app.services.coach_extended_tools import execute_add_concept_links

        return await execute_add_concept_links(db, user_id, draft)

    if intent == 'complete_task':
        from app.services.coach_extended_tools import execute_complete_task

        return await execute_complete_task(db, user_id, draft)

    if intent == 'create_learning_roadmap':
        from app.services.coach_extended_tools import execute_create_learning_roadmap

        return await execute_create_learning_roadmap(db, user_id, draft)

    from app.services.coach_omniscient_tools import (
        OMNISCIENT_WRITE_DRAFT_INTENTS,
        execute_omniscient_write_draft,
    )
    if intent in OMNISCIENT_WRITE_DRAFT_INTENTS:
        return await execute_omniscient_write_draft(db, user_id, intent, draft)

    if intent == "create_note":
        await lock_user_mutation(db, user_id)
        duplicate_note_id = draft.get("duplicate_note_id")
        if duplicate_note_id:
            result = await db.execute(select(Note).where(Note.id == int(duplicate_note_id), Note.user_id == user_id))
            note = result.scalar_one_or_none()
            if note:
                return {"status": "skipped_duplicate", "intent": intent, "created": None, "route": "/notes", "message": f"已存在笔记：{note.title}"}
        title = _compact_text(draft.get('title') or '对话笔记', 120)
        content = str(draft.get('content') or '').strip()[:20000]
        # Recheck after locking: an earlier confirmation may have succeeded
        # even if its response never reached the legacy draft editor.
        if await db.scalar(select(Note.id).where(Note.user_id == user_id, Note.title == title,
                                                 Note.content == content).limit(1)):
            return {'status': 'skipped_duplicate', 'intent': intent, 'created': None,
                    'route': '/notes', 'message': f'已存在笔记：{title}'}
        tags = draft.get("tags") if isinstance(draft.get("tags"), list) else []
        note = Note(
            user_id=user_id,
            title=title,
            content=content,
            note_type=str(draft.get("note_type") or "general")[:20],
            tags=json.dumps([_compact_text(t, 20) for t in tags if _compact_text(t, 20)][:12], ensure_ascii=False),
        )
        db.add(note)
        await db.flush()
        if settings.KNOWLEDGE_V2_ENABLED:
            await register_note_source(db, user_id=int(user_id), note_id=int(note.id))
        await db.refresh(note)
        return {
            "status": "created",
            "intent": intent,
            "created": {"note": {"id": note.id, "title": note.title, "route": "/notes"}},
            "route": "/notes",
            "message": f"已创建笔记：{note.title}",
        }

    if intent == "add_daily_plan_items":
        # Confirmed coach plans create actual Tasks; Markdown is only a view.
        # This whole operation is in the caller's transaction so a failed
        # plan update cannot leave behind orphaned tasks.
        from app.services.plan_integrity_service import save_plan, render_plan
        from app.services.learning_event_service import record_learning_event
        from types import SimpleNamespace

        await lock_user_mutation(db, user_id)
        today = await user_today(db, user_id)
        locale = await user_locale(db, user_id)
        raw_items = (draft.get("items") if isinstance(draft.get("items"), list) else [])[:24]
        request_items = []
        for raw in raw_items:
            if not isinstance(raw, dict) or not isinstance(raw.get("title"), str):
                continue
            title = _compact_text(raw.get("title"), 120)
            # Markdown checklist markers have a defined meaning. The user's
            # draft title cannot supply an alternate forged task ID.
            title = re.sub(r"<!--.*?-->", "", title, flags=re.S).replace("\n", " ").strip()
            if not any(c.isalnum() for c in title):
                continue
            planned = _parse_agent_date(raw.get("planned_date") or draft.get("date"), today)
            task_type = str(raw.get("task_type") or "learn")
            if task_type not in {"learn", "review", "practice", "summarize"}:
                task_type = "learn"
            goal_id = raw.get("goal_id") or draft.get("goal_id")
            try:
                goal_id = int(goal_id) if goal_id is not None else None
            except (TypeError, ValueError) as exc:
                raise ValueError("目标 ID 无效") from exc
            request_items.append({
                "title": title,
                "description": _compact_text(raw.get("description") or "", 800),
                "task_type": task_type, "planned_date": planned,
                "goal_id": goal_id, "duplicate": bool(raw.get("duplicate")),
            })

        if not request_items:
            raise ValueError("计划草案没有有效的待办事项，请重新预览")
        days = {item["planned_date"] for item in request_items}
        existing_tasks = (await db.scalars(
            select(Task).join(Goal, Goal.id == Task.goal_id).where(
                Goal.user_id == user_id, Task.planned_date.in_(days)
            )
        )).all() if days else []
        seen = {
            (t.planned_date, _normalize_match_text(t.title))
            for t in existing_tasks
        }
        plan_rows = {}
        for day in sorted(days):
            row = await db.scalar(select(DailyPlan).where(
                DailyPlan.user_id == user_id, DailyPlan.date == day.isoformat()
            ))
            plan_rows[day] = row

        goals = (await db.scalars(select(Goal).where(
            Goal.user_id == user_id, Goal.status == "active"
        ).order_by(Goal.updated_at.desc(), Goal.id.desc()))).all()
        owned_goals = {int(g.id): g for g in goals}
        # Never implicitly attach daily-plan tasks to a material-bound goal:
        # deleting that unrelated material cascades to its material-bound goals.
        standalone_goals = [g for g in goals if g.material_id is None]
        chosen_goal = standalone_goals[0] if standalone_goals else None
        day_to_lines: dict[date, list[str]] = {}
        created_items: list[dict[str, Any]] = []
        skipped_items: list[dict[str, Any]] = []
        for item in request_items:
            key = (item["planned_date"], _normalize_match_text(item["title"]))
            if item["duplicate"] or key in seen:
                skipped_items.append({"title": item["title"], "reason": "duplicate"})
                continue
            if item["goal_id"] is not None:
                owner_goal = owned_goals.get(item["goal_id"])
                if owner_goal is None:
                    raise ValueError("目标不存在或不属于当前用户")
            else:
                owner_goal = chosen_goal
            if owner_goal is None:
                owner_goal = Goal(
                    user_id=user_id,
                    title="Daily plan" if locale == "en-US" else "日常安排",
                    description="Tasks confirmed from the daily Coach plan." if locale == "en-US"
                      else "教练确认后加入的日常任务。",
                    status="active",
                )
                db.add(owner_goal)
                await db.flush()
                chosen_goal = owner_goal
                owned_goals[int(owner_goal.id)] = owner_goal

            task = Task(
                goal_id=owner_goal.id, title=item["title"],
                description=item["description"],
                planned_date=item["planned_date"],
                task_type=item["task_type"], status="pending",
            )
            db.add(task)
            await db.flush()
            await db.refresh(task)
            seen.add(key)
            marker = f"<!-- task:{task.id}:v{task.sync_version} -->"
            safe_title = item["title"].replace("\r", " ").replace("\n", " ")
            checkline = f"- [ ] {safe_title} {marker}"
            day_to_lines.setdefault(item["planned_date"], []).append(checkline)
            created_items.append({
                "id": task.id, "title": task.title,
                "goal_id": owner_goal.id, "task_type": task.task_type,
                "planned_date": item["planned_date"].isoformat(), "line": checkline,
            })
            await record_learning_event(
                db, user_id, "task.created", source="agent_service",
                payload={"title": task.title, "planned_date": item["planned_date"].isoformat()},
                goal_id=int(task.goal_id), task_id=int(task.id),
                dedupe_key=f"task.created:{task.id}",
            )

        # Bring the plan documents up to date, without clobbering the user's
        # notes or checkmarks. Existing same-text checkboxes are linked instead
        # of copied, preserving the previous written text.
        updated_plans = []
        for day, new_lines in day_to_lines.items():
            row = plan_rows[day]
            content = await render_plan(db, row) if row else ""
            all_lines = content.splitlines()
            for fresh in new_lines:
                # A human-written checklist may already have the same label
                # but no linked Task; turn it into a marked task in place.
                marker_id = re.search(r"<!-- task:(\d+):v\d+ -->", fresh)
                task_title = next(
                    (it["title"] for it in created_items if str(it["id"]) == marker_id.group(1)), ""
                ) if marker_id else ""
                replaced = False
                for line_index, old in enumerate(all_lines):
                    if re.match(r"^\s*[-*]\s+\[[ xX]\]", old) and "<!-- task:" not in old:
                        text = re.sub(r"^\s*[-*]\s+\[[ xX]\]\s*", "", old)
                        if _normalize_match_text(text) == _normalize_match_text(task_title):
                            all_lines[line_index] = old.rstrip() + " " + "<!--" + fresh.split("<!--", 1)[1]
                            replaced = True
                            break
                if not replaced:
                    all_lines.append(fresh)
            content = "\n".join(all_lines).strip()
            if not content.startswith("#"):
                header = "Study plan" if locale == "en-US" else "学习计划"
                content = f"# {day.isoformat()} {header}\n" + content
            row = await save_plan(
                db, SimpleNamespace(id=user_id), day.isoformat(), content,
                row.version if row else 0,
            )
            updated_plans.append({"id": row.id, "date": day.isoformat(), "route": "/plans"})

        primary_date = str(draft.get("date") or (request_items[0]["planned_date"].isoformat()
                                              if request_items else today.isoformat()))[:10]
        first_plan = next((p for p in updated_plans if p["date"] == primary_date),
                          updated_plans[0] if updated_plans else
                          {"id": None, "date": primary_date, "route": "/plans"})
        return {
            "status": "created" if created_items else "skipped_duplicate",
            "intent": intent,
            "created": {"plan": first_plan, "plans": updated_plans,
                        "items": created_items, "skipped_items": skipped_items},
            "route": "/plans",
            "message": (
                f"Added {len(created_items)} tasks to the {primary_date} plan; "
                f"skipped {len(skipped_items)} duplicates."
                if locale == "en-US"
                else f"已加入 {len(created_items)} 条到 {primary_date} 计划，跳过 {len(skipped_items)} 条重复项。"
            ),
        }

    if intent != "create_goal_tasks":
        raise ValueError("不支持的 Agent 写入类型")

    goal_id = draft.get("existing_goal_id")
    goal: Goal | None = None
    if goal_id:
        result = await db.execute(select(Goal).where(Goal.id == int(goal_id), Goal.user_id == user_id, Goal.status == "active"))
        goal = result.scalar_one_or_none()
    if goal is None:
        goal = Goal(
            user_id=user_id,
            title=_compact_text(draft.get("goal_title") or "学习目标", 120),
            description=str(draft.get("goal_description") or "")[:1000],
            status="active",
        )
        db.add(goal)
        await db.flush()
        await db.refresh(goal)

    task_result = await db.execute(select(Task).where(Task.goal_id == goal.id))
    goal_tasks = list(task_result.scalars().all())
    existing_keys = {
        (_normalize_match_text(t.title), t.planned_date.isoformat() if t.planned_date else "")
        for t in goal_tasks
    }
    unfinished_titles = {
        _normalize_match_text(t.title)
        for t in goal_tasks
        if t.status in UNFINISHED_TASK_STATUSES
    }
    created_tasks: list[dict[str, Any]] = []
    skipped_tasks: list[dict[str, Any]] = []
    today = await user_today(db, user_id)
    for item in (draft.get("tasks") if isinstance(draft.get("tasks"), list) else [])[:30]:
        if not isinstance(item, dict):
            continue
        title = _compact_text(item.get("title"), 120)
        if not title:
            continue
        planned = _parse_agent_date(item.get("planned_date"), today)
        key = (_normalize_match_text(title), planned.isoformat())
        if key in existing_keys or _normalize_match_text(title) in unfinished_titles or bool(item.get("duplicate")):
            skipped_tasks.append({"title": title, "planned_date": planned.isoformat(), "reason": "duplicate"})
            continue
        task_type = str(item.get("task_type") or "learn")
        if task_type not in {"learn", "review", "practice", "summarize"}:
            task_type = "learn"
        task = Task(
            goal_id=goal.id,
            title=title,
            description=str(item.get("description") or "由对话 Agent 根据你的自然语言计划生成。")[:1000],
            task_type=task_type,
            planned_date=planned,
            status="pending",
        )
        db.add(task)
        await db.flush()
        await db.refresh(task)
        existing_keys.add(key)
        unfinished_titles.add(_normalize_match_text(title))
        created_tasks.append({
            "id": task.id,
            "title": task.title,
            "task_type": task.task_type,
            "planned_date": planned.isoformat(),
            "goal_id": goal.id,
        })

    return {
        "status": "created" if created_tasks else "skipped_duplicate",
        "intent": intent,
        "created": {
            "goal": {"id": goal.id, "title": goal.title, "route": "/goals"},
            "tasks": created_tasks,
            "skipped_tasks": skipped_tasks,
        },
        "route": "/goals",
        "message": f"已创建 {len(created_tasks)} 个任务，跳过 {len(skipped_tasks)} 个重复任务。",
    }
