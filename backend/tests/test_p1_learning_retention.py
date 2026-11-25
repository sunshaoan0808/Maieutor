"""Exercise successive wrong, corrected, held-out, and relapsed answers over simulated days."""
from __future__ import annotations

import pytest

from app.models.question import Question
from app.services.learning_session_context import build_learning_session_context
from test_first_party_outcome_loop import (  # noqa: F401
    BASE, clock, configure_policy, finish_remediation, isolated_database_url,
    migrated_database, migrated_database_url, objective_facts, seed_bank, site,
    submission,
)


BANKS = {
    "python": ("Python 异常", "对象支持 int()，但字符串内容不是整数时的异常？", "ValueError", "TypeError", (
        "int('3.5') 不能解析为整数时的异常？", "int('') 触发哪类异常？",
        "int('12x') 报什么异常？", "int('11', 2) 可以执行，但 int('12', 2) 报什么异常？",
    ), "int('七') 使用默认十进制时抛什么异常？"),
    "rag": ("RAG 精确召回", "哪种方法应优先匹配工单里的完整编号？", "BM25", "dense", (
        "只按索引词项找票据 ID INV-173，应优先用哪种排序方法？", "产品 GT-2 和 GT-20 有相同语义时，哪种词项方法适合辨别编号？",
        "检索命令行选项 --abc 时，为减少仅语义相似的结果应加入哪种方法？", "文本语料中按稀有标识符 z3az 的词频做召回，优先选哪种方法？",
    ), "找日志里的 UUID 标记，词项优先；用哪种经典稀疏排序算法？"),
    "english": ("英语助动词", "___ it snow here in April? 句首用 Do 还是 Does？", "does", "do", (
        "___ your sister play tennis?", "___ the red train stop here?",
        "___ it usually rain in May?", "___ a penguin fly?",
    ), "___ this engine run on diesel?"),
    "sql": ("SQL 聚合条件", "SQL 中筛选分组后的聚合结果，用 WHERE 还是 HAVING？", "HAVING", "WHERE", (
        "只保留 COUNT(*) > 3 的已聚合分组，用哪个子句？", "按商品聚合后，筛选 SUM(amount) > 100 的子句叫什么？",
        "根据 AVG(score) 过滤 GROUP BY 结果，用哪个子句？", "按地区分组，只保留 MIN(price) > 8 的地区，要用什么子句？",
    ), "每周订单聚合完毕后，只返回 MAX(total) 大于 500 的月份，用哪个子句？"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("subject", list(BANKS))
async def test_verified_recovery_resets_streak_and_relapse_starts_a_new_cycle(site, clock, subject):
    title, initial, correct, wrong, followups, held_out = BANKS[subject]
    bank = await seed_bank(site, title=title)
    async with site.sessions.begin() as db:
        primary = await db.get(Question, bank.initial_id)
        first_variant = await db.get(Question, bank.alternate_id)
        primary.content = initial
        primary.options = [f"A. {wrong}", f"B. {correct}"]
        first_variant.content, first_variant.answer = followups[0], correct
        db.add_all([Question(user_id=1, chapter_id=bank.chapter_id, question_type="fill_blank",
                             content=question, answer=correct) for question in followups[1:]])
    await configure_policy(site, bank)
    initial_view = (await site.questions(bank))[bank.initial_id]
    original_payload = submission(initial_view)
    seen_evaluations, seen_retests = set(), set()

    async def adjustment():
        async with site.sessions() as db:
            context = await build_learning_session_context(db, 1, goal_id=bank.goal_id,
                                                           task_id=bank.task_id, now=clock.now())
        return context["teaching_adjustment"]

    async def cycle(variant, answer, expected_status, expected_method, streak, payload=None):
        attempt = await site.submit(bank, payload or submission(initial_view))
        assert attempt.status_code == 200, attempt.text
        row = attempt.json()
        assert row["score"] == 0 and row["assessment_status"] == "objective_verified"
        evaluation_id = row["evaluation_id"]
        assert evaluation_id not in seen_evaluations, "new attempt returned an earlier learning cycle"
        seen_evaluations.add(evaluation_id)
        duplicate = await site.submit(bank, submission(initial_view))
        assert duplicate.status_code == 200 and duplicate.json()["evaluation_id"] == evaluation_id
        plan = await site.remediate(evaluation_id)
        retest = plan["retest"]
        assert retest["question_id"] not in seen_retests and retest["question_text"] == variant
        seen_retests.add(retest["question_id"])
        url = f"{BASE}/retests/{retest['id']}/answer"
        answer_payload = {"answer_text": answer, "without_hints": True}
        assert (await site.request("POST", url, json=answer_payload)).status_code == 409
        await finish_remediation(site, plan)
        assert (await site.request("POST", url, json=answer_payload)).status_code == 409
        clock.advance(4)
        response = await site.request("POST", url, json=answer_payload)
        assert response.status_code == 200, response.text
        assert response.json()["status"] == expected_status
        strategy = await adjustment()
        assert strategy["method"] == expected_method
        assert strategy["failures_since_verified_pass"] == streak
        assert strategy["root_cause"] == "unknown" and not strategy["skill_mastery_verified"]

    await cycle(followups[0], wrong, "failed", "contrastive_examples", 1, payload=original_payload)
    await cycle(followups[1], wrong, "failed", "prerequisite_probe", 2)
    await cycle(followups[2], correct, "passed", "spaced_transfer", 0)

    clock.advance(7)
    async with site.sessions.begin() as db:
        fresh = Question(user_id=1, chapter_id=bank.chapter_id, question_type="fill_blank",
                         content=held_out, answer=correct)
        db.add(fresh)
        await db.flush()
        held_out_id = fresh.id
    held_out_view = (await site.questions(bank))[held_out_id]
    assert "answer" not in held_out_view and held_out_view["question_text"] == held_out
    retained = await site.submit(bank, submission(held_out_view, answer=correct))
    assert retained.status_code == 200 and retained.json()["score"] == 100
    assert (await adjustment())["method"] == "spaced_transfer"

    # An exact retry stays idempotent; a new UUID can report a genuine relapse
    # with the same original answer after verified recovery.
    replay = await site.submit(bank, original_payload)
    assert replay.status_code == 200 and replay.json()["evaluation_id"] in seen_evaluations
    await cycle(followups[3], wrong, "failed", "contrastive_examples", 1)
    evidence, state = await objective_facts(site, bank)
    assert len(evidence) == state.attempt_count == 9 and state.correct_count == 2
    assert (await adjustment())["independent_failures"] == 3
