"""Regression tests for the full-codebase audit of brittle regex gates & rigid tool hard caps."""
from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.chat import ChatConversation, ChatMessage
from app.models.goal import Goal, Task
from app.models.memory import UserMemory
from app.models.note import Note
from app.models.user import User
from app.routers.chat import _infer_turn_teaching_move, _lesson_turn_policy
from app.services.agent_service import (
    execute_agent_write_draft,
    has_explicit_write_veto,
    may_propose_write,
)
from app.services.coach_remember import remember_direct_statement
from app.services.conversation_digest_service import (
    _NO_MEMORY,
    _sensitive,
    is_sensitive_memory_text,
)
from app.services.explanation_scope import (
    requests_visual,
    suppresses_visual,
    visual_worth_considering,
)
from app.services.learning_intent import parse_turn_constraints
from app.services.memory_compaction_service import _sensitive_text
from app.services.prompt_assembler import RESTRICTED_TOOL_MOVES
from app.services.teaching_demo import _DECLINED_SUBJECT, _SKIP, candidate
from app.services.tool_registry import (
    COACH_DRAFT_TOOLS,
    COACH_READ_TOOLS,
    CreateGoalTasksArguments,
    CreateNoteArguments,
    CreateReviewCardsArguments,
    DailyPlanItemsArguments,
    DraftTask,
    MaterialReadArguments,
    MemorySearchArguments,
    PlanOptionArgs,
    ProposeStudyPlanArguments,
    RememberArguments,
    UpdateGoalArguments,
    UpdateTaskArguments,
)


@pytest.mark.parametrize(
    "value,key",
    [
        ("1月6日考政治，目标及格", "politics_final_exam_date"),
        ("考研政治刷肖秀荣1000题", "study_plan"),
        ("思政期末重点复习", "exam_focus"),
        ("政治学原理和政治经济学对比", "course_topic"),
        ("political science exam next Tuesday", "exam_schedule"),
        ("密码学复习对称密码和公钥密码", "crypto_review"),
        ("学习OAuth2身份认证与身份验证流程", "auth_topic"),
        ("TLS密钥交换和会话密钥原理", "network_security"),
        ("password hashing with bcrypt", "security_note"),
        ("财务会计与财务报表分析", "accounting_plan"),
        ("宏观经济学国民收入核算与边际收入", "econ_topic"),
        ("1月1日回家陪家人休息", "holiday_schedule"),
        ("物理家庭电路复习与家庭作业", "physics_review"),
        ("心理健康课选修论文准备", "elective_course"),
        ("HTTP服务健康检查接口设计", "backend_topic"),
    ],
)
def test_academic_and_schedule_memories_not_falsely_marked_sensitive(value: str, key: str):
    assert is_sensitive_memory_text(value, key) is False
    assert _sensitive(value, key) is False
    assert _sensitive_text(value, key) is False


@pytest.mark.parametrize(
    "value,key",
    [
        ("最近焦虑", "mood_note"),
        ("我有时候焦虑", "mental_health"),
        ("我抑郁了", "health"),
        ("有高血压病史和慢性疾病", "medical_note"),
        ("我的银行卡号是6222021234567890", "card"),
        ("身份证号110101199901011234", "id"),
        ("登录密码是123456", "account"),
        ("api_key=sk-test1234567890", "config"),
        ("我的月薪工资2万，家庭收入一般", "fin"),
        ("我的政治立场偏向保守", "opinion"),
        ("家庭矛盾和父母离异让我压力很大", "family_note"),
    ],
)
def test_genuine_sensitive_memories_remain_protected(value: str, key: str):
    assert is_sensitive_memory_text(value, key) is True
    assert _sensitive(value, key) is True
    assert _sensitive_text(value, key) is True


def test_no_memory_regex_does_not_misfire_on_compound_bie_words():
    for positive_msg in (
        "帮我特别记住1月6日考政治",
        "把这两条分别记住",
        "请分别记录一下这些考点",
        "特别记下这个推导条件",
    ):
        assert _NO_MEMORY.search(positive_msg) is None
    for veto_msg in ("别记住这个", "请别记录", "不要保存这条", "don't remember this"):
        assert _NO_MEMORY.search(veto_msg) is not None


@pytest.mark.asyncio
async def test_explicit_remember_saves_politics_and_crypto_directly_while_staging_true_sensitive(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'mem.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as db:
        user = User(username="u1", email="u1@example.com", hashed_password="h", is_active=True)
        db.add(user)
        await db.flush()
        conv = ChatConversation(user_id=user.id, title="期末复习")
        db.add(conv)
        await db.flush()
        db.add_all(
            [
                ChatMessage(
                    conversation_id=conv.id,
                    role="user",
                    turn_id="t1",
                    content="请特别记住：1月6日考政治目标及格，元旦回家陪家人休息，还要复习密码学对称密码和身份认证。",
                ),
                ChatMessage(conversation_id=conv.id, role="assistant", turn_id="t1", content="好的"),
                ChatMessage(
                    conversation_id=conv.id,
                    role="user",
                    turn_id="t2",
                    content="记住我登录密码是123456",
                ),
                ChatMessage(conversation_id=conv.id, role="assistant", turn_id="t2", content="收到"),
            ]
        )
        await db.commit()
        uid, cid = int(user.id), int(conv.id)

    res_pol = await remember_direct_statement(
        uid,
        cid,
        "t1",
        {"key": "politics_exam_date", "value": "1月6日考政治，目标及格", "category": "goal", "user_explicitly_requested": True},
        sessionmaker=factory,
    )
    assert res_pol["status"] == "auto_remembered"
    assert res_pol["review_status"] == "confirmed"

    res_crypto = await remember_direct_statement(
        uid,
        cid,
        "t1",
        {"key": "crypto_focus", "value": "复习密码学对称密码和身份认证", "category": "goal", "user_explicitly_requested": True},
        sessionmaker=factory,
    )
    assert res_crypto["status"] == "auto_remembered"
    assert res_crypto["review_status"] == "confirmed"

    res_secret = await remember_direct_statement(
        uid,
        cid,
        "t2",
        {"key": "login_secret", "value": "登录密码是123456", "category": "preference", "user_explicitly_requested": True},
        sessionmaker=factory,
    )
    assert res_secret["review_status"] == "staged"

    await engine.dispose()


def test_visual_and_demo_regexes_fix_inverted_zhiyong_and_compound_bie():
    for text in (
        "只用图解讲一下梯度下降",
        "只用动画演示一下导数切线",
        "分别画一下这两条曲线",
        "特别想看动画演示",
    ):
        assert suppresses_visual(text) is False, text
        turn = parse_turn_constraints(text)
        assert requests_visual(turn) is True, text
        assert visual_worth_considering(turn) is True, text

    for text in (
        "怎么识别图中的临界点",
        "区别图表和表格的适用场景",
    ):
        assert suppresses_visual(text) is False, text
    assert visual_worth_considering(parse_turn_constraints("为什么怎么识别图中的临界点")) is True

    for text in ("不要画图，只用文字解释", "先别配图", "请用纯文字说明", "text only please"):
        assert suppresses_visual(text) is True, text

    for text in ("分别演示一下导数切线", "区别图示立方体截面", "识别图形立方体截面"):
        assert _SKIP.search(text) is None, text
    assert _DECLINED_SUBJECT.search("分别画一下") is None
    move = {"teaching_move": "worked_example", "review_reserved": False, "self_directed": False, "hint_only": False}
    assert candidate("分别用动画演示一下立方体截面和导数切线", move, "2") == "choose"
    assert candidate("不要动画，只讲文字", move, "2") is None


def test_learning_intent_compound_bie_does_not_trigger_no_quiz_or_hint_only():
    for text in (
        "怎么识别问题中的隐含条件",
        "如何区别考题和例题",
        "特别问一下这步为什么成立",
        "分别给出解法步骤",
        "如何区别结论和前提",
        "别人给的答案对不对",
    ):
        turn = parse_turn_constraints(text)
        assert turn.no_quiz is False, text
        assert turn.hint_only is False, text

    assert parse_turn_constraints("先别考我，直接讲讲概念").no_quiz is True
    assert parse_turn_constraints("别给答案，只给提示").hint_only is True


def test_chat_lesson_policy_does_not_restrict_explicit_action_turns():
    for msg in (
        "直接帮我记住1月8日考高数",
        "直接帮我把今天的高数复习计划写进日程",
        "先不学新内容了，帮我把刚才讲的整理成笔记",
        "直接告诉我答案并保存到笔记",
    ):
        inferred = _infer_turn_teaching_move(msg, None)
        assert inferred["teaching_move"] not in RESTRICTED_TOOL_MOVES, (msg, inferred)
        policy = _lesson_turn_policy(msg, None)
        assert policy["teaching_move"] not in RESTRICTED_TOOL_MOVES, (msg, policy)

    pure_direct = _lesson_turn_policy("直接告诉我本章里最小的质数是什么，不要追问。", None)
    assert pure_direct["teaching_move"] == "answer_directly"


def test_tool_arguments_lossless_wire_coercion_preserves_strict_safety():
    # String ints and whole floats coerce cleanly
    m = MaterialReadArguments.model_validate({"material_id": "47", "chapter_id": 12.0, "offset": "0", "length": "500"})
    assert (m.material_id, m.chapter_id, m.offset, m.length) == (47, 12, 0, 500)

    # list[int] coerces elements
    ms = MemorySearchArguments.model_validate({"query": "高数", "limit": "5", "material_ids": ["1", 2.0, 3]})
    assert ms.limit == 5 and ms.material_ids == [1, 2, 3]

    # bool strings coerce cleanly
    r = RememberArguments.model_validate(
        {"key": "exam_date", "value": "1月8日考高数", "user_explicitly_requested": "true"}
    )
    assert r.user_explicitly_requested is True
    r2 = RememberArguments.model_validate(
        {"key": "exam_date", "value": "1月8日考高数", "user_explicitly_requested": "FALSE"}
    )
    assert r2.user_explicitly_requested is False

    # Security & strict invariants remain enforced
    with pytest.raises(ValidationError):
        MaterialReadArguments.model_validate({"material_id": True})
    with pytest.raises(ValidationError):
        MaterialReadArguments.model_validate({"material_id": 1.5})
    with pytest.raises(ValidationError):
        MaterialReadArguments.model_validate({"material_id": "abc"})
    with pytest.raises(ValidationError):
        RememberArguments.model_validate({"key": "k", "value": "v", "user_explicitly_requested": 1})
    with pytest.raises(ValidationError):
        MaterialReadArguments.model_validate({"material_id": 1, "user_id": 999})


def test_date_enum_and_raised_cap_ergonomics_in_tool_schemas():
    # ISO date normalization across non-padded, slash, and datetime formats
    t1 = DraftTask.model_validate({"title": "刷题", "task_type": "Exercise", "planned_date": "2026-1-6"})
    assert t1.task_type == "practice" and t1.planned_date == "2026-01-06"

    t2 = DraftTask.model_validate({"title": "总结", "task_type": "SUMMARY", "planned_date": "2026/12/30"})
    assert t2.task_type == "summarize" and t2.planned_date == "2026-12-30"

    dp = DailyPlanItemsArguments.model_validate(
        {
            "date": "2026-12-30T21:40:00Z",
            "items": [{"title": f"任务{i}", "task_type": "study"} for i in range(1, 21)],
        }
    )
    assert dp.date == "2026-12-30" and len(dp.items) == 20 and dp.items[0].task_type == "learn"

    ut = UpdateTaskArguments.model_validate({"task_id": "8", "due_date": "2027-1-5"})
    assert ut.task_id == 8 and ut.due_date == "2027-01-05"

    ug = UpdateGoalArguments.model_validate({"goal_id": "3", "deadline": "2027/1/8 09:00"})
    assert ug.goal_id == 3 and ug.deadline == "2027-01-08"

    with pytest.raises(ValidationError):
        DailyPlanItemsArguments.model_validate({"date": "2026-02-30T21:40:00Z", "items": [{"title": "x"}]})

    # PlanOptionArgs long label/summary, uppercase key, default recommended_key
    prop = ProposeStudyPlanArguments.model_validate(
        {
            "goal_title": "高数上期末冲刺",
            "options": [
                {
                    "key": "A",
                    "label": "方案A：以题带点·真题驱动型（元旦轻度保底冲刺）",
                    "summary": "先做5套复习题再攻5套作业题。" * 15,
                    "tasks": [{"title": "复习题1", "planned_date": "2026-12-31"}],
                }
            ],
        }
    )
    assert prop.options[0].key == "a"
    assert prop.options[0].kind == "custom_tasks"
    assert prop.recommended_key == "a"
    assert len(prop.options[0].label) > 20
    assert len(prop.options[0].summary) > 200

    # Raised caps: 25 goal tasks, 18 review cards, 15000-char note + 10 tags
    gt = CreateGoalTasksArguments.model_validate(
        {"goal_title": "高数10套题", "tasks": [{"title": f"微任务{i}"} for i in range(1, 26)]}
    )
    assert len(gt.tasks) == 25

    rc = CreateReviewCardsArguments.model_validate(
        {"cards": [{"front": f"Q{i}", "back": f"A{i}"} for i in range(1, 19)]}
    )
    assert len(rc.cards) == 18

    note = CreateNoteArguments.model_validate(
        {"title": "期末总复习汇总", "content": "公式总结\n" * 2500, "tags": [f"t{i}" for i in range(10)]}
    )
    assert len(note.content) > 8000 and len(note.tags) == 10


def test_agent_service_write_veto_anchored_bie():
    assert has_explicit_write_veto("分别记录这两条待办") is False
    assert has_explicit_write_veto("特别保存成笔记") is False
    assert has_explicit_write_veto("把这三项分别写入日程") is False
    assert may_propose_write("把这三项分别写入日程", "add_daily_plan_items") is True
    assert has_explicit_write_veto("别保存成笔记") is True
    assert has_explicit_write_veto("别写入日程") is True


@pytest.mark.asyncio
async def test_execute_agent_write_draft_preserves_raised_caps(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'exec.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as db:
        user = User(username="u2", email="u2@example.com", hashed_password="h", is_active=True)
        db.add(user)
        await db.commit()
        uid = int(user.id)

        long_content = "核心推导步骤。\n" * 1600  # > 12000 chars
        note_res = await execute_agent_write_draft(
            db,
            uid,
            "create_note",
            {"title": "长复习笔记", "content": long_content, "tags": [f"标签{i}" for i in range(10)]},
        )
        assert note_res["status"] == "created"
        saved_note = await db.get(Note, note_res["created"]["note"]["id"])
        assert saved_note is not None and len(saved_note.content) == len(long_content.strip())

        tasks_res = await execute_agent_write_draft(
            db,
            uid,
            "create_goal_tasks",
            {
                "goal_title": "高数上十套题计划",
                "tasks": [{"title": f"微任务{i}", "planned_date": date.today().isoformat()} for i in range(1, 21)],
            },
        )
        assert tasks_res["status"] == "created"
        assert len(tasks_res["created"]["tasks"]) == 20

    await engine.dispose()


@pytest.mark.asyncio
async def test_batch_update_task_reschedules_across_days_and_syncs_daily_plans(tmp_path):
    """Splitting a 10-task day plan across 3 days via ONE batch update_task draft."""
    from unittest.mock import AsyncMock, patch
    from app.models.daily_plan import DailyPlan
    from app.services.coach_drafts import create_action_draft, decide_action_draft
    from app.services.coach_omniscient_tools import ImmutableLearningFactError
    from app.services.coach_tools import execute_coach_read_tool
    from app.services.tool_registry import build_progressive_tool_surface, coach_tool_schema

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'resched.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    # 1. Progressive disclosure surfaces update_task on natural multi-day re-plan phrasing
    surface = build_progressive_tool_surface(
        {**COACH_READ_TOOLS, **COACH_DRAFT_TOOLS},
        message="算了，我想改一下，就分三天学完第三章的知识点吧，你帮我安排一下每日的学习计划",
    )
    assert "update_task" in surface.initial_tools
    assert "get_today_tasks" in surface.initial_tools

    # 2. Inline tool schemas have zero $defs/$ref across all 4 protocols
    for proto in ("chat_completions", "responses", "messages", "gemini_generate_content"):
        raw = str(coach_tool_schema(COACH_DRAFT_TOOLS["update_task"], proto))
        assert "$defs" not in raw and "$ref" not in raw

    async with factory() as db:
        user = User(username="u3", email="u3@example.com", hashed_password="h", is_active=True)
        db.add(user)
        await db.flush()
        conv = ChatConversation(user_id=user.id, title="第3章计划")
        db.add(conv)
        await db.flush()
        db.add_all(
            [
                ChatMessage(conversation_id=conv.id, role="user", turn_id="t1", content="分三天学完第3章"),
                ChatMessage(conversation_id=conv.id, role="assistant", turn_id="t1", content="好"),
            ]
        )
        # Seed 10 tasks on 2026-12-31 via add_daily_plan_items
        with patch("app.services.agent_write_flow.user_today", new_callable=AsyncMock, return_value=date(2026, 12, 31)):
            created = await execute_agent_write_draft(
                db,
                int(user.id),
                "add_daily_plan_items",
                {
                    "date": "2026-12-31",
                    "items": [
                        {"title": f"第3章清单{i}", "task_type": "learn", "planned_date": "2026-12-31"}
                        for i in range(1, 11)
                    ],
                },
            )
        await db.commit()
        uid, cid = int(user.id), int(conv.id)
        created_ids = [item["id"] for item in created["created"]["items"]]
        assert len(created_ids) == 10

    # 3. get_today_tasks respects user_today and returns all 10 tasks (not truncated to 5/10 or UTC date)
    with patch("app.services.coach_tools.user_today", new_callable=AsyncMock, return_value=date(2026, 12, 31)), \
            patch("app.database.async_session_maker", factory):
        today_res = await execute_coach_read_tool(uid, "get_today_tasks", {})
        assert today_res["date"] == "2026-12-31"
        assert len(today_res["items"]) == 10
        goals_res = await execute_coach_read_tool(uid, "get_goals_and_plans", {})
        assert goals_res["today"] == "2026-12-31"
        assert len(goals_res["tasks"]) == 10

    # 4. Stage ONE batch update_task draft moving items 5-7 -> 2027-01-01 and 8-10 -> 2027-01-02
    draft = await create_action_draft(
        uid,
        cid,
        "t1",
        "tc-batch-resched",
        "update_task",
        {
            "tasks": [
                {"task_id": created_ids[4], "planned_date": "2027-1-1"},
                {"task_id": created_ids[5], "planned_date": "2027-01-01"},
                {"task_id": created_ids[6], "planned_date": "2027-01-01"},
                {"task_id": created_ids[7], "planned_date": "2027-01-02"},
                {"task_id": created_ids[8], "planned_date": "2027-01-02"},
                {"task_id": created_ids[9], "planned_date": "2027-01-02"},
            ],
            "reason": "将第3章清单拆分为三天推进",
        },
        sessionmaker=factory,
    )
    assert draft["status"] == "pending"
    assert len(draft["payload"]["tasks"]) == 6
    # Server enriched preview metadata automatically
    assert draft["payload"]["tasks"][0]["current_title"] == "第3章清单5"
    assert draft["payload"]["tasks"][0]["from_date"] == "2026-12-31"
    assert draft["payload"]["tasks"][0]["planned_date"] == "2027-01-01"

    # 5. User confirms once -> Tasks AND DailyPlan docs for Dec 31 / Jan 1 / Jan 2 all sync!
    async with factory() as db:
        confirmed = await decide_action_draft(db, uid, draft["id"], "confirm")
        assert confirmed["status"] == "confirmed"
        assert confirmed["result"]["updated_count"] == 6
        assert confirmed["result"]["route"] == "/plans"

        tasks = (await db.scalars(select(Task).where(Task.id.in_(created_ids)).order_by(Task.id))).all()
        by_day = {}
        for t in tasks:
            by_day.setdefault(t.planned_date.isoformat(), []).append(t.title)
        assert len(by_day["2026-12-31"]) == 4
        assert len(by_day["2027-01-01"]) == 3
        assert len(by_day["2027-01-02"]) == 3

        p_dec31 = await db.scalar(select(DailyPlan).where(DailyPlan.user_id == uid, DailyPlan.date == "2026-12-31"))
        p_jan01 = await db.scalar(select(DailyPlan).where(DailyPlan.user_id == uid, DailyPlan.date == "2027-01-01"))
        p_jan02 = await db.scalar(select(DailyPlan).where(DailyPlan.user_id == uid, DailyPlan.date == "2027-01-02"))
        assert p_dec31 is not None and "第3章清单4" in p_dec31.content and "第3章清单5" not in p_dec31.content
        assert p_jan01 is not None and "第3章清单5" in p_jan01.content and "第3章清单7" in p_jan01.content
        assert p_jan02 is not None and "第3章清单8" in p_jan02.content and "第3章清单10" in p_jan02.content

        # 6. Completed task inside batch is atomically rejected without mutating other tasks
        done_task = await db.get(Task, created_ids[0])
        done_task.status = "completed"
        await db.commit()

        from app.services.coach_omniscient_tools import execute_update_task
        with pytest.raises(ImmutableLearningFactError):
            await execute_update_task(
                db,
                uid,
                {
                    "tasks": [
                        {"task_id": created_ids[1], "planned_date": "2027-01-03"},
                        {"task_id": created_ids[0], "planned_date": "2027-01-03"},
                    ]
                },
            )
        await db.rollback()
        still_t2 = await db.get(Task, created_ids[1])
        assert still_t2.planned_date == date(2026, 12, 31)

    await engine.dispose()


@pytest.mark.asyncio
async def test_daily_plan_items_do_not_attach_to_material_bound_goal_and_survive_material_delete(tmp_path):
    """Regression: add_daily_plan_items must not silently attach to a newer
    material-bound goal, and deleting a material must preserve every Goal and
    Task (only unlinking material_id / chapter_id) so update_task works cleanly.
    """
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    from fastapi import HTTPException
    from sqlalchemy import event, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.database import Base, _configure_sqlite_connection
    from app.models.daily_plan import DailyPlan
    from app.models.goal import Goal, Task
    from app.models.material import Chapter, Material
    from app.models.user import User
    from app.services.agent_service import execute_agent_write_draft
    from app.services.coach_omniscient_tools import execute_update_task
    from app.services.material_service import MaterialService

    db_path = tmp_path / "daily_material_delete.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as db:
        user = User(username="u_matdel", email="u_matdel@example.com", hashed_password="x", locale="zh-CN")
        db.add(user)
        await db.flush()
        uid = int(user.id)

        standalone_goal = Goal(user_id=uid, title="完成深入理解Agent全书", status="active")
        mat = Material(user_id=uid, title="临时导入资料.pdf", file_type="pdf", content="temp")
        db.add_all([standalone_goal, mat])
        await db.flush()

        # Newer material-bound goal (higher id & newer updated_at)
        mat_goal = Goal(user_id=uid, material_id=mat.id, title="学习《临时导入资料》", status="active")
        mat_chapter = Chapter(material_id=mat.id, title="第1章")
        db.add_all([mat_goal, mat_chapter])
        await db.flush()

        # 1. add_daily_plan_items without goal_id MUST pick standalone_goal, NOT mat_goal
        res = await execute_agent_write_draft(
            db,
            uid,
            "add_daily_plan_items",
            {
                "date": "2026-12-31",
                "items": [
                    {"title": "第3章清单⑤：RAG与文档分块", "planned_date": "2026-12-31"},
                    {"title": "第3章清单⑥：稠密与稀疏检索", "planned_date": "2026-12-31"},
                ],
            },
        )
        created_ids = [int(it["id"]) for it in res["created"]["items"]]
        assert all(int(it["goal_id"]) == int(standalone_goal.id) for it in res["created"]["items"])

        # 2. Both a legacy DailyPlan-linked non-chapter task AND a chapter-bound task
        # sitting on mat_goal MUST survive material deletion (Goal.material_id and
        # Task.chapter_id are simply unlinked).
        legacy_daily_task = Task(
            goal_id=mat_goal.id,
            title="历史误挂每日任务",
            planned_date=date(2026, 12, 31),
            status="pending",
        )
        chapter_task = Task(
            goal_id=mat_goal.id,
            chapter_id=mat_chapter.id,
            title="临时资料章节任务",
            planned_date=date(2026, 12, 31),
            status="pending",
        )
        db.add_all([legacy_daily_task, chapter_task])
        await db.flush()
        plan = await db.scalar(select(DailyPlan).where(DailyPlan.user_id == uid, DailyPlan.date == "2026-12-31"))
        plan.content = (plan.content or "") + f"\n- [ ] 历史误挂每日任务 <!-- task:{legacy_daily_task.id}:v1 -->"
        legacy_id = int(legacy_daily_task.id)
        chapter_task_id = int(chapter_task.id)
        mat_goal_id = int(mat_goal.id)
        mat_id = int(mat.id)
        await db.commit()

    # Delete the unrelated material
    async with session_factory() as db:
        service = MaterialService.__new__(MaterialService)
        service.db = db
        service.projections = SimpleNamespace(
            prepare_forget=AsyncMock(),
            forget=AsyncMock(return_value={"status": "deleted"}),
        )
        with patch("app.services.material_service.settings.KNOWLEDGE_V2_ENABLED", False):
            assert await service.delete_material(mat_id, uid) is True

    # Verify newly-created daily tasks, mat_goal (unlinked), legacy_daily_task,
    # and chapter_task (with chapter_id cleared) ALL survived, and update_task works cleanly.
    async with session_factory() as db:
        for cid in created_ids:
            assert await db.get(Task, cid) is not None
        surviving_mat_goal = await db.get(Goal, mat_goal_id)
        assert surviving_mat_goal is not None
        assert surviving_mat_goal.material_id is None
        preserved = await db.get(Task, legacy_id)
        assert preserved is not None
        assert int(preserved.goal_id) == mat_goal_id
        surviving_chapter_task = await db.get(Task, chapter_task_id)
        assert surviving_chapter_task is not None
        assert int(surviving_chapter_task.goal_id) == mat_goal_id
        assert surviving_chapter_task.chapter_id is None

        upd = await execute_update_task(
            db,
            uid,
            {
                "tasks": [
                    {"task_id": created_ids[0], "planned_date": "2027-01-01"},
                    {"task_id": legacy_id, "planned_date": "2027-01-02"},
                    {"task_id": chapter_task_id, "planned_date": "2027-01-03"},
                ]
            },
        )
        assert upd["updated_count"] == 3

        # 3. Missing tasks in an update_task draft return a clear title-aware 404 message
        with pytest.raises(HTTPException) as exc_info:
            await execute_update_task(
                db,
                uid,
                {
                    "tasks": [
                        {
                            "task_id": 999991,
                            "planned_date": "2027-01-01",
                            "current_title": "第3章清单⑤：RAG与文档分块",
                        },
                        {
                            "task_id": 999992,
                            "planned_date": "2027-01-01",
                            "current_title": "第3章清单⑥：稠密与稀疏检索",
                        },
                    ]
                },
            )
        assert exc_info.value.status_code == 404
        assert "2 项任务" in str(exc_info.value.detail)
        assert "第3章清单⑤：RAG与文档分块" in str(exc_info.value.detail)

    await engine.dispose()
