import json
from pathlib import Path

import pytest

from scripts import evaluate_memory_acceptance as acceptance


def test_every_question_uses_serial_ABC_and_only_deepseek_has_three_repeats():
    cases = [{"id": f"case:{index}"} for index in range(56)]
    jobs = acceptance.answer_schedule(cases)
    assert len(jobs) == 672 and len(set(jobs)) == 672
    assert sum(job[0] == acceptance.DS for job in jobs) == 504
    for offset in range(0, len(jobs), 3):
        triplet = jobs[offset:offset+3]
        assert [job[3] for job in triplet] == ["A", "B", "C"]
        assert len({job[:3] for job in triplet}) == 1
    assert {job[1] for job in jobs if job[0] == acceptance.DS} == {0,1,2}
    assert {job[1] for job in jobs if job[0] == acceptance.GPT} == {0}


@pytest.mark.asyncio
async def test_answer_never_receives_hidden_oracle_and_records_exact_visible_context(monkeypatch):
    async def stream(client, model, messages, **kwargs):
        assert "SECRET_ORACLE" not in json.dumps(messages)
        return {"ok": True, "raw": json.dumps({
            "answer": "记得", "source_ids": ["memory:1"],
            "limitations": [], "needs_more_evidence": False}),
            "end_to_end_ttft_ms": 100, "request_ttft_ms": 90}
    monkeypatch.setattr(acceptance.m0, "stream_call", stream)
    context = {"rendered": "可见记录", "available_source_ids": ["memory:1"], "assembly_ms": 10}
    row = await acceptance.generate_answer(None, acceptance.DS,
        {"id":"recent:0", "family":"recent", "question":"问题", "oracle":"SECRET_ORACLE"},
        "C", 0, context, 0)
    assert row["citation_ids_valid"] is True and row["evaluated_context"] is context


@pytest.mark.asyncio
async def test_failed_verification_gate_blocks_paid_phase(tmp_path):
    marker = tmp_path / "failed.exit"
    marker.write_text("1")
    with pytest.raises(ValueError, match="no_paid_calls_started"):
        await acceptance.wait_for_validation([marker])


def complete_report():
    cases = [{"id": f"case:{index}"} for index in range(56)]
    summaries = {}
    for arm in ("A","B","C"):
        families = {name: {"hits": 4, "expected": 4} for name in (
            "recent","warm","cold","cold_detail","counter","correction","source_edited",
            "source_deleted","scope_mismatch","missing_evidence","confirmed_preference",
            "cross_conversation","buried_fact")}
        for name in ("cross_conversation", "buried_fact"):
            families[name]["hits"] = 4 if arm == "C" else 0
        families["chitchat"] = {"mean_context_estimated_tokens": 0 if arm=="C" else 2808}
        summaries[arm] = {"by_family": families, "checks_passed":168, "checks_total":168}
    rows = [{"model": model, "repetition": rep, "case_id": case_id, "arm": arm,
             "ok": True, "correct": True, "end_to_end_ttft_ms":
                 ({"A":1000,"B":1100,"C":1299}[arm] if model==acceptance.DS else 999999)}
            for model,rep,case_id,arm in acceptance.answer_schedule(cases)]
    return {"offline":{"cases":cases,"context_summary":summaries},
            "planned_answers":len(rows), "answers":rows}


def test_thresholds_use_deepseek_only_and_do_not_treat_missing_or_duplicate_rows_as_complete():
    report = complete_report()
    result = acceptance.acceptance_metrics(report)
    assert result["engineering_thresholds_met"] is True
    assert result["C_minus_A_p50_ms"] == 299
    for row in report["answers"]:
        if row["model"] == acceptance.DS and row["arm"] == "C":
            row["end_to_end_ttft_ms"] = 1301
    assert acceptance.acceptance_metrics(report)["checks"]["deepseek_p50_increase_at_most_300ms"] is False
    report = complete_report()
    report["answers"][0]["correct"] = None
    assert acceptance.acceptance_metrics(report)["checks"]["all_measurements_scored"] is False
    report = complete_report()
    report["answers"][-1] = dict(report["answers"][-2])
    assert acceptance.acceptance_metrics(report)["checks"]["all_measurements_scored"] is False
