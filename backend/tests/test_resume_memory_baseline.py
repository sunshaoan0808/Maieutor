"""Recovery must retain missing measurements and grade the context actually shown."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from scripts import resume_memory_baseline as recovery


def case():
    return {"id": "recent:0", "question": "问", "oracle": "事实",
            "arms": {"A": {"rendered": "旧上下文", "available_source_ids": ["memory:1"]}}}


def row():
    return {"case_id": "recent:0", "model": recovery.DS, "arm": "A", "repetition": 0,
            "ok": True, "output": {"answer": "答"}, "citation_ids_valid": True,
            "correct": None, "judge": {"ok": False, "error_type": "TimeoutError"}}


class Client:
    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


def test_retry_jobs_covers_all_missing_and_final_continuations():
    c = case()
    rows = [row(), {**row(), "case_id": "cross_conversation:0", "correct": True},
            {**row(), "model": recovery.GPT, "output": None}]
    d = {"cases": [c], "live": {"answers": rows}}
    final = {"cases": [{**c, "id": "cross_conversation:0"}]}
    jobs = recovery.retry_jobs(d, final)
    assert [j[2] for j in jobs] == ["judge", "answer", "answer"]
    assert jobs[1][1] is final["cases"][0]
    jobs[0][0]["judge"]["ok"] = True
    assert not rows[0]["judge"]["ok"]


@pytest.mark.asyncio
async def test_regrade_every_archive_preserves_gpt_and_uses_original_context(monkeypatch, tmp_path):
    c = case()
    selected = row()
    archive = row()
    archive["evaluated_context"] = {"rendered": "实际展示", "available_source_ids": []}
    missing = {**row(), "ok": False}
    missing.pop("output")
    d = {"cases": [c], "live": {"answers": [selected, missing]},
         "primary_attempt": {"cases": [c], "live": {"answers": [archive]}},
         "recovery_11_10": {"success": False, "attempts": []}}
    seen = []

    async def grade(client, model, r, current_case, context):
        seen.append((model, context["rendered"]))
        return {"ok": True, "model": model, "output": {
            "grounded": True, "task_satisfied": True, "limitations_preserved": True, "reason": "依据"}}

    monkeypatch.setattr(recovery, "AsyncOpenAI", Client)
    monkeypatch.setattr(recovery, "grade", grade)
    monkeypatch.setattr(recovery.m0, "live_summary", lambda answers: {})
    config = SimpleNamespace(base_url="unused", api_key="unused")
    await recovery.regrade_all(d, config, tmp_path / "out.json")
    assert seen == [(recovery.DS, "旧上下文"), (recovery.DS, "实际展示")]
    for r in (selected, archive):
        assert r["correct"] is True
        assert r["judge_reference_gpt"]["error_type"] == "TimeoutError"
    assert missing["correct"] is None
    await recovery.regrade_all(d, config, tmp_path / "out.json")
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_serial_failure_still_attempts_all_jobs_and_never_substitutes_model(monkeypatch, tmp_path):
    c = case()
    rows = [{**row(), "model": recovery.GPT, "output": None}, row()]
    d = {"cases": [c], "live": {"answers": deepcopy(rows)}}
    calls = []

    async def answer(client, model, judge, *args, **kwargs):
        calls.append(model)
        return {**rows[0], "ok": False, "error_type": "TimeoutError"}

    async def grade(*args):
        return {"ok": False, "error_type": "TimeoutError", "model": recovery.GPT}

    monkeypatch.setattr(recovery, "AsyncOpenAI", Client)
    monkeypatch.setattr(recovery.m0, "live_answer", answer)
    monkeypatch.setattr(recovery, "grade", grade)
    await recovery.serial_retry(d, {"cases": []},
        SimpleNamespace(base_url="unused", api_key="unused"), tmp_path / "out.json")
    assert len(d["recovery_11_10"]["attempts"]) == 2
    assert d["recovery_11_10"]["success"] is False
    assert calls == [recovery.GPT]
    assert d["live"]["judge_model"] == recovery.DS
    with pytest.raises(ValueError, match="already_recorded"):
        await recovery.serial_retry(d, {"cases": []}, None, tmp_path / "out.json")
