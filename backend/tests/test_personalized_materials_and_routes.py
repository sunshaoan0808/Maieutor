"""PC-11–14: deterministic service paths on synthetic, owner-scoped data."""
from __future__ import annotations

import json
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.concept import Concept, ConceptLink
from app.models.chat import ChatProject, ChatProjectMaterial
from app.models.goal import Goal, Task
from app.models.knowledge import KnowledgeSource
from app.models.learner_model import LearnerEvidence
from app.models.learning_event import LearningEvent
from app.models.learning_roadmap import DiagnosticRun, LearningRoadmapVersion
from app.models.material import Chapter, Material
from app.models.note import Note
from app.models.user import User
from app.services import roadmap_diagnostic_service as diagnosis
from app.services import roadmap_version_service as versions
from app.services.anchor_case_service import (
    create_anchor_case, ensure_anchor_case_for_goal, infer_anchor_mode_and_starter,
    resolve_or_ensure_anchor_case_for_context,
)
from app.services.doc_role_service import classify_doc_role
from app.services.folder_mindmap_service import get_folder_mindmap, update_folder_mindmap
from app.services.material_workspace_service import get_material_workspace
from app.services.note_diagnosis_service import find_authoritative_material_evidence
from app.services.roadmap_canvas_service import edit_canvas, import_canvas


@pytest_asyncio.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/pc11-14.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            session.add_all(User(id=i, username=f"student{i}", email=f"{i}@test.invalid", hashed_password="x")
                            for i in (1, 2))
            await session.flush()
            yield session
    finally:
        await engine.dispose()


TEXT = "# 基本概念\n这里先介绍基础结构。\n## 定义\n条件必须全部满足。\n## 例子\n比较下列两种情形。"


@pytest.mark.asyncio
async def test_map_respects_teaching_structure_manual_exclusion_and_role(db):
    examples = [
        ("Python 单元测试入门教程", TEXT), ("操作系统作业调度原理", TEXT),
        ("Database Index Design", TEXT), ("科技写作：如何总结", TEXT),
        ("综合卷", "考试时间：90分钟 满分100\n一、选择题\nA.甲 B.乙 C.丙"),
        ("术语索引", "B树 …… 34\n倒排表 …… 51\n索引 …… 13"), ("我的复习笔记", TEXT),
    ]
    for i, (name, body) in enumerate(examples, 1):
        db.add(Material(id=i, user_id=1, title=f"课程 / {name}.md", content=body,
                        doc_role=classify_doc_role(name, body)))
    await db.commit()
    view = await get_folder_mindmap(db, 1, "课程")
    assert {f["id"] for f in view["files"] if f["included"]} == {1, 2, 3, 4}
    # Old, pre-PC11 automatic guesses are corrected on read, without rewriting storage.
    old = await db.get(Material, 1)
    old.doc_role = "exam"
    await db.commit()
    refreshed = await get_folder_mindmap(db, 1, "课程")
    assert next(f for f in refreshed["files"] if f["id"] == 1)["included"] and old.doc_role == "exam"
    await update_folder_mindmap(db, 1, folder_path="课程", included_material_ids=[1, 2, 3], excluded_material_ids=[4, 5])
    for i in (4, 5):
        material = await db.get(Material, i)
        material.doc_role, material.doc_role_source = "textbook", "manual"
    await db.commit()
    view = await get_folder_mindmap(db, 1, "课程")
    assert {f["id"] for f in view["files"] if f["included"]} == {1, 2, 3}


@pytest.mark.asyncio
async def test_role_alone_or_a_long_copy_is_not_corroboration(db):
    body = "个人草稿：行变换不会改变任何矩阵的特征值。" * 100
    note = Note(user_id=1, material_id=1, title="矩阵", content=body)
    source = Material(user_id=1, id=1, title="待整理", content=body)
    db.add(source)
    await db.commit()
    assert not (await get_material_workspace(db, 1, 1))["is_ground_truth_material"]
    assert await find_authoritative_material_evidence(db, 1, note) is None
    source.doc_role, source.doc_role_source = "textbook", "manual"
    await db.commit()
    assert await find_authoritative_material_evidence(db, 1, note) is None
    source.content = "# 第三章 特征值\n只有相似变换保持特征值，一般行变换不满足这一性质。" * 3
    await db.commit()
    assert (await find_authoritative_material_evidence(db, 1, note))["material_id"] == 1
    source.doc_role = "notes"
    await db.commit()
    assert await find_authoritative_material_evidence(db, 1, note) is None


@pytest.mark.parametrize("title", ["Web Storage", "Paragraph Writing", "Photoshop", "Thai grammar"])
def test_no_accidental_engineering_sandbox(title):
    mode, _, _, _, _ = infer_anchor_mode_and_starter(title)
    assert mode != "evolving_system"


@pytest.mark.asyncio
async def test_anchor_task_shapes_the_sandbox_and_lookup_does_not_create_one(db):
    service = infer_anchor_mode_and_starter("构建 Agent", description="企业客服处理售后退款")
    research = infer_anchor_mode_and_starter("构建 Agent", material_title="科研文献检索与引用核验")
    assert "客服" in service[2] and "引用" in str(research[4])
    assert service[4]["modules"] != research[4]["modules"]
    lookup = Goal(user_id=1, title="Agent 词汇速查")
    db.add(lookup)
    await db.flush()
    assert await ensure_anchor_case_for_goal(db, user_id=1, goal=lookup) == (None, False)
    db.add_all([Material(id=10, user_id=1, title="工具使用"),
                ChatProject(id=1, user_id=1, name="科研检索"), ChatProject(id=2, user_id=2, name="客服工单")])
    db.add_all([ChatProjectMaterial(project_id=i, material_id=10) for i in (1, 2)])
    goal = Goal(user_id=1, material_id=10, title="Agent 开发")
    db.add(goal)
    await db.flush()
    case, created = await ensure_anchor_case_for_goal(db, user_id=1, goal=goal)
    assert created and case.origin == "pedagogical_sandbox" and "科研" in case.title
    actual = Goal(user_id=1, material_id=10, title="我的 Agent")
    db.add(actual)
    await db.flush()
    real = await create_anchor_case(db, user_id=1, owner_id=actual.id, origin="user_real_project")
    assert real["title"] == actual.title and not real["modules"] and not real["open_tensions"]
    assert await resolve_or_ensure_anchor_case_for_context(db, user_id=1, material_id=10) == (None, False)


async def draft(db, goal, run_id=None):
    return await versions.create_draft(db, 1, goal_id=goal.id, diagnostic_run_id=run_id, use_ai_summary=False)


async def confirm(db, pending):
    return await versions.confirm_draft(db, 1, pending["id"], expected_revision=pending["revision"],
                                        preview_hash=pending["preview_hash"], auto_shift_unlocked=False)


def nodes(view):
    return [n for stage in view["stages"] for n in stage["nodes"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("title,topic", [("AI 应用开发", "API"), ("招投标法规", "法规"),
    ("Thai grammar", "grammar"), ("线性代数", "矩阵"), ("临床医学", "病史"), ("Django", "ORM")])
async def test_first_route_and_diagnostic_are_for_the_actual_goal(db, title, topic):
    goal = Goal(title=title, user_id=1)
    db.add(goal)
    await db.flush()
    view = await versions.current_view(db, 1, goal_id=goal.id)
    run = await diagnosis.start_diagnostic(db, 1, goal.id)
    question = await diagnosis.next_question(db, 1, run["id"])
    preview = await draft(db, goal, run["id"])
    assert topic in str([n["title"] for n in nodes(preview["route"])])
    assert question["node_key"] == nodes(view)[0]["key"]
    for text in (str(view), str(question), str(preview)):
        assert all(name not in text for name in ("启问", "企业标书", "投标系统", "简历中", "Jev"))
        if title != "AI 应用开发":
            assert "ai_application" not in text and "FastAPI" not in text


@pytest.mark.asyncio
async def test_bound_book_intent_version_and_diagnostic_survive_rename(db):
    book = Material(id=10, user_id=1, title="数据库教程", content=TEXT)
    exam = Goal(user_id=1, title="数据库备考", material_id=10, plan_total_days=3)
    project = Goal(user_id=1, title="数据库项目实战", material_id=10)
    db.add_all([book, exam, project, Material(id=11, user_id=2, title=book.title)])
    db.add_all([Chapter(id=21, material_id=10, title="关系模型", order_index=1),
                Chapter(id=22, material_id=10, title="事务隔离", order_index=2),
                Chapter(id=23, material_id=11, title="他人教材", order_index=1)])
    db.add_all([Concept(id=31, user_id=1, name="读已提交", name_normalized="读已提交"),
                ConceptLink(user_id=1, concept_id=31, target_type="chapter", target_id=22)])
    await db.flush()
    db.add(LearningEvent(id=41, user_id=1, goal_id=exam.id, event_type="practice.answered"))
    db.add(LearnerEvidence(user_id=1, concept_id=31, source_event_id=41, source_type="practice_event",
                           observed_at=datetime(2026, 11, 12), score=1, reliability=0.95, model_version="test",
                           evidence_type="explanation", evidence_category="direct",
                           payload={"independent": True, "hint_used": False}))
    await db.commit()
    one, two = await draft(db, exam), await draft(db, project)
    assert "他人教材" not in str(one) and "他人教材" not in str(two)
    a, b = [next(n for n in nodes(x["route"]) if n["title"] == "事务隔离") for x in (one, two)]
    assert a["assessment_criteria"] != b["assessment_criteria"]
    assert a["evidence_counts"]["direct"] == 1 and not b["evidence"]
    assert a["concept_ids"] == [31] and a["suggested_prerequisites"] == [nodes(one["route"])[0]["key"]]
    original = await confirm(db, one)
    db.add(Task(goal_id=exam.id, title="另一个标题", roadmap_node_key=a["key"], roadmap_version_id=original["id"]))
    run = await diagnosis.start_diagnostic(db, 1, exam.id)
    pending = await draft(db, exam)
    updated = await edit_canvas(db, 1, pending["id"], pending["revision"],
                                {"action": "node_edit", "node_key": a["key"], "title": "并发可见性"})
    active = await confirm(db, updated)
    await db.commit()
    db.expire_all()
    view = await versions.current_view(db, 1, goal_id=active["goal_id"])
    renamed = next(n for n in nodes(view) if n["key"] == a["key"])
    assert view["active_version"]["id"] == active["id"]
    assert renamed["title"] == "并发可见性" and renamed["concept_ids"] == [31] and renamed["task_count"] == 1
    assert renamed["evidence"][0]["source_event_id"] == 41 and renamed["status"] == "needs_validation"
    first = await diagnosis.next_question(db, 1, run["id"])
    await diagnosis.submit_answer(db, 1, run["id"], node_key=first["node_key"], answer="不知道",
                                  hint_used=False, client_answer_id="a")
    second = await diagnosis.next_question(db, 1, run["id"])
    assert second["node_title"] == "事务隔离"  # frozen at diagnostic start
    goal = await db.get(Goal, active["goal_id"])
    rebuilt = await draft(db, goal, run["id"])
    assert nodes(rebuilt["route"])[1]["title"] == "并发可见性"
    assert nodes(rebuilt["route"])[0]["diagnostic_evidence"]["verdict"] == "incorrect"


@pytest.mark.asyncio
async def test_same_book_saved_order_is_validated_against_goal_and_prerequisites(db):
    from app.services.material_workspace_service import material_route

    book = Material(id=42, user_id=1, title="星图 / 测量教程", content=TEXT)
    chapters = [Chapter(id=i, title=t, material_id=42, order_index=i)
                for i, t in [(51, "量纲"), (52, "观测实验")]]
    exam = Goal(user_id=1, title="测量", description="期末备考", folder_path="星图")
    project = Goal(user_id=1, title="测量", description="已有基础，用于项目实战", folder_path="星图")
    db.add_all([book, exam, project, *chapters])
    await db.flush()
    route = material_route(book, chapters)
    route.update(generated_by="ai", user_intent="先练项目交付", reordered=True)
    route["steps"].reverse()
    route["steps"][0].update(order=1, prerequisites=[], reason="先观察仪器读数")
    route["steps"][1].update(order=2, prerequisites=[52], reason="根据读数复核单位")
    book.dynamic_roadmap_json = json.dumps(route)
    await db.flush()
    async def first(goal):
        view = await versions.current_view(db, 1, goal_id=goal.id)
        return nodes(view)[0]

    assert (await first(exam))["title"] == "量纲"
    planned = await first(project)
    assert planned["title"] == "观测实验" and "仪器读数" in planned["why"]
    assert "先不看提示" in planned["assessment_criteria"] and planned["status"] == "needs_diagnosis"
    route["steps"][0]["prerequisites"] = [51]  # circular / forward dependency
    book.dynamic_roadmap_json = json.dumps(route)
    await db.flush()
    assert (await first(project))["title"] == "量纲"


@pytest.mark.asyncio
async def test_custom_snapshot_legacy_run_and_stale_confirmation(db):
    goal = Goal(title="线性代数", user_id=1)
    db.add(goal)
    await db.flush()
    active = await confirm(db, await import_canvas(db, 1, goal.id, "## 阶段一：实验\n- 自选验证"))
    legacy = DiagnosticRun(user_id=1, goal_id=goal.id, direction_key="general", status="active",
                           coverage={"_meta": {"node_order": ["custom-goal"], "total_nodes": 1}},
                           prompt_version="roadmap-diagnostic-v1")
    db.add(legacy)
    await db.flush()
    assert (await diagnosis.next_question(db, 1, legacy.id))["node_key"] == "custom-goal"
    candidate = await draft(db, goal, legacy.id)
    assert nodes(candidate["route"])[0]["title"] == "自选验证"
    row = await db.get(LearningRoadmapVersion, active["id"])
    row.status = "archived"
    await db.flush()
    with pytest.raises(versions.RoadmapVersionConflict):
        await confirm(db, candidate)
    assert (await db.scalar(select(LearningRoadmapVersion).where(
        LearningRoadmapVersion.id == candidate["id"]))).status == "draft"


@pytest.mark.asyncio
async def test_source_revision_cannot_promote_a_stale_draft_or_rebind_answers(db):
    book = Material(id=1, user_id=1, title="书", content=TEXT)
    goal = Goal(user_id=1, material_id=1, title="准备考试")
    db.add_all([book, goal, Chapter(id=1, material_id=1, title="章节一", order_index=1),
                Concept(id=9, user_id=1, name="图", name_normalized="图"),
                ConceptLink(user_id=1, concept_id=9, target_type="chapter", target_id=1)])
    await db.flush()
    candidate = await draft(db, goal)
    run = await diagnosis.start_diagnostic(db, 1, goal.id)
    question = await diagnosis.next_question(db, 1, run["id"])
    book.content = "另一个版本的内容"
    await db.flush()
    with pytest.raises(versions.RoadmapVersionConflict) as error:
        await confirm(db, candidate)
    assert error.value.code == "SOURCE_CHANGED"
    result = await diagnosis.submit_answer(db, 1, run["id"], node_key=question["node_key"], answer="不知道",
                                           hint_used=False, client_answer_id="original")
    assert not result["evidence_recorded"]
    retry = await diagnosis.submit_answer(db, 1, run["id"], node_key=question["node_key"], answer="不知道",
                                         hint_used=False, client_answer_id="original")
    assert not retry["created"] and retry["progress"] == result["progress"]
    new = await draft(db, goal, run["id"])
    assert "diagnostic_evidence" not in nodes(new["route"])[0]
    db.add(KnowledgeSource(user_id=1, source_record_id=1, source_key="material:1", source_type="material",
                           status="deleted"))
    await db.flush()
    with pytest.raises(versions.RoadmapVersionConflict) as revoked:
        await confirm(db, new)
    assert revoked.value.code == "SOURCE_CHANGED"


@pytest.mark.asyncio
async def test_no_goal_is_read_only_and_does_not_assign_a_course(db):
    preview = await versions.current_view(db, 1)
    assert not preview["goal"] and preview["direction"]["key"] == "general"
    assert not await db.scalar(select(Goal.id)) and not await db.scalar(select(LearningRoadmapVersion.id))


@pytest.mark.asyncio
async def test_regeneration_cannot_supersede_an_edited_draft(db, monkeypatch):
    goal = Goal(user_id=1, title="英语交流")
    db.add(goal)
    await db.flush()
    existing = await import_canvas(db, 1, goal.id, "## 阶段一：工作\n- 商谈发货条件")
    await db.commit()
    provider = AsyncMock()
    monkeypatch.setattr(versions.AIProviderFactory, "create_provider", provider)
    with pytest.raises(versions.RoadmapVersionConflict) as conflict:
        await versions.create_draft(db, 1, goal_id=goal.id, diagnostic_run_id=None)
    assert conflict.value.code == "DRAFT_HAS_EDITS"
    provider.assert_not_awaited()
    assert (await versions.get_draft(db, 1, existing["id"]))["status"] == "draft"


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [None, "unknown_id", "forged_status"])
async def test_model_may_only_add_scoped_optional_practice_and_never_assign_evidence(db, monkeypatch, invalid):
    goal = Goal(id=51, user_id=1, title="城市规划", description="准备社区听证会模拟展示")
    db.add(goal)
    await db.commit()
    seen = []

    async def reply(messages, **kwargs):
        seen.append((str(messages), db.in_transaction()))
        practice = {"after_key": "custom-learning", "title": "可达性演示", "why": "对照两种方案",
                    "exercise": "绘制两条步行路径，列出关键假设并比较步行时间"}
        if invalid == "unknown_id":
            practice["after_key"] = "other-user-node"
        if invalid == "forged_status":
            practice["status"] = "mastered"
        return json.dumps({"summary": "用展示检验可达性", "practice": [practice]})

    provider = SimpleNamespace(chat=reply, aclose=AsyncMock())
    monkeypatch.setattr(versions.AIProviderFactory, "create_provider", AsyncMock(return_value=provider))
    pending = await versions.create_draft(db, 1, goal_id=51, diagnostic_run_id=None, use_ai_summary=True)
    assert len(seen) == 1 and not seen[0][1] and "社区听证会" in seen[0][0]
    provider.aclose.assert_awaited_once()
    extras = [n for n in nodes(pending["route"]) if n["title"] == "可达性演示"]
    if invalid:
        assert not extras and pending["route"]["summary"]["mastered"] == 0
    else:
        assert len(extras) == 1 and not extras[0]["required"] and not extras[0]["evidence"]
        assert extras[0]["suggested_prerequisites"] == ["custom-learning"]
        await confirm(db, pending)
        fresh = await draft(db, await db.get(Goal, 51))
        assert extras[0]["key"] in versions.node_keys(fresh["route"])


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['fresh', 'forged', 'changed_goal', 'changed_sources'])
async def test_unbound_course_can_be_authored_in_one_draft_request(db, monkeypatch, case):
    from fastapi import FastAPI, Depends
    from httpx import ASGITransport, AsyncClient
    from app.routers import learning_roadmaps as routes

    goal = Goal(id=81, user_id=1, title='野外录音', description='三天后录一场户外音乐会')
    db.add(goal)
    await db.flush()
    run = await diagnosis.start_diagnostic(db, 1, 81)
    await diagnosis.complete_diagnostic(db, 1, run['id'])
    await db.commit()
    sessions = async_sessionmaker(db.bind, expire_on_commit=False)
    app = FastAPI()
    app.include_router(routes.router)

    async def auth(db=Depends(routes.get_db)):
        return await db.get(User, 1)

    app.dependency_overrides[routes.get_current_user] = auth
    app.dependency_overrides[routes.get_db] = lambda: db
    seen = []

    async def reply(messages, **kwargs):
        seen.append((str(messages), db.in_transaction(), provider.max_output_tokens))
        if case.startswith('changed'):
            async with sessions.begin() as other:
                current = await other.get(Goal, 81)
                if case == 'changed_goal':
                    current.sync_version += 1
                    current.title = '演播室录音'
                else:
                    book = Material(user_id=1, title='现场录音手册', content=TEXT)
                    other.add(book)
                    await other.flush()
                    other.add(Chapter(material_id=book.id, title='录音电平', order_index=1))
                    current.material_id = book.id
        node = dict(title='为峰值留余量', why='演出可能突然变响', exercise='录两段不同音量的彩排，回放检查是否削波')
        if case == 'forged':
            node['concept_ids'] = [101]
        return json.dumps(dict(summary='先排查失真再布置声场', stages=[dict(
            title='现场试录', objective='布置录音设备并检查电平', exit_criteria='回放无削波且人声清楚',
            nodes=[node, dict(title='比较收音位置', why='场地反射影响清晰度', exercise='同一段试录更换两个机位并比较人声清晰度')])]))

    provider = SimpleNamespace(chat=reply, max_output_tokens=1240, aclose=AsyncMock())
    monkeypatch.setattr(versions.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        response = await client.post('/drafts', json={'goal_id': 81, 'diagnostic_run_id': run['id']})
    assert len(seen) == 1 and '音乐会' in seen[0][0] and seen[0][1:] == (False, 1240)
    provider.aclose.assert_awaited_once()
    if case.startswith('changed'):
        assert response.status_code == 409 and not await db.scalar(select(LearningRoadmapVersion.id))
        return
    assert response.is_success, response.text
    pending = response.json()
    items = nodes(pending['route'])
    assert all(not n['concept_ids'] and n['status'] == 'needs_diagnosis' for n in items)
    if case == 'forged':
        assert not any(n['title'] == '为峰值留余量' for n in items)
        return
    assert [n['title'] for n in items] == ['为峰值留余量', '比较收音位置']
    assert pending['route']['summary']['next_node_key'] == items[0]['key']
    assert not await versions.active_route(db, 1, 81)
    await confirm(db, pending)
    view = await versions.current_view(db, 1, goal_id=81)
    assert versions.node_keys(view) == [n['key'] for n in items]
    fresh = await diagnosis.start_diagnostic(db, 1, 81)
    assert (await diagnosis.next_question(db, 1, fresh['id']))['node_key'] == items[0]['key']


@pytest.mark.asyncio
async def test_scheduling_preserves_chapter_identity_and_stops_when_source_changes(db):
    from app.services.adaptive_schedule_service import AdaptivePlanConflict, build_adaptive_plan, confirm_adaptive_plan

    book = Material(id=1, user_id=1, title="索引教材", content=TEXT)
    goal = Goal(id=5, user_id=1, material_id=1, title="做索引优化项目")
    db.add_all([book, goal, Chapter(id=17, material_id=1, title="B树", order_index=1)])
    await db.flush()
    await confirm(db, await draft(db, goal))
    preview = await build_adaptive_plan(db, 1, 5, days=7)
    change = preview["changes"]["create_tasks"][0]
    assert change["chapter_id"] == 17 and "项目" in change["assessment_criteria"]
    await confirm_adaptive_plan(db, 1, 5, from_date=date.fromisoformat(preview["from"]), days=7,
                                preview_hash=preview["preview_hash"], auto_shift_unlocked=False)
    assert (await db.scalar(select(Task).where(Task.goal_id == 5))).chapter_id == 17
    book.content = "全新版本"
    await db.flush()
    with pytest.raises(AdaptivePlanConflict) as exc:
        await build_adaptive_plan(db, 1, 5, days=7)
    assert exc.value.code == "SOURCE_CHANGED"
