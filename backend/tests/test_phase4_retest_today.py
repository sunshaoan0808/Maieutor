"""Phase 4 acceptance tests: 48h auto-retest + concept lineage + variant review (T4.1) & Today primary action (T4.2)."""
from __future__ import annotations

import json
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import models  # noqa: F401
from app.database import Base
from app.models.anki import AnkiCard
from app.models.chat import ChatConversation, ChatMessage, ChatProject, ChatProjectMaterial
from app.models.concept import Concept, ConceptEdge, ConceptLink
from app.models.goal import Goal, Task
from app.models.material import Chapter, ChapterLearningState, Material
from app.models.outcome import GoalOutcomePolicy, OutcomeRetest
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.models.user import User
from app.routers.review import (
    ReviewCompleteRequest,
    complete_review_task,
    get_review_content,
    list_review_tasks,
    skip_review_task,
)
from app.services.outcome_attempt_service import submit_attempt
from app.services.outcome_service import policy_data, skip_retest
from app.services.review_lineage_service import (
    build_concept_lineage,
    build_two_step_variant_review,
)
from app.services.session_settlement_service import settle_conversation_session
from app.services.today_primary_action_service import resolve_today_primary_action
from app.utils.utc import utc_now_db


class FakeReviewProvider:
    def __init__(self, payload: dict):
        self.payload = payload
        self.max_output_tokens = 2048

    async def chat(self, messages, system_prompt="", temperature=0.0):
        return json.dumps(self.payload, ensure_ascii=False)


@pytest_asyncio.fixture
async def db_factory(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'phase4.db'}"
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as db:
        user = User(username="p4_learner", email="p4@test.local", hashed_password="x")
        db.add(user)
        await db.flush()
        mat = Material(
            user_id=user.id,
            title="Python 工程实战",
            file_type="md",
            content="# 第1章 作用域与闭包\n# 第2章 可变默认参数\n# 第3章 生成器与协程",
        )
        db.add(mat)
        await db.flush()
        ch1 = Chapter(material_id=mat.id, title="第1章 作用域与对象引用", content="引用与绑定", order_index=1)
        ch2 = Chapter(material_id=mat.id, title="第2章 可变默认参数陷阱", content="默认参数在定义时求值", order_index=2)
        ch3 = Chapter(material_id=mat.id, title="第3章 闭包晚绑定", content="循环变量晚绑定", order_index=3)
        db.add_all([ch1, ch2, ch3])
        await db.commit()
        ids = (user.id, mat.id, ch1.id, ch2.id, ch3.id)
    yield factory, ids
    await engine.dispose()


@pytest.mark.asyncio
async def test_t41_default_auto_schedule_true_assisted_answer_schedules_48h_and_skip_sticks(db_factory):
    """Acceptance #1: default auto_schedule=True; assisted answer auto-schedules 48h retest; explicit skip stays skipped."""
    factory, (user_id, mat_id, _ch1, ch2_id, _ch3) = db_factory
    async with factory() as db:
        goal = Goal(user_id=user_id, material_id=mat_id, title="掌握 Python 常见坑", status="active")
        db.add(goal)
        await db.flush()
        task = Task(goal_id=goal.id, chapter_id=ch2_id, title="掌握可变默认参数", status="pending")
        db.add(task)
        await db.flush()

        q1 = Question(
            user_id=user_id,
            chapter_id=ch2_id,
            question_type="choice",
            content="连续给两张订单加备注，为什么第二张里还有第一张的备注？",
            options=["A. 函数定义时默认列表只创建一次", "B. Python 缓存了返回值"],
            answer="A",
            explanation="可变默认参数在 def 执行时求值一次并跨调用共享。",
        )
        q2 = Question(
            user_id=user_id,
            chapter_id=ch2_id,
            question_type="choice",
            content="为什么下一批任务继承了上一批的计数列表？",
            options=["A. 默认列表在函数定义时绑定", "B. 多线程共享堆内存"],
            answer="A",
            explanation="同样是可变默认参数共享实例导致的。",
        )
        db.add_all([q1, q2])
        await db.commit()

        # Default policy_data reports auto_schedule=True without any manual configuration
        assert policy_data(None, goal.id)["auto_schedule"] is True
        assert policy_data(None, goal.id)["retest_delay_days"] == 2

        # Submit an assisted answer (hints="assisted") with NO manual policy configuration
        ev = await submit_attempt(
            db,
            user_id,
            task,
            goal,
            attempt_id=str(uuid.uuid4()),
            question_ref=None,
            answer_text="A",
            hint_exposure="assisted",
        )
        await db.commit()

        retest = await db.scalar(
            select(OutcomeRetest).where(OutcomeRetest.user_id == user_id, OutcomeRetest.evaluation_id == ev.id)
        )
        assert retest is not None
        assert retest.status in ("scheduled", "needs_question")
        assert retest.due_date is not None

        # Explicit skip marks status="skipped" permanently
        skipped = await skip_retest(db, user_id, retest.id)
        await db.commit()
        assert skipped is not None and skipped["status"] == "skipped"
        await db.refresh(retest)
        assert retest.status == "skipped"


@pytest.mark.asyncio
async def test_t41_lineage_bar_variant_question_honest_mastery_and_true_skip(db_factory):
    """Variant recall is practice, even with a high self-grade. Skip stays skipped."""
    factory, (user_id, _mat_id, _ch1, ch2_id, _ch3) = db_factory
    async with factory() as db:
        # Build explicit ConceptGraph lineage: 对象引用(pre) -> 可变默认参数(current) -> 闭包晚绑定(related)
        c_pre = Concept(user_id=user_id, name="对象引用与可变对象", name_normalized="对象引用与可变对象", description="可变对象被多个引用共享时修改会相互影响")
        c_cur = Concept(user_id=user_id, name="可变默认参数", name_normalized="可变默认参数", description="def 执行时只求值一次默认参数")
        c_rel = Concept(user_id=user_id, name="闭包晚绑定", name_normalized="闭包晚绑定", description="闭包在调用时而非定义时查找自由变量（晚绑定）")
        db.add_all([c_pre, c_cur, c_rel])
        await db.flush()
        db.add_all([
            ConceptEdge(
                user_id=user_id,
                from_concept_id=c_pre.id,
                to_concept_id=c_cur.id,
                edge_type="prerequisite_of",
            ),
            ConceptEdge(
                user_id=user_id,
                from_concept_id=c_cur.id,
                to_concept_id=c_rel.id,
                edge_type="related_to",
            ),
        ])
        await db.flush()

        # Settle a wrong question from Phase 3 -> auto-links into 48h ReviewSchedule!
        conv = ChatConversation(user_id=user_id, title="第2章对话", chapter_id=ch2_id)
        db.add(conv)
        await db.flush()
        question = "连续给两张订单加备注，为什么第二张里还有第一张的备注？"
        response = "默认列表每次调用都会新建，是 Python 缓存了函数返回值。"
        answer = "默认列表在函数定义时只创建一次，跨调用共享同一对象。"
        attempt = [
            ChatMessage(conversation_id=conv.id, turn_id="quiz", role="assistant", content=question),
            ChatMessage(conversation_id=conv.id, turn_id="answer", role="user", content=response),
            ChatMessage(conversation_id=conv.id, turn_id="answer", role="assistant", content=f"回答不正确。{answer}"),
        ]
        db.add_all(attempt)
        await db.commit()
        conv_id, c_cur_id = conv.id, c_cur.id
        evidence_ids = [message.id for message in attempt]

        settle_provider = FakeReviewProvider(
            {
                "cards": [],
                "memories": [],
                "wrong_questions": [
                    {
                        "content": question,
                        "user_answer": response,
                        "answer": answer,
                        "explanation": "应使用 None 作为默认值并在函数体内部新建 list。",
                        "knowledge_point": "可变默认参数",
                        "evidence_message_ids": evidence_ids,
                    }
                ],
            }
        )
        settle_res = await settle_conversation_session(
            db, user_id, conv_id, trigger="manual", provider=settle_provider
        )
        await db.commit()
        assert settle_res["status"] == "settled"
        assert len(settle_res["created_wrong_questions"]) == 1
        assert settle_res["created_wrong_questions"][0]["evidence_message_ids"] == evidence_ids
        wq_id = settle_res["created_wrong_questions"][0]["id"]

        # Verify 48h ReviewSchedule was automatically scheduled!
        sched = await db.scalar(
            select(ReviewSchedule).where(
                ReviewSchedule.user_id == user_id,
                ReviewSchedule.item_type == "question",
                ReviewSchedule.item_id == wq_id,
            )
        )
        assert sched is not None
        assert sched.status == "pending"
        assert sched.interval_days == 2

        # Attach concept_id and fast-forward due time to simulate 48h elapsed
        wq = await db.get(WrongQuestion, wq_id)
        wq.concept_id = c_cur_id
        sched.scheduled_date = utc_now_db() - timedelta(hours=1)
        await db.commit()

        # Generate two-step lineage + variant review content
        variant_provider = FakeReviewProvider(
            {
                "question": "【新场景】批处理任务函数 `def enqueue(item, batch=[])` 跑完第一批后，为什么第二批里残留了第一批的任务 ID？",
                "type": "short_answer",
                "hint": "想想 `batch=[]` 是在每次调用 enqueue 时创建，还是在 def 定义时创建。",
                "reference_answer": "默认列表在 def 定义时仅初始化一次，每次不传 batch 都会复用同一个列表实例。",
                "explanation": "改写为 `batch=None`，函数内部 `if batch is None: batch = []`。",
            }
        )
        content = await build_two_step_variant_review(
            db, user_id=user_id, task=sched, provider=variant_provider
        )

        # Verify concept lineage bar contains upstream & downstream/confusable nodes + relation hints
        lineage = content["concept_lineage"]
        assert lineage["current"]["name"] == "可变默认参数"
        assert any(p["name"] == "对象引用与可变对象" and "共享" in p["relation_hint"] for p in lineage["prerequisites"])
        assert any(r["name"] == "闭包晚绑定" and "晚绑定" in r["relation_hint"] for r in lineage["related_or_next"])

        # Verify variant question is a fresh scenario, NOT verbatim original prompt
        vq = content["variant_question"]
        assert vq["is_variant"] is True
        assert vq["question"] != question
        assert "enqueue" in vq["question"]

        fallback = await build_two_step_variant_review(db, user_id=user_id, task=sched, provider=FakeReviewProvider({}))
        assert "默认列表在函数定义时只创建一次" not in fallback["variant_question"]["reference_answer"]
        assert fallback["variant_question"]["explanation"] is None

        # Complete with used_hint=True and high self-grade (quality=5) -> MUST NOT become mastered!
        actor = SimpleNamespace(id=user_id)
        assisted_res = await complete_review_task(
            task_id=sched.id,
            body=ReviewCompleteRequest(
                attempt_id=uuid.uuid4(),
                quality=5,
                user_answer="看提示后想起来是定义时创建一次",
                used_hint=True,
                lineage_explanation="与对象引用共享有关",
            ),
            db=db,
            current_user=actor,
        )
        await db.commit()
        assert assisted_res["honest_status"] == "assisted"
        assert assisted_res["mastery_status_after"] == assisted_res["mastery_status_before"] != "mastered"

        # A plausible free-text answer without a trusted rubric is not independently verified.
        indep_res = await complete_review_task(
            task_id=sched.id,
            body=ReviewCompleteRequest(
                attempt_id=uuid.uuid4(),
                quality=4,
                user_answer="默认参数表达式仅在函数定义时求值一次，因此跨调用共享同一可变列表对象。",
                used_hint=False,
            ),
            db=db,
            current_user=actor,
        )
        await db.commit()
        assert indep_res["honest_status"] == "unverified"
        assert indep_res["mastery_status_after"] == indep_res["mastery_status_before"] != "mastered"

        # Explicit skip removes task from active review list permanently
        skip_res = await skip_review_task(task_id=sched.id, db=db, current_user=actor)
        await db.commit()
        assert skip_res == {"ok": True, "task_id": sched.id, "status": "skipped"}
        remaining = await list_review_tasks(scope="all", item_type="all", skip=0, limit=50, db=db, current_user=actor)
        assert all(row["task_id"] != sched.id for row in remaining)


@pytest.mark.asyncio
async def test_t42_today_primary_action_strict_priority_and_auto_handoff(db_factory):
    """Acceptance #4: GET /api/today/primary-action enforces due_retest > continue_chapter > next_roadmap_step with automatic handoff."""
    factory, (user_id, mat_id, ch1_id, ch2_id, _ch3) = db_factory
    now = utc_now_db()

    # Case 1: Only AI dynamic roadmap exists -> picks next_roadmap_step
    async with factory() as db:
        mat = await db.get(Material, mat_id)
        mat.dynamic_roadmap_json = json.dumps(
            {
                "steps": [
                    {"chapter_id": ch2_id, "title": "第2章 可变默认参数陷阱", "reason": "高频面试坑，先立竿见影掌握"},
                    {"chapter_id": ch1_id, "title": "第1章 作用域与对象引用", "reason": "再补底层引用机制"},
                ]
            },
            ensure_ascii=False,
        )
        await db.commit()

        res_roadmap = await resolve_today_primary_action(db, user_id, now=now)
        assert res_roadmap["primary_action"]["kind"] == "next_roadmap_step"
        assert "高频面试坑" in res_roadmap["primary_action"]["handoff"]
        assert f"chapter_id={ch2_id}" in res_roadmap["primary_action"]["route"]

        # Case 2: Add ChapterLearningState (auto-maintained by Phase 3) -> continue_chapter wins over roadmap!
        conv = ChatConversation(user_id=user_id, title="第2章精学", material_id=mat_id, chapter_id=ch2_id)
        db.add(conv)
        await db.flush()
        db.add(
            ChapterLearningState(
                user_id=user_id,
                chapter_id=ch2_id,
                current_stop_point="上次靠提示区分了可变默认参数和闭包晚绑定，下次从独立判断开始",
                last_conversation_id=conv.id,
            )
        )
        await db.commit()

        res_continue = await resolve_today_primary_action(db, user_id, now=now)
        assert res_continue["primary_action"]["kind"] == "continue_chapter"
        assert "可变默认参数和闭包晚绑定" in res_continue["primary_action"]["handoff"]
        assert res_continue["primary_action"]["route"] == f"/conversations/{conv.id}"

        # Case 3: Add due ReviewSchedule -> due_retest wins over continue_chapter!
        db.add(
            ReviewSchedule(
                user_id=user_id,
                item_type="chapter",
                item_id=ch2_id,
                scheduled_date=now - timedelta(minutes=30),
                interval_days=2,
                ease_factor=250,
                repetitions=0,
                status="pending",
                is_archived=False,
            )
        )
        await db.commit()

        res_due = await resolve_today_primary_action(db, user_id, now=now)
        assert res_due["primary_action"]["kind"] == "due_retest"
        assert res_due["primary_action"]["cta"] == "用 3 分钟完成复测"
        assert res_due["primary_action"]["route"] == f"/review?start=1&task_id={res_due['primary_action']['meta']['review_id']}"
        assert "可变默认参数和闭包晚绑定" in res_due["primary_action"]["handoff"]


@pytest.mark.asyncio
async def test_today_continue_task_routes_to_coach_and_preserves_practice_route(db_factory):
    factory, _ = db_factory
    now = utc_now_db()
    async with factory() as db:
        user = User(username="today_task_coach", email="today_task_coach@example.com", hashed_password="x")
        db.add(user)
        await db.flush()
        mat = Material(user_id=user.id, title="深入理解 Agent", file_type="md", content="# 第2章")
        db.add(mat)
        await db.flush()
        goal = Goal(user_id=user.id, material_id=mat.id, title="完成深入理解Agent学习", status="active")
        db.add(goal)
        await db.flush()
        task = Task(
            goal_id=goal.id, title="完成第二章Agent学习", status="in_progress",
            planned_date=now.date(),
        )
        db.add(task)
        await db.commit()
        uid, mid, tid = user.id, mat.id, task.id

    # Case 1: No conversation yet -> opens Coach home with task prompt while keeping practice_route.
    async with factory() as db:
        res_no_conv = await resolve_today_primary_action(db, uid, now=now)
        action = res_no_conv["primary_action"]
        assert action["cta"] == "继续学习"
        assert action["route"].startswith("/?ask=")
        assert action["meta"]["practice_route"] == f"/practice/{tid}"

    # Case 2: Related Coach conversation exists -> jumps directly back to /conversations/{cid}.
    async with factory() as db:
        conv = ChatConversation(user_id=uid, material_id=mid, title="第二章 Agent 主教练课堂")
        db.add(conv)
        await db.flush()
        db.add(ChatMessage(conversation_id=conv.id, role="user", content="我们开始学第二章吧", created_at=now))
        await db.commit()
        cid = conv.id

    async with factory() as db:
        res_with_conv = await resolve_today_primary_action(db, uid, now=now)
        action = res_with_conv["primary_action"]
        assert action["cta"] == "继续学习"
        assert action["route"] == f"/conversations/{cid}"
        assert action["meta"]["conversation_id"] == cid
        assert action["meta"]["practice_route"] == f"/practice/{tid}"


@pytest.mark.asyncio
async def test_today_continue_task_s01_prevents_cross_course_and_cross_chapter_jump(db_factory):
    """S01 regression matrix: never hijack an unrelated course, material, or chapter."""
    from urllib.parse import unquote

    factory, _ = db_factory
    now = utc_now_db()

    # Case A: Unbound task「复习高数导数」+ recent unrelated chat「法语发音」-> opens task draft, not French chat.
    async with factory() as db:
        u1 = User(username="s01_unbound", email="s01_unbound@example.com", hashed_password="x")
        db.add(u1)
        await db.flush()
        g_math = Goal(user_id=u1.id, title="高数期末复习", status="active")
        db.add(g_math)
        await db.flush()
        t_math = Task(goal_id=g_math.id, title="复习高数导数", status="in_progress", planned_date=now.date())
        db.add(t_math)
        c_french = ChatConversation(user_id=u1.id, title="法语发音练习")
        db.add(c_french)
        await db.flush()
        db.add(ChatMessage(conversation_id=c_french.id, role="user", content="法语小舌音怎么发", created_at=now))
        await db.commit()
        u1_id, g_math_id, t_math_id = u1.id, g_math.id, t_math.id

    async with factory() as db:
        res = await resolve_today_primary_action(db, u1_id, goal_id=g_math_id, now=now)
        action = res["primary_action"]
        assert action["cta"] == "继续学习"
        assert action["route"].startswith("/?ask=")
        assert "复习高数导数" in unquote(action["route"])
        assert action["meta"].get("conversation_id") is None
        assert action["meta"]["practice_route"] == f"/practice/{t_math_id}"

    # Case B: Unbound task has an older matching conversation, later user chats French -> resumes original task chat.
    async with factory() as db:
        c_math = ChatConversation(user_id=u1_id, title="高数导数梳理")
        db.add(c_math)
        await db.flush()
        db.add(ChatMessage(
            conversation_id=c_math.id,
            role="user",
            content="继续学习任务「复习高数导数」",
            created_at=now - timedelta(hours=3),
        ))
        await db.commit()
        c_math_id = c_math.id

    async with factory() as db:
        res = await resolve_today_primary_action(db, u1_id, goal_id=g_math_id, now=now)
        action = res["primary_action"]
        assert action["route"] == f"/conversations/{c_math_id}"
        assert action["meta"]["conversation_id"] == c_math_id
        assert action["meta"]["practice_route"] == f"/practice/{t_math_id}"

    # Archived matching conversation must never be re-selected.
    async with factory() as db:
        conv_row = await db.get(ChatConversation, c_math_id)
        assert conv_row is not None
        conv_row.is_archived = True
        await db.commit()

    async with factory() as db:
        res = await resolve_today_primary_action(db, u1_id, goal_id=g_math_id, now=now)
        action = res["primary_action"]
        assert action["route"].startswith("/?ask=")
        assert "复习高数导数" in unquote(action["route"])
        assert action["meta"].get("conversation_id") is None

    # Case C: Bound task「Python 列表」(Mat 1) vs another material's「Python 网络编程」(Mat 2) -> never cross material.
    async with factory() as db:
        u2 = User(username="s01_cross_mat", email="s01_cross_mat@example.com", hashed_password="x")
        db.add(u2)
        await db.flush()
        m_py_basic = Material(user_id=u2.id, title="Python 基础教材", file_type="md", content="# 列表")
        m_py_net = Material(user_id=u2.id, title="Python 网络编程", file_type="md", content="# Socket")
        db.add_all([m_py_basic, m_py_net])
        await db.flush()
        g_py = Goal(user_id=u2.id, material_id=m_py_basic.id, title="掌握 Python 基础", status="active")
        db.add(g_py)
        await db.flush()
        t_list = Task(goal_id=g_py.id, title="Python 列表", status="in_progress", planned_date=now.date())
        db.add(t_list)
        c_net = ChatConversation(user_id=u2.id, material_id=m_py_net.id, title="Python 网络编程")
        db.add(c_net)
        await db.flush()
        db.add(ChatMessage(conversation_id=c_net.id, role="user", content="讲一下 TCP socket", created_at=now))
        # Also add an unbound conversation that only shares the word "Python".
        c_unbound_net = ChatConversation(user_id=u2.id, title="Python 网络编程答疑")
        db.add(c_unbound_net)
        await db.flush()
        db.add(ChatMessage(conversation_id=c_unbound_net.id, role="user", content="HTTP 请求头", created_at=now))
        await db.commit()
        u2_id, g_py_id, t_list_id = u2.id, g_py.id, t_list.id

    async with factory() as db:
        res = await resolve_today_primary_action(db, u2_id, goal_id=g_py_id, now=now)
        action = res["primary_action"]
        assert action["route"].startswith("/?ask=")
        assert "Python 列表" in unquote(action["route"])
        assert action["meta"].get("conversation_id") is None
        assert action["meta"]["practice_route"] == f"/practice/{t_list_id}"

    # Case D: Multi-material project + multi-chapter book must respect material & chapter boundaries.
    async with factory() as db:
        u3 = User(username="s01_proj_chap", email="s01_proj_chap@example.com", hashed_password="x")
        db.add(u3)
        await db.flush()
        m_calc = Material(user_id=u3.id, title="高等数学", file_type="md", content="# 导数\n# 积分")
        m_linalg = Material(user_id=u3.id, title="线性代数", file_type="md", content="# 特征值")
        db.add_all([m_calc, m_linalg])
        await db.flush()
        ch_deriv = Chapter(material_id=m_calc.id, title="导数与微分", order_index=1, content="导数定义")
        ch_integ = Chapter(material_id=m_calc.id, title="不定积分", order_index=2, content="积分定义")
        db.add_all([ch_deriv, ch_integ])
        await db.flush()
        proj = ChatProject(user_id=u3.id, name="考研数学")
        db.add(proj)
        await db.flush()
        db.add_all([
            ChatProjectMaterial(project_id=proj.id, material_id=m_calc.id),
            ChatProjectMaterial(project_id=proj.id, material_id=m_linalg.id),
        ])
        g_calc = Goal(user_id=u3.id, material_id=m_calc.id, title="高数通关", status="active")
        db.add(g_calc)
        await db.flush()
        t_deriv = Task(
            goal_id=g_calc.id, chapter_id=ch_deriv.id, title="攻克导数与微分",
            status="in_progress", planned_date=now.date(),
        )
        db.add(t_deriv)
        # Same project, different material (linear algebra) AND same book, wrong chapter (integrals).
        c_linalg = ChatConversation(user_id=u3.id, project_id=proj.id, title="线代特征值")
        c_integ = ChatConversation(user_id=u3.id, material_id=m_calc.id, chapter_id=ch_integ.id, title="不定积分例题")
        db.add_all([c_linalg, c_integ])
        await db.flush()
        db.add(ChatMessage(conversation_id=c_linalg.id, role="user", content="特征值怎么求", created_at=now))
        db.add(ChatMessage(conversation_id=c_integ.id, role="user", content="分部积分法", created_at=now))
        await db.commit()
        u3_id, g_calc_id, m_calc_id, ch_deriv_id, t_deriv_id = (
            u3.id, g_calc.id, m_calc.id, ch_deriv.id, t_deriv.id
        )

    # No matching chapter conversation yet -> falls back to task draft instead of jumping to integrals or linear algebra.
    async with factory() as db:
        res = await resolve_today_primary_action(db, u3_id, goal_id=g_calc_id, now=now)
        action = res["primary_action"]
        assert action["route"].startswith("/?ask=")
        assert "攻克导数与微分" in unquote(action["route"])
        assert action["meta"].get("conversation_id") is None
        assert action["meta"]["practice_route"] == f"/practice/{t_deriv_id}"

    # Once an older conversation exists for ch_deriv, it must be selected over the newer ch_integ conversation.
    async with factory() as db:
        c_deriv = ChatConversation(
            user_id=u3_id, material_id=m_calc_id, chapter_id=ch_deriv_id, title="导数入门",
        )
        db.add(c_deriv)
        await db.flush()
        db.add(ChatMessage(
            conversation_id=c_deriv.id, role="user", content="导数的几何意义是什么",
            created_at=now - timedelta(hours=5),
        ))
        await db.commit()
        c_deriv_id = c_deriv.id

    async with factory() as db:
        res = await resolve_today_primary_action(db, u3_id, goal_id=g_calc_id, now=now)
        action = res["primary_action"]
        assert action["route"] == f"/conversations/{c_deriv_id}"
        assert action["meta"]["conversation_id"] == c_deriv_id
        assert action["meta"]["practice_route"] == f"/practice/{t_deriv_id}"

    # Case E (P1 review counterexample 1): Same textbook with multiple chapters, task bound to
    # book WITHOUT chapter_id ("复习高数导数"), only an integrals conversation exists -> must NOT
    # jump to integrals just because they share the same book.
    async with factory() as db:
        u4 = User(username="s01_same_book_no_ch", email="s01_same_book_no_ch@example.com", hashed_password="x")
        db.add(u4)
        await db.flush()
        m_math = Material(user_id=u4.id, title="高等数学", file_type="md", content="# 导数与微分\n# 不定积分")
        db.add(m_math)
        await db.flush()
        ch_d = Chapter(material_id=m_math.id, title="导数与微分", order_index=1, content="导数定义")
        ch_i = Chapter(material_id=m_math.id, title="不定积分", order_index=2, content="积分定义")
        db.add_all([ch_d, ch_i])
        await db.flush()
        g_m = Goal(user_id=u4.id, material_id=m_math.id, title="高数复习", status="active")
        db.add(g_m)
        await db.flush()
        t_no_ch = Task(goal_id=g_m.id, chapter_id=None, title="复习高数导数", status="in_progress", planned_date=now.date())
        db.add(t_no_ch)
        c_only_integ = ChatConversation(user_id=u4.id, material_id=m_math.id, chapter_id=ch_i.id, title="不定积分例题")
        db.add(c_only_integ)
        await db.flush()
        db.add(ChatMessage(conversation_id=c_only_integ.id, role="user", content="请讲解分部积分", created_at=now))
        await db.commit()
        u4_id, g_m_id, t_no_ch_id = u4.id, g_m.id, t_no_ch.id

    async with factory() as db:
        res = await resolve_today_primary_action(db, u4_id, goal_id=g_m_id, now=now)
        action = res["primary_action"]
        assert action["route"].startswith("/?ask=")
        assert "复习高数导数" in unquote(action["route"])
        assert action["meta"].get("conversation_id") is None
        assert action["meta"]["practice_route"] == f"/practice/{t_no_ch_id}"

    # Case F (P1 review counterexample 2): Unbound generic-word task titled only "学习" must NOT
    # match an unrelated conversation titled "法语学习" on the generic word "学习".
    async with factory() as db:
        u5 = User(username="s01_generic_word", email="s01_generic_word@example.com", hashed_password="x")
        db.add(u5)
        await db.flush()
        g_gen = Goal(user_id=u5.id, title="日常计划", status="active")
        db.add(g_gen)
        await db.flush()
        t_gen = Task(goal_id=g_gen.id, title="学习", status="in_progress", planned_date=now.date())
        db.add(t_gen)
        c_fr = ChatConversation(user_id=u5.id, title="法语学习")
        db.add(c_fr)
        await db.flush()
        db.add(ChatMessage(conversation_id=c_fr.id, role="user", content="法语动词变位", created_at=now))
        await db.commit()
        u5_id, g_gen_id, t_gen_id = u5.id, g_gen.id, t_gen.id

    async with factory() as db:
        res = await resolve_today_primary_action(db, u5_id, goal_id=g_gen_id, now=now)
        action = res["primary_action"]
        assert action["route"].startswith("/?ask=")
        assert "学习" in unquote(action["route"])
        assert action["meta"].get("conversation_id") is None
        assert action["meta"]["practice_route"] == f"/practice/{t_gen_id}"


@pytest.mark.asyncio
async def test_today_distinguishes_technical_names_and_chapter_numbers(db_factory):
    factory, (uid, *_) = db_factory
    now = utc_now_db()
    async with factory() as db:
        goal = Goal(user_id=uid, title="后端开发", status="active")
        db.add(goal)
        await db.flush()
        task = Task(goal_id=goal.id, title="学习 Java", status="in_progress", planned_date=now.date())
        db.add(task)
        for title in ("JavaScript 数组操作", "NoSQL 数据库", "第一章 英语听力"):
            chat = ChatConversation(user_id=uid, title=title)
            db.add(chat)
            await db.flush()
            db.add(ChatMessage(conversation_id=chat.id, role="user", content=title, created_at=now))
        for title in ("学习 Java", "复习 SQL", "第一章", "复习第 1 章"):
            task.title = title
            await db.commit()
            result = await resolve_today_primary_action(db, uid, goal_id=goal.id, now=now)
            action = result["primary_action"]
            assert action["route"].startswith("/?ask="), title
            assert action["meta"]["practice_route"] == f"/practice/{task.id}"

        task.title = "学习 Java"
        correct = ChatConversation(user_id=uid, title="复习JAVA核心语法")
        db.add(correct)
        await db.flush()
        db.add(ChatMessage(conversation_id=correct.id, role="user", content="讲解泛型", created_at=now - timedelta(days=1)))
        await db.commit()
        result = await resolve_today_primary_action(db, uid, goal_id=goal.id, now=now)
        assert result["primary_action"]["route"] == f"/conversations/{correct.id}"

        # Short 2-char CJK subjects must not falsely match modified compounds (虚函数, 离散数学, 生物化学, 偏导数).
        for title in ("虚函数与多态", "离散数学图论", "生物化学代谢", "偏导数与全微分"):
            chat = ChatConversation(user_id=uid, title=title)
            db.add(chat)
            await db.flush()
            db.add(ChatMessage(conversation_id=chat.id, role="user", content=title, created_at=now))
        for title in ("学习函数", "学习数学", "学习化学", "复习导数"):
            task.title = title
            await db.commit()
            result = await resolve_today_primary_action(db, uid, goal_id=goal.id, now=now)
            assert result["primary_action"]["route"].startswith("/?ask="), title

        good_func = ChatConversation(user_id=uid, title="函数与极限入门")
        db.add(good_func)
        await db.flush()
        db.add(ChatMessage(conversation_id=good_func.id, role="user", content="定义域", created_at=now - timedelta(days=1)))
        task.title = "学习函数"
        await db.commit()
        result = await resolve_today_primary_action(db, uid, goal_id=goal.id, now=now)
        assert result["primary_action"]["route"] == f"/conversations/{good_func.id}"


@pytest.mark.asyncio
async def test_today_project_material_conflict_survives_topic_fallback(db_factory):
    factory, (uid, *_) = db_factory
    now = utc_now_db()
    async with factory() as db:
        calc = Material(user_id=uid, title="高等数学", file_type="md")
        algebra = Material(user_id=uid, title="数学/线性代数.pdf", file_type="pdf")
        project = ChatProject(user_id=uid, name="数学")
        db.add_all([calc, algebra, project])
        await db.flush()
        db.add_all([ChatProjectMaterial(project_id=project.id, material_id=m.id) for m in (calc, algebra)])
        goal = Goal(user_id=uid, material_id=calc.id, title="高数", status="active")
        db.add(goal)
        await db.flush()
        task = Task(goal_id=goal.id, title="练习导数", status="in_progress", planned_date=now.date())
        db.add(task)
        for title, opening in [("线性代数：导数练习", "从第一题开始"), ("导数练习", "先讲线性代数这本书")]:
            chat = ChatConversation(user_id=uid, project_id=project.id, title=title)
            db.add(chat)
            await db.flush()
            db.add(ChatMessage(conversation_id=chat.id, role="user", content=opening, created_at=now))
        # Also test an unbound free chat (project_id=None, material_id=None) naming another textbook.
        unbound_algebra = ChatConversation(user_id=uid, title="线性代数：导数练习")
        db.add(unbound_algebra)
        await db.flush()
        db.add(ChatMessage(conversation_id=unbound_algebra.id, role="user", content="矩阵求导", created_at=now))
        await db.commit()
        action = (await resolve_today_primary_action(db, uid, goal_id=goal.id, now=now))["primary_action"]
        assert action["route"].startswith("/?ask=")
        assert action["meta"]["practice_route"] == f"/practice/{task.id}"
