"""M0 fixture, streamed timing, grading and credential boundary regressions."""
import asyncio
from argparse import Namespace
from dataclasses import dataclass
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from scripts import evaluate_memory_architecture as architecture
from scripts import memory_baseline_eval as m0


class FakeStream:
    def __init__(self, events):
        self.events = events
        self.closed = False

    def __aiter__(self):
        return self.iterate()

    async def iterate(self):
        for event in self.events:
            await asyncio.sleep(0)
            yield event

    async def close(self):
        self.closed = True


def event(text=None, usage=None):
    return SimpleNamespace(usage=usage, choices=[] if usage else [
        SimpleNamespace(delta=SimpleNamespace(content=text))])


def client_for(stream):
    async def create(**kwargs):
        assert kwargs["stream"] and kwargs["stream_options"]["include_usage"]
        return stream
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


@pytest.mark.asyncio
async def test_stream_ignores_role_empty_and_usage_only_chunks():
    stream = FakeStream([event(), event(""), event("答案"), event(usage={
        "prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12})])
    clock = iter([10.0, 10.5, 11.0])
    with patch.object(m0, "perf_counter", side_effect=lambda: next(clock)):
        row = await m0.stream_call(client_for(stream), "answer-model", [], started_at=9.0)
    assert row["ok"] and row["raw"] == "答案" and stream.closed
    assert row["request_ttft_ms"] == 500
    assert row["end_to_end_ttft_ms"] == 1500
    assert row["tokens"]["total_tokens"] == 12
    assert row["cost"]["amount"] is None


@pytest.mark.asyncio
async def test_stream_failure_never_serializes_exception_or_request():
    async def fail(**kwargs):
        raise RuntimeError("secret-key https://secret.invalid provider response body")
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fail)))
    row = await m0.stream_call(client, "answer-model", [])
    assert not row["ok"] and row["error_type"] == "RuntimeError"
    assert "secret" not in json.dumps(row)


@pytest.mark.asyncio
async def test_empty_content_is_failure():
    row = await m0.stream_call(client_for(FakeStream([event(), event("")])), "model", [])
    assert not row["ok"] and row["request_ttft_ms"] is None


def test_config_is_environment_only_and_repr_hides_credentials(monkeypatch):
    monkeypatch.setenv("EVAL_BASE_URL", "https://private.invalid")
    monkeypatch.setenv("EVAL_API_KEY", "secret-key")
    monkeypatch.setenv("EVAL_ANSWER_MODELS", "model-one,model-two")
    monkeypatch.setenv("EVAL_JUDGE_MODEL", "model-one")
    cfg = m0.EvalConfig.from_env()
    assert cfg.answer_models == ("model-one", "model-two")
    assert "private" not in repr(cfg) and "secret" not in repr(cfg)
    monkeypatch.delenv("EVAL_API_KEY")
    with pytest.raises(ValueError, match="missing_evaluation_environment"):
        m0.EvalConfig.from_env()


@pytest.mark.parametrize("name,value", [("EVAL_BASE_URL", "https://private.invalid"),
                                        ("EVAL_API_KEY", "secret-key")])
def test_artifact_write_rejects_credential_echo(tmp_path, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    path = tmp_path/"report.json"
    with pytest.raises(ValueError, match="sensitive_evaluation_output_rejected"):
        m0.write_report(path, {"unexpected": value})
    assert not path.exists()


def test_answer_citations_and_fixed_judge_schema():
    output = {"answer": "不知道", "source_ids": ["invented:1"], "limitations": [],
              "needs_more_evidence": True}
    assert m0.validate_answer(output, {"available_source_ids": []}) is False
    output["source_ids"] = []
    assert m0.validate_answer(output, {"available_source_ids": []})
    output["needs_more_evidence"] = "yes"
    with pytest.raises(ValueError):
        m0.validate_answer(output, {"available_source_ids": []})
    with pytest.raises(ValueError):
        m0.validate_judge({"grounded": "true", "task_satisfied": True,
                           "limitations_preserved": True, "reason": "wrong type"})


def test_review_sample_covers_both_models_arms_and_all_families():
    families = list(architecture.FAMILIES)+list(m0.NEW_QUERIES)
    rows = [{"ok": True, "output": {"answer": "x"}, "case_id": f+":0", "model": model,
             "family": f, "arm": arm, "repetition": 0}
            for model in ("one", "two") for f in families for arm in m0.ARMS]
    samples = m0.review_sample(rows)
    assert len(samples) == 20
    for model in ("one", "two"):
        for arm in ("A", "B"):
            assert sum(s["model"] == model and s["arm"] == arm for s in samples) == 5
    assert {s["case_id"].split(":")[0] for s in samples} == set(families)
    for family in m0.NEW_QUERIES:
        assert {s["arm"] for s in samples if s["case_id"].startswith(family+":")} == {"A", "B"}
    assert all(s["human_verdict"] is None for s in samples)


def test_usage_does_not_invent_price():
    usage = m0.usage_record({"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120})
    assert usage["cost"] == {"amount": None, "currency": None, "status": "not_reported"}
    assert m0.percentile([], .5) is None


@pytest.mark.asyncio
async def test_m0_uses_isolated_fixture_real_selection_and_repeatable_a(tmp_path):
    args = Namespace(live=False, repeats=1, output=tmp_path/"first.json")
    first = await m0.run_m0(args, architecture)
    args.output = tmp_path/"second.json"
    second = await m0.run_m0(args, architecture)
    assert first["dataset_sha256"] == second["dataset_sha256"]
    assert len(first["cases"]) == 56 and first["C"]["status"] == "implemented"
    assert first["arms"]["A"] == {name: False for name in first["arms"]["A"]}
    for a, b in zip(first["cases"], second["cases"]):
        for arm in m0.ARMS:
            x, y = a["arms"][arm], b["arms"][arm]
            assert all(x["checks"].values())
            assert x["estimated_tokens"] == y["estimated_tokens"]
            assert len(x["evidence_hits"]) == len(y["evidence_hits"])
        if a["family"] == "cross_conversation":
            assert a["conversation_id"] is not None
        if a["family"] == "buried_fact":
            assert a["target_lexical_rank"] >= 13
            assert not a["arms"]["A"]["evidence_hits"]
        if a["family"] == "chitchat":
            assert a["arms"]["A"]["estimated_tokens"] > 0
            assert a["arms"]["B"]["estimated_tokens"] >= a["arms"]["A"]["estimated_tokens"]
    assert first["live"]["status"] == "not_requested"


@pytest.mark.asyncio
async def test_malformed_answer_is_wrong_but_retains_successful_request_timing():
    case = {"id": "chitchat:0", "family": "chitchat", "question": "你好", "oracle": "回应闲聊",
            "arms": {"A": {"assembly_ms": 2, "rendered": "", "available_source_ids": []}}}
    row = await m0.live_answer(client_for(FakeStream([event("invalid JSON")])), "one", "judge", case, "A", 0)
    assert not row["ok"] and row["transport_ok"] and row["correct"] is False
    assert "raw" not in row
    summary = m0.live_summary([row])["one"]["A"]
    assert summary["graded"] == 1 and summary["accuracy"] == 0
    assert summary["request_ttft_p50_ms"] is not None


@pytest.mark.asyncio
async def test_judge_failure_is_missing_measurement_not_answer_error():
    case = {"id": "chitchat:0", "family": "chitchat", "question": "你好", "oracle": "回应闲聊",
            "arms": {"A": {"assembly_ms": 2, "rendered": "", "available_source_ids": []}}}
    answers = iter([
        {"ok": True, "raw": json.dumps({"answer": "你好", "source_ids": [], "limitations": [],
          "needs_more_evidence": False}), "request_ttft_ms": 1, "end_to_end_ttft_ms": 3,
          "elapsed_ms": 2, **m0.usage_record(None)},
        {"ok": False, "error_type": "APITimeoutError"}])
    async def call(*args, **kwargs):
        return next(answers)
    with patch.object(m0, "stream_call", side_effect=call):
        row = await m0.live_answer(None, "one", "judge", case, "A", 0)
    assert row["ok"] and row["correct"] is None
    summary = m0.live_summary([row])["one"]["A"]
    assert summary["answers_ok"] == 1 and summary["graded"] == 0 and summary["accuracy"] is None


def test_live_case_filter_requires_known_complete_cases():
    cases=[{"id":"recent:0"},{"id":"cold:2"}]
    assert m0.select_live_cases(cases,None) is cases
    assert m0.select_live_cases(cases,["cold:2"]) == [{"id":"cold:2"}]
    with pytest.raises(ValueError,match="unknown_live_case"):
        m0.select_live_cases(cases,["invented:0"])


@pytest.mark.asyncio
async def test_live_pipeline_checkpoints_every_completed_paid_result(tmp_path, monkeypatch):
    for name,value in {"EVAL_BASE_URL":"https://private.invalid", "EVAL_API_KEY":"secret-key",
                       "EVAL_ANSWER_MODELS":"one,two", "EVAL_JUDGE_MODEL":"one"}.items():
        monkeypatch.setenv(name,value)
    class FakeClient:
        def __init__(self, **kwargs):
            self.chat=SimpleNamespace(completions=SimpleNamespace(create=self.create))
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return None
        async def create(self, **kwargs):
            prompt=kwargs["messages"][0]["content"]
            if prompt == m0.JUDGE_PROMPT:
                body={"grounded":True,"task_satisfied":True,"limitations_preserved":True,"reason":"fixture"}
            elif prompt == m0.ANSWER_PROMPT:
                body={"answer":"你好","source_ids":[],"limitations":[],"needs_more_evidence":False}
            else:
                body={"ok":True}
            return FakeStream([event(json.dumps(body))])
    monkeypatch.setattr(m0,"AsyncOpenAI",FakeClient)
    for name in ("openai","httpx","httpcore"):
        monkeypatch.setattr(m0.logging.getLogger(name),"setLevel",lambda level: None)
    original_write=m0.write_report
    sizes=[]
    def record(path,report):
        original_write(path,report)
        sizes.append(len(report["live"]["answers"]))
    monkeypatch.setattr(m0,"write_report",record)
    args=Namespace(live=True,repeats=1,live_repeats=1,concurrency=1,
                   live_case=["chitchat:0"],output=tmp_path/"live.json")
    report=await m0.run_m0(args,architecture)
    assert report["live"]["status"] == "completed"
    assert len(report["live"]["answers"]) == 6
    assert all(count in sizes for count in (1,2,3,4,5,6))
    persisted=json.loads(args.output.read_text())
    assert len(persisted["live"]["answers"]) == 6
