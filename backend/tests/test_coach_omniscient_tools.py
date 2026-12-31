"""Tests for Coach omniscient read tools, governed write-draft tools, immutable fact redlines, and progressive disclosure."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.anki import AnkiCard
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.goal import Goal, Task
from app.models.learning_handoff import LearningHandoff
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.memory import MemoryCompactionProposal, UserMemory
from app.models.note import Note
from app.models.pomodoro import DailyStat, Pomodoro
from app.models.question import Question, QuizRecord, WrongQuestion
from app.models.user import User
from app.services import tool_registry
from app.services.chat_skill_registry import BUILTIN_CHAT_SKILLS
from app.services.coach_omniscient_tools import (
    ImmutableLearningFactError,
    OMNISCIENT_READ_TOOL_NAMES,
    OMNISCIENT_WRITE_DRAFT_INTENTS,
    execute_omniscient_read_tool,
    execute_omniscient_write_draft,
)
from app.utils.utc import utc_now_db


@pytest_asyncio.fixture
async def db_env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(User(id=1, username="alice", email="alice@example.com", hashed_password="x"))
        db.add(User(id=2, username="bob", email="bob@example.com", hashed_password="x"))
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


def test_progressive_disclosure_stays_under_cap_and_routes_chinese_prompts():
    all_enabled = {**tool_registry.COACH_READ_TOOLS, **tool_registry.COACH_DRAFT_TOOLS}
    # 1. Generic daily chat MUST NOT inflate initial tools beyond cap (10)
    generic = tool_registry.build_progressive_tool_surface(all_enabled, message="帮我讲一下什么是反向传播")
    assert len(generic.initial_tools) <= tool_registry.PROGRESSIVE_DISCLOSURE_MAX_INITIAL
    for lazy_tool in OMNISCIENT_READ_TOOL_NAMES | OMNISCIENT_WRITE_DRAFT_INTENTS:
        assert lazy_tool not in generic.initial_tools
        assert lazy_tool in generic.deferred_tools

    # 2. Natural Chinese prompts surface the exact needed tools on first turn
    cases = [
        ("inspect_memory_system", "帮我体检一下我的长期记忆，看看有哪些重复或冲突"),
        ("manage_memories", "帮我整理和清理长期记忆库"),
        ("inspect_learner_dna", "帮我分析一下我的学习 DNA 画像"),
        ("update_learner_dna", "帮我修改学习 DNA 里的思维方式"),
        ("inspect_study_records", "帮我分析最近两周的番茄钟记录和测验历史规律"),
        ("browse_workspace_catalog", "看看我资料库目录里一共有哪些书和笔记"),
        ("organize_materials", "帮我整理一下这些资料的文件夹归类"),
        ("read_note", "帮我打开读一下那篇笔记全文"),
        ("update_note", "帮我修改润色一下我的笔记"),
        ("browse_review_cards", "查一下我的易忘卡和顽固卡列表"),
        ("update_review_card", "帮我改一下这张闪卡的正反面内容"),
        ("update_wrong_question", "帮我补充这道错题的错因复盘"),
        ("update_task", "帮我调整一下今天这个任务的截止日期和优先级"),
    ]
    for expected, prompt in cases:
        surface = tool_registry.build_progressive_tool_surface(all_enabled, message=prompt)
        assert len(surface.initial_tools) <= tool_registry.PROGRESSIVE_DISCLOSURE_MAX_INITIAL
        assert expected in surface.initial_tools, f"{expected} missing for {prompt!r}: {list(surface.initial_tools)}"

    # 3. self_audit skill registered for lazy load_skill
    assert "self_audit" in tool_registry.LOADABLE_SKILL_SUMMARIES
    assert "self_audit" in BUILTIN_CHAT_SKILLS

    # 4. Immutable learning facts have ZERO write tools in the entire registry
    all_tool_names = set(all_enabled.keys())
    forbidden_write_tools = {
        "update_pomodoro", "edit_pomodoro", "delete_pomodoro",
        "update_quiz_record", "edit_quiz_score", "update_daily_stat",
        "edit_fsrs_schedule", "modify_review_history",
    }
    assert not (all_tool_names & forbidden_write_tools)


@pytest.mark.asyncio
async def test_omniscient_read_tools_return_full_owner_scoped_audit(db_env):
    now = utc_now_db()
    async with db_env() as db:
        goal1 = Goal(user_id=1, title="操作系统核心")
        db.add(goal1)
        await db.flush()
        # Owner 1 & Owner 2 data for isolation
        db.add_all([
            UserMemory(
                user_id=1, memory_key="pref_example", memory_value="喜欢先看直觉类比再推公式",
                category="preference", confidence=0.9, status="active", review_status="confirmed",
                confirmed_by="auto", is_locked=1, last_seen_at=now,
            ),
            UserMemory(
                user_id=1, memory_key="tentative_night", memory_value="似乎偏好晚上复盘",
                category="habit", confidence=0.6, status="tentative", review_status="tentative",
                expires_at=now + timedelta(days=10), last_seen_at=now,
            ),
            UserMemory(
                user_id=2, memory_key="bob_secret", memory_value="Bob 的秘密记忆",
                category="general", confidence=0.9, status="active", review_status="confirmed",
                last_seen_at=now,
            ),
            Pomodoro(
                user_id=1, task_name="操作系统第 3 章", planned_duration=40, duration=40,
                actual_duration=40, completed=True, started_at=now - timedelta(hours=3),
                ended_at=now - timedelta(hours=2, minutes=20),
            ),
            Pomodoro(
                user_id=1, task_name="高数习题", planned_duration=45, duration=45,
                actual_duration=20, completed=False, stop_reason="interrupted",
                started_at=now - timedelta(hours=1), ended_at=now - timedelta(minutes=40),
            ),
            DailyStat(
                user_id=1, date=date.today(), study_time=40, pomodoro_count=1,
                questions_attempted=4, questions_correct=3,
            ),
            LearningHandoff(
                goal_id=goal1.id, study_date=date.today(), version=1,
                content="完成了内存分页核心概念梳理；下一步做两道变式题",
            ),
            Material(
                user_id=1, title="深度学习 / 第01章-反向传播.md", content="反向传播正文",
                file_type="md", content_status="ready", folder_source="manual",
            ),
            Note(
                user_id=1, title="反向传播笔记", content="链式求导的核心在于复用中间梯度。" * 5,
                tags=json.dumps(["DL", "梯度"], ensure_ascii=False),
            ),
            Note(
                user_id=2, title="Bob 私人笔记", content="不能泄露给 Alice",
            ),
            AnkiCard(
                user_id=1, front="什么是梯度消失？", back="深层反向传播连乘小于1的导数导致梯度趋近于0",
                category="深度学习", ease_factor=140, interval_days=1, repetitions=1,
                last_quality=1, difficulty=9.2, fsrs_state=3,
            ),
        ])
        await db.flush()
        mat = await db.scalar(select(Material).where(Material.user_id == 1))
        db.add(MaterialDistillation(
            user_id=1, material_id=mat.id, scope="chapter", scope_key=f"mat:{mat.id}",
            source_hash="hash_bp_1", status="auto_verified",
            summary_index="反向传播核心摘要", payload_json="{}",
        ))
        await db.commit()

    async with db_env() as db:
        mem_audit = await execute_omniscient_read_tool(db, 1, "inspect_memory_system", {})
        assert mem_audit["summary"]["active_confirmed_count"] >= 1
        assert mem_audit["summary"]["tentative_count"] == 1
        assert "Bob 的秘密记忆" not in json.dumps(mem_audit, ensure_ascii=False)

        dna_audit = await execute_omniscient_read_tool(db, 1, "inspect_learner_dna", {})
        assert dna_audit["has_dna"] is False
        assert "eligibility" in dna_audit

        records = await execute_omniscient_read_tool(db, 1, "inspect_study_records", {"days": 14})
        assert records["read_only_fact"] is True
        assert records["pomodoros"]["summary"]["completed_count"] == 1
        assert records["pomodoros"]["summary"]["interrupted_count"] == 1
        assert records["pomodoros"]["summary"]["total_focus_minutes"] == 60.0
        assert len(records["handoffs"]) == 1

        catalog = await execute_omniscient_read_tool(db, 1, "browse_workspace_catalog", {})
        assert catalog["materials_summary"]["total_matched"] == 1
        assert catalog["notes_summary"]["total_matched"] == 1
        assert "Bob 私人笔记" not in json.dumps(catalog, ensure_ascii=False)

        note_res = await execute_omniscient_read_tool(db, 1, "read_note", {"title_query": "反向传播"})
        assert "链式求导" in note_res["content"]

        cards = await execute_omniscient_read_tool(db, 1, "browse_review_cards", {"only_leeches": True})
        assert cards["read_only_fact_schedule"] is True
        assert cards["leech_count"] == 1
        assert cards["items"][0]["front"] == "什么是梯度消失？"


@pytest.mark.asyncio
async def test_governed_write_drafts_execute_safely_and_enforce_immutable_redlines(db_env):
    now = utc_now_db()
    async with db_env() as db:
        m_active = UserMemory(
            user_id=1, memory_key="study_style", memory_value="旧习惯", category="style",
            confidence=0.8, status="active", review_status="confirmed", confirmed_by="auto",
            is_locked=0, last_seen_at=now,
        )
        m_staged = UserMemory(
            user_id=1, memory_key="study_style", memory_value="新习惯：先画图再读细节", category="style",
            confidence=0.8, status="staged", review_status="staged", is_locked=0, last_seen_at=now,
        )
        note = Note(user_id=1, title="草稿笔记", content="第一段", tags="[]")
        mat = Material(user_id=1, title="散乱文件.md", content="正文不可丢失", file_type="md")
        card = AnkiCard(
            user_id=1, front="旧正面", back="旧背面", category="默认",
            ease_factor=230, interval_days=7, repetitions=4, last_quality=4,
            stability=6.5, difficulty=5.4, fsrs_state=2,
            due_at=now + timedelta(days=7),
        )
        goal = Goal(user_id=1, title="AI 系统学习")
        db.add_all([m_active, m_staged, note, mat, card, goal])
        await db.flush()
        chap = Chapter(material_id=mat.id, title="第1章", order_index=1)
        db.add(chap)
        await db.flush()
        q = Question(user_id=1, chapter_id=chap.id, content="1+1=?", answer="2", explanation="基础加法")
        db.add(q)
        await db.flush()
        wq = WrongQuestion(user_id=1, question_id=q.id, error_type="careless", wrong_count=3)
        t_open = Task(goal_id=goal.id, title="未完成任务", status="pending", estimated_minutes=25)
        t_done = Task(
            goal_id=goal.id, title="已完成任务", status="completed",
            completed_at=now - timedelta(hours=2), estimated_minutes=40,
        )
        db.add_all([wq, t_open, t_done])
        await db.commit()
        ids = {
            "m_active": m_active.id, "m_staged": m_staged.id, "note": note.id,
            "mat": mat.id, "card": card.id, "wq": wq.id,
            "t_open": t_open.id, "t_done": t_done.id,
            "card_due_at": card.due_at,
        }

    async with db_env() as db:
        # 1. manage_memories: lock + resolve_conflict
        res_mem = await execute_omniscient_write_draft(db, 1, "manage_memories", {
            "summary": "化解学习习惯冲突",
            "operations": [
                {"op": "resolve_conflict", "memory_id": ids["m_staged"], "reason": "用户确认新习惯"},
            ],
        })
        assert res_mem["applied_count"] == 1

        # 2. update_learner_dna: patch
        res_dna = await execute_omniscient_write_draft(db, 1, "update_learner_dna", {
            "mode": "patch",
            "reason": "补充结构化表达偏好",
            "patch": {"identity_summary": "偏爱先建全貌再逐层推导的工程型学习者"},
        })
        assert res_dna["version"] >= 1
        assert res_dna["route"] == "/dna"

        # 3. update_note: append
        res_note = await execute_omniscient_write_draft(db, 1, "update_note", {
            "note_id": ids["note"], "content": "补充第二段", "mode": "append", "tags": ["复盘"],
        })
        assert res_note["id"] == ids["note"]
        updated_note = await db.get(Note, ids["note"])
        assert "第一段" in updated_note.content and "补充第二段" in updated_note.content

        # 4. organize_materials
        res_mat = await execute_omniscient_write_draft(db, 1, "organize_materials", {
            "moves": [{"material_id": ids["mat"], "target_folder": "深度学习/基础", "new_name": "01-核心概念.md"}],
        })
        assert res_mat["moved_count"] == 1
        updated_mat = await db.get(Material, ids["mat"])
        assert updated_mat.title == "深度学习 / 基础 / 01-核心概念.md"
        assert updated_mat.content == "正文不可丢失"

        # 5. update_review_card: MUST NOT touch FSRS scheduling fields
        res_card = await execute_omniscient_write_draft(db, 1, "update_review_card", {
            "card_id": ids["card"], "front": "新正面", "back": "新背面", "deck": "核心牌组",
        })
        assert res_card["id"] == ids["card"]
        updated_card = await db.get(AnkiCard, ids["card"])
        assert updated_card.front == "新正面"
        assert updated_card.ease_factor == 230
        assert updated_card.interval_days == 7
        assert updated_card.repetitions == 4
        assert updated_card.last_quality == 4
        assert updated_card.stability == 6.5
        assert updated_card.due_at == ids["card_due_at"]

        # 6. update_wrong_question: MUST NOT touch wrong_count
        res_wq = await execute_omniscient_write_draft(db, 1, "update_wrong_question", {
            "wrong_question_id": ids["wq"], "analysis": "审题遗漏边界", "notes": "下次先画数轴",
            "tags": ["边界"], "mastery_status": "reviewing",
        })
        assert res_wq["id"] == ids["wq"]
        updated_wq = await db.get(WrongQuestion, ids["wq"])
        assert updated_wq.wrong_count == 3
        assert updated_wq.mastery_status == "reviewing"

        # 7. update_task: succeeds on pending task, REFUSES completed task!
        res_task = await execute_omniscient_write_draft(db, 1, "update_task", {
            "task_id": ids["t_open"], "title": "调整后的任务", "priority": "high",
            "estimated_minutes": 35, "due_date": "2026-12-30",
        })
        assert res_task["title"] == "调整后的任务"

        with pytest.raises(ImmutableLearningFactError):
            await execute_omniscient_write_draft(db, 1, "update_task", {
                "task_id": ids["t_done"], "title": "试图篡改已完成任务",
            })
        await db.commit()
