"""Owned, durable Coach artifacts: native arguments and direct candidates share one slot."""
import asyncio
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.config import settings
from app.database import Base, _configure_sqlite_connection
from app.models.chat import ChatConversation, ChatMessage
from app.models.chat_ui_block import ChatUIBlock
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.user import User
from app.services.chat_mindmaps import create_coach_mindmap
from app.services.chat_question_sets import (
    SubmitQuestionSetRequest, blocks_for_messages, coach_question_block_id, create_coach_question_set,
    create_submittable_question_set, submit_question_set_answers,
)
from app.services.chat_skill_registry import BUILTIN_CHAT_SKILLS, resolve_chat_skill
from app.services.classroom_interleaving_service import ReservedQuestions
from app.services.prompt_assembler import PromptAssembler
from app.services.teaching_policy_service import build_scoped_teaching_policy, resolve_policy_tool_modules
from app.services.tool_registry import COACH_READ_TOOLS, coach_tools_for_skill, presentation_argument_refinement


@pytest_asyncio.fixture
async def sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "CHAT_QUESTION_SETS_ENABLED", True)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'presentation.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory.begin() as db:
            db.add_all(User(id=i, username=f"owner{i}", email=f"u{i}@test.invalid", hashed_password="x")
                       for i in (1, 2))
            await db.flush()
            db.add(ChatConversation(id=7, user_id=1, title="随堂练习"))
            db.add(Material(id=8, user_id=2, title="其他账号", file_type="md"))
            await db.flush()
            db.add(Chapter(id=9, material_id=8, title="他人章节", order_index=0))
            db.add_all(ChatMessage(id=i, conversation_id=7, role="assistant", turn_id=f"t{i}", content="")
                       for i in (1, 2))
        yield factory
    finally:
        await engine.dispose()


def test_quiz_expands_only_builtin_capability_and_scoped_prompt(monkeypatch):
    monkeypatch.setattr(settings, "CHAT_QUESTION_SETS_ENABLED", True)
    quiz = resolve_chat_skill(None, "/quiz 请出一道单选题")
    tools = coach_tools_for_skill(quiz)
    readonly = {k for k, spec in COACH_READ_TOOLS.items() if spec.kind == "read" and spec.risk_level == "read_only"}
    assert tools.keys() == readonly | {"present_question_set"}
    assert coach_tools_for_skill({**quiz, "source": "custom"}).keys() == readonly
    assert coach_tools_for_skill(BUILTIN_CHAT_SKILLS["review"]).keys() == readonly
    assert "mindmap" not in BUILTIN_CHAT_SKILLS
    assert "present_question_set" in quiz["instructions"]
    modules = resolve_policy_tool_modules(tools)
    prompt = PromptAssembler().assemble(teaching_move="active_recall", enabled_tools=modules).system_prompt
    assert "present_question_set" in prompt and "single_choice" in prompt and "present_mindmap" not in prompt
    for move in ("independent_check", "independent_evidence_check", "pause", "answer_directly"):
        assert "present_question_set" not in build_scoped_teaching_policy(move, enabled_tools=tools)
    monkeypatch.setattr(settings, "CHAT_QUESTION_SETS_ENABLED", False)
    assert coach_tools_for_skill(quiz).keys() == readonly
    assert not {"present_question_set", "present_mindmap"}.intersection(coach_tools_for_skill(None))


@pytest.mark.asyncio
async def test_missing_format_requires_trusted_target_and_rewrite_preserves_answer(sessions):
    tool = COACH_READ_TOOLS["present_question_set"]
    args = tool.validate({"questions": [{"text": "下列哪个数是质数？", "options": ["4", "5", "6"]}]}, user_id=1)
    assert "format" not in args["questions"][0]
    ambiguous = await create_coach_question_set(1, 7, "t1", args, sessionmaker=sessions)
    assert ambiguous["status"] == "needs_refinement" and "questions[0].format" in ambiguous["message"]
    saved = await create_coach_question_set(1, 7, "t1", args, sessionmaker=sessions,
                                            expected_format="single_choice", expected_count=1)
    assert saved["status"] == "presented" and UUID(saved["block_id"]) == coach_question_block_id(1, 7, "t1")
    async with sessions() as db:
        request = SubmitQuestionSetRequest(conversation_id=7, message_id=1, block_id=saved["block_id"], version=2,
            items=[{"question_id": 1, "answer_text": "B. 5", "attempt_id": "original", "hint_exposure": "none"}])
        result = await submit_question_set_answers(db, 1, request)
        receipt, = result["results"]
        assert receipt["binding_kind"] == "free_ai" and receipt["hint_exposure"] == "unknown"
        assert not receipt["l2_credited"] and not receipt["schedule_updated"]
    rewrite = {"title": "换标题", "questions": [{"text": "以下哪个数是质数？"}, {"text": "再来一题？"}]}
    assert await create_coach_question_set(1, 7, "t1", rewrite, sessionmaker=sessions) == saved
    conflict = await create_coach_question_set(1, 7, "t1", rewrite, sessionmaker=sessions, expected_count=2)
    assert conflict["status"] == "conflict"
    async with sessions() as db:
        block, = (await blocks_for_messages(db, 1, 7, [1], with_practice=True))[1]
        question, = block["questions"]
        assert block["action"] == "submit_inline" and question["format"] == "single_choice"
        assert question["options"] == ["4", "5", "6"] and question["text"] == "下列哪个数是质数？"
        assert block["saved_practice"][0]["answer"] == "B. 5" and "binding" not in question
        assert (await submit_question_set_answers(db, 1, request))["results"][0]["idempotent_replay"]
        assert await db.scalar(select(func.count()).where(LearningEvent.event_type == "practice.answered")) == 1


@pytest.mark.asyncio
async def test_bad_questions_reject_whole_batch_and_locate_the_bad_field(sessions, monkeypatch):
    tool = COACH_READ_TOOLS["present_question_set"]
    good = {"text": "哪个数是质数？", "format": "single_choice", "options": ["4", "5"]}
    for fields, target, path in [
        ({"options": ["4", ""]}, None, "options[1]"),
        ({"options": ["4", " 4 "]}, None, "options[1]"),
        ({"options": ["A. 4", "B、4"]}, None, "options[1]"),
        ({"options": ["4", "B. "]}, None, "options[1]"),
        ({"options": ["4", "x" * 241]}, None, "options[1]"),
        ({"options": ["4"]}, None, "options"),
        ({"format": "free_text"}, None, "options"),
        ({"format": "free_text"}, "single_choice", "format"),
        ({"format": "boolean", "options": ["正确"]}, None, "options"),
        ({"format": "boolean"}, "single_choice", "format"),
        ({"text": " "}, None, "text"),
    ]:
        args = tool.validate({"questions": [good, {**good, **fields}]}, user_id=1)
        failure = await create_coach_question_set(1, 7, "t1", args, sessionmaker=sessions, expected_format=target)
        assert failure["status"] == "needs_refinement" and failure["error"]
        assert f"questions[1].{path}" in failure["message"]
    for fields, reason in [({}, "重复"), ({"format": "boolean"}, "判断题"), ({"text": "质数？答案：B"}, "答案")]:
        args = tool.validate({"questions": [good, {**good, **fields}]}, user_id=1)
        failure = await create_coach_question_set(1, 7, "t1", args, sessionmaker=sessions)
        assert failure["status"] == "needs_refinement" and reason in failure["message"]
    for payload in [
        {"questions": []}, {"questions": [good] * 6}, {"questions": [{"text": "x" * 1201}]},
        {"questions": [{**good, "format": "multi"}]}, {"questions": [{**good, "options": ["4", None]}]},
        {"questions": [{**good, "binding": {"kind": "formal_outcome", "hint_exposure": "none"}}]},
    ]:
        with pytest.raises(ValidationError) as err:
            tool.validate(payload, user_id=1)
        invalid = await create_coach_question_set(1, 7, "t1", payload, sessionmaker=sessions)
        assert invalid == presentation_argument_refinement(tool.name, err.value)
        assert invalid["status"] == "needs_refinement" and "formal_outcome" not in invalid["message"]
    count = await create_coach_question_set(1, 7, "t1", {"questions": [good]}, sessionmaker=sessions, expected_count=2)
    assert count["status"] == "needs_refinement" and "2" in count["message"]
    monkeypatch.setattr("app.services.classroom_interleaving_service.reserved_question_content",
                        AsyncMock(return_value=ReservedQuestions(set(), set(), set(), [good["text"]])))
    reserved = await create_coach_question_set(1, 7, "t1", {"questions": [good]}, sessionmaker=sessions)
    assert reserved["error"] == "reserved_question" and good["text"] not in reserved["message"]
    async with sessions() as db:
        assert not await db.scalar(select(ChatUIBlock))
        assert not await db.scalar(select(LearningEvent))


@pytest.mark.asyncio
async def test_concurrent_candidates_and_local_bank_share_the_first_committed_snapshot(sessions):
    async def tool(turn, title):
        return await create_coach_question_set(1, 7, turn, {"title": title, "questions": [{"text": title}]},
                                               sessionmaker=sessions)

    async def bank(turn, message_id):
        async with sessions.begin() as db:
            return await create_submittable_question_set(db, 1, 7, title="题库", source_message_id=message_id,
                block_id=coach_question_block_id(1, 7, turn),
                questions=[{"id": 23, "text": "原题", "binding": {"kind": "summary_cited"}}])

    first, retry = await asyncio.gather(tool("t1", "下列哪项？"), tool("t1", "以下哪项？"))
    assert first == retry and first["status"] == "presented"
    replay = await bank("t1", 1)
    assert replay["block"]["questions"][0]["text"] == first["title"]
    original = await bank("t2", 2)
    result = await tool("t2", "不要替换题库")
    assert result["title"] == "题库" and result["block_id"] == original["block_id"] != first["block_id"]
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ChatUIBlock)) == 2


@pytest.mark.asyncio
async def test_map_slot_validates_pruned_depth_and_harvests_only_once(sessions, monkeypatch):
    harvest = AsyncMock(return_value={"edges_added": 3})
    monkeypatch.setattr("app.services.mindmap_graph_service.harvest_mindmap_to_concept_graph", harvest)

    async def draw(title, leaf="两个正因数"):
        values = {"title": title, "chapter_id": 9, "branches": [{"label": "质数", "children": [
            {"label": "判定条件", "children": [{"label": leaf, "image_url": "/api/materials/8/file"}]},
        ]}]}
        return await create_coach_mindmap(1, 7, "t1", values, sessionmaker=sessions)

    assert "children[0].label" in (await draw("数论", " "))["message"]
    assert (await draw("数论", "实验2-1"))["error"] == "mindmap_too_shallow"
    first, retry = await asyncio.gather(draw("数论"), draw("数论导图"))
    assert first == retry == await draw("完全不同的标题")
    assert first["status"] == "presented" and first["graph_edges_added"] == 3 and first["image_count"] == 0
    harvest.assert_awaited_once()
    assert harvest.await_args.kwargs["chapter_id"] is None
    card = await create_coach_question_set(1, 7, "t1", {"questions": [{"text": "解释质数"}]}, sessionmaker=sessions)
    assert card["block_id"] != first["block_id"]
    for create in (create_coach_question_set, create_coach_mindmap):
        with pytest.raises(ValueError, match="conversation"):
            await create(2, 7, "t1", {}, sessionmaker=sessions)
    async with sessions() as db:
        blocks = (await blocks_for_messages(db, 1, 7, [1]))[1]
        assert len(blocks) == 2
        block, = [b for b in blocks if b["kind"] == "mindmap"]
        assert block["kind"] == "mindmap" and block["title"] == first["title"] and "graph_edges_added" not in block
        monkeypatch.setattr(settings, "CHAT_QUESTION_SETS_ENABLED", False)
        assert not await blocks_for_messages(db, 1, 7, [1])
    for create in (create_coach_question_set, create_coach_mindmap):
        assert (await create(1, 7, "t1", {}, sessionmaker=sessions))["status"] == "disabled"
