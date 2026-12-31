"""PC-14: use the actual outcome, handoff, today and resume services together."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_external_connector_migration import isolated_database_url, migrated_database, migrated_database_url  # noqa: F401
from test_first_party_outcome_loop import site, bank, clock  # noqa: F401
from test_g1_c03_c05_time_intent import _prepare_ready_retest

from app.models.material import Chapter
from app.models.outcome import OutcomeRetest
from app.models.session import StudySession
from app.routers import chat
from app.services.handoff_refinement import apply_chat_instruction, prepare_handoff
from app.services.learning_focus_service import resolve_learning_focus
from app.services.learning_intent import parse_turn_constraints
from app.services.learning_session_context import build_learning_session_context
from app.services.today_primary_action_service import resolve_today_primary_action
from app.services.transfer_verification_service import record_transfer_exposure
from app.utils.utc import utc_now_db


@pytest.mark.asyncio
async def test_bound_chapter_over_due_retest_is_visible_but_neither_is_consumed(site, bank, clock, monkeypatch):
    rid, now = await _prepare_ready_retest(site, bank, clock)
    async with site.sessions.begin() as db:
        chapter = Chapter(material_id=bank.material_id, title="第三章 文件管理", order_index=3,
                          content="以只读方式打开文本文件，按行读取并记录行号。")
        db.add(chapter)
        await db.flush()
        cid = chapter.id
        checkpoint = await prepare_handoff(db, 1, goal_id=bank.goal_id, now=now)
        assert (await apply_chat_instruction(db, 1, checkpoint, "下次先学第三章", timezone="UTC", now=now))["applied"]
        due = (await db.get(OutcomeRetest, rid)).due_date
    async with site.sessions() as db:
        today = await resolve_learning_focus(db, 1, now=now)
        ui = await resolve_today_primary_action(db, 1, now=now)
        resume = await build_learning_session_context(db, 1, topic="接着学", now=now)
        assert today["primary_focus"]["chapter_id"] == resume["recommended_next_step"]["chapter_id"] == cid
        assert today["primary_focus"]["route"] == resume["action_route"]
        assert ui["primary_action"]["route"] == resume["action_route"]
        assert ui["primary_action"]["meta"]["chapter_id"] == cid
        assert today["counts"]["due_retests"] == 1 and resume["retest"] is None
        assert "int([])" not in str(today) + str(resume) and "TypeError" not in str(today) + str(resume)
        again = await resolve_learning_focus(db, 1, now=now, action_only=True)
        assert again["active_directives"] and again["primary_focus"]["chapter_id"] == cid
        retest = await db.get(OutcomeRetest, rid)
        assert retest.status == "scheduled" and retest.due_date == due
        await record_transfer_exposure(db, 1, goal_id=bank.goal_id, task_id=bank.task_id, source="retest",
            question_id=retest.question_id, revision=retest.source_ref["revision"], retest_id=rid,
            observed_at=now, dedupe_key="prompt:formal-test")
        await db.commit()
    async with site.sessions() as db:
        taking = await build_learning_session_context(db, 1, topic="接着学", now=now)
        assert taking["recommended_next_step"] == {"kind": "take_retest", "retest_id": rid}
        assert taking["teaching_move"]["move"] == "independent_check" and "TypeError" not in str(taking)
        for text in ('别考我，直接给我答案', '只给一点提示', '先讲解，再给一道本章单选题'):
            bound = await build_learning_session_context(db, 1, task_id=bank.task_id, topic=text, now=now,
                                                         chat_constraints=parse_turn_constraints(text))
            assert bound['recommended_next_step'] == taking['recommended_next_step']
            assert bound['action_route'] == taking['action_route'] and 'TypeError' not in str(bound)
        restored = await build_learning_session_context(db, 1, task_id=bank.task_id, topic=text,
            now=now + timedelta(hours=3), chat_constraints=parse_turn_constraints(text))
        assert restored['recommended_next_step']['kind'] != 'take_retest'
        later = await resolve_today_primary_action(db, 1, now=now + timedelta(hours=3))
        assert later["primary_action"]["meta"]["chapter_id"] == cid

    async with site.sessions.begin() as db:
        session = StudySession(user_id=1, task_id=bank.task_id, started_at=utc_now_db(), last_active_at=utc_now_db())
        db.add(session)
        await db.flush()
        session_id = session.id
    monkeypatch.setattr('app.services.learning_session_context.utc_now_db', clock.now)
    provider = AsyncMock(side_effect=AssertionError('a live check cannot send a lesson to the model'))
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', provider)
    async with site.sessions() as db:
        response = await chat.chat_send_sync(chat.ChatRequest(message='别考我，直接给我答案', study_session_id=session_id),
                                             db, SimpleNamespace(id=1))
        assert taking['action_route'] in response.reply and 'TypeError' not in response.reply
        provider.assert_not_awaited()
