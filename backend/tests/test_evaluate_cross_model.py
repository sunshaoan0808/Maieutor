"""Isolated offline tests. The protocol fixtures replace only the upstream transport."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(BACKEND))

from scripts import evaluate_cross_model as evaluation


def isolated(tmp_path, script, *flags):
    env = {"PATH": os.defpath, "PYTHONPATH": "", "ENVIRONMENT": "production", "DATABASE_URL": "invalid://do-not-load", "HOME": str(tmp_path),
             "OPENAI_API_KEY": "unwanted-setting", "EVAL_KEY_FILE": "missing",
             "EVAL_BASE_URL": "https://unwanted.invalid", "EVAL_API_KEY": "unwanted-key", "EVAL_MODEL": "unwanted-model"}
    result = subprocess.run(
        [sys.executable, "-I", str(script), *flags], cwd=tmp_path, capture_output=True, text=True, timeout=80,
        env=env,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    return result.stdout


def test_default_preflight_is_offline_and_verifies_real_chapter_replay(tmp_path):
    (tmp_path / ".env").write_text("DATABASE_URL=invalid://never-open\n")
    path = tmp_path / "report.json"
    isolated(tmp_path, BACKEND / "scripts/evaluate_cross_model.py", "--report", path.name)
    text = path.read_text()
    report = json.loads(text)
    assert report["mode"] == "preflight" and report["model"] is None and "unwanted" not in text
    assert report["requests"] == [] and report["request_cap"] == 0
    assert report["teaching_quality"] == "not_assessed"
    chapter = report["cases"].pop("chapter_source")
    assert chapter["status"] == "fixture_only" and chapter["provider_creations"] == 0
    assert chapter["question_bank_fixture"] == "one_owned_question" and chapter["chapter_text_fixture"]
    assert len(report["cases"]) == 3 and all(r["status"] == "fixture_only" for r in report["cases"].values())
    assert path.stat().st_mode & 0o077 == 0


def test_lesson_preflight_keeps_new_synthetic_cases_offline(tmp_path):
    path = tmp_path / 'lessons.json'
    isolated(tmp_path, BACKEND / 'scripts/evaluate_cross_model.py', '--lesson-cases', '--report', path.name)
    report = json.loads(path.read_text())
    assert not report['requests']
    for name in ('guided_demo', 'guided_direct'):
        case = report['cases'][name]
        assert case['chapter_text_fixture'] and not case['expects_card']
        assert case['status'] == 'fixture_only' and case['provider_creations'] == 0


def wire_events(protocol, text):
    if protocol == "messages":
        return [{"type": "message_start", "message": {"usage": {"input_tokens": 10, "output_tokens": 1}}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 5}}]
    if protocol == "responses":
        return [{"type": "response.output_text.delta", "delta": text},
                {"type": "response.completed", "sequence_number": 1, "response": {
                    "id": "resp-synthetic", "created_at": 1, "model": "synthetic-model", "object": "response",
                    "output": [], "parallel_tool_calls": False, "tool_choice": "auto", "tools": [], "usage": {
                        "input_tokens": 10, "input_tokens_details": {"cache_write_tokens": 0, "cached_tokens": 0},
                        "output_tokens": 5, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 15,
                    }, "status": "completed"}}]
    if protocol == "gemini_generate_content":
        return [{"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}],
                 "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}]
    return [{"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}]


def wire_tool_call_events(protocol, name, args):
    call_id = "call_eval_card_1"
    args_json = json.dumps(args, ensure_ascii=False)
    if protocol == "messages":
        return [
            {"type": "message_start", "message": {"usage": {"input_tokens": 10, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": call_id, "name": name, "input": {}}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": args_json}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 5}},
        ]
    if protocol == "responses":
        return [
            {"type": "response.output_item.added", "output_index": 0,
             "item": {"type": "function_call", "id": "fc_1", "call_id": call_id, "name": name, "arguments": ""}},
            {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": args_json},
            {"type": "response.output_item.done", "output_index": 0,
             "item": {"type": "function_call", "id": "fc_1", "call_id": call_id, "name": name, "arguments": args_json}},
            {"type": "response.completed", "sequence_number": 1, "response": {
                "id": "resp-tool", "created_at": 1, "model": "synthetic-model", "object": "response",
                "output": [{"type": "function_call", "id": "fc_1", "call_id": call_id, "name": name, "arguments": args_json}],
                "parallel_tool_calls": False, "tool_choice": "auto", "tools": [], "usage": {
                    "input_tokens": 10, "input_tokens_details": {"cache_write_tokens": 0, "cached_tokens": 0},
                    "output_tokens": 5, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 15,
                }, "status": "completed"}},
        ]
    if protocol == "gemini_generate_content":
        return [{"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": name, "args": args}}]}, "finishReason": "STOP"}],
                 "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}]
    return [
        {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function",
                                                            "function": {"name": name, "arguments": args_json}}]},
                      "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
         "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}},
    ]


def offline_sdk_check(protocol, cap, *flags):
    # Run as a child so no application singleton, environment or working directory
    # from the parent test suite can reach the fixture, or vice versa.
    args = evaluation.arguments(["--protocol", protocol, "--window", "32000", "--max-requests", cap,
                                 "--input-price-per-million", "1", "--output-price-per-million", "2", *flags])
    args.live, args.model, args.key = True, "synthetic-model", "synthetic-key"
    args.base_url = "https://model.invalid"
    report = {"mode": "offline_transport_test"}
    folder = Path.cwd() / "isolated"
    folder.mkdir()
    evaluation.configure(folder)
    requests = []

    def mock_transport(http, _core):
        def respond(request):
            assert request.url.host == "model.invalid"
            data = json.loads(request.content)
            tools = set()
            for tool in data.get("tools", []):
                for declaration in tool.get("functionDeclarations", [tool.get("function", tool)]):
                    tools.add(declaration.get("name", tool.get("type")))
            assert not tools.intersection({"web_search", "fetch_url", "inspect_material_image"})
            requests.append(request.url.path)
            text = "private reply synthetic-key"
            if args.personalized:
                payload = json.dumps(data, ensure_ascii=False)
                assert '接着你刚才的思路' in payload
                if '3x + 1' in payload:
                    assert '只给下一步方向性提示' in payload and '直接给出清晰' not in payload
                text = '合成回答，仅检查交付。'
            elif args.continuity:
                payload = json.dumps(data, ensure_ascii=False)
                assert '上下文工程' in payload and 'KV Cache' in payload
                assert 'update_session_state' in tools
                text = 'CPU Cache 和 KV Cache 都在利用复用；回到第二章的前缀布局。'
            elif tools == {"present_question_set"}:
                text = json.dumps({"questions": [{"text": "哪个是质数？", "format": "single_choice", "options": ["4", "5"]}]})
            else:
                payload = json.dumps(data, ensure_ascii=False)
                is_card_request = (
                    "请给我一道本章单选题" in payload
                    or "请出一道关于质数的单选题" in payload
                )
                already_called_card = "coach_tool:present_question_set" in payload or "call_eval_card_1" in payload
                if is_card_request and not already_called_card and "present_question_set" in tools:
                    card_args = {"title": "随堂练习", "questions": [{"text": "哪个是质数？", "format": "single_choice", "options": ["4", "5"]}]}
                    events = wire_tool_call_events(protocol, "present_question_set", card_args)
                    wire = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
                    return http.Response(200, headers={"content-type": "text/event-stream"}, text=wire)
                if is_card_request and already_called_card:
                    text = "已生成互动题卡，请直接作答。"
                elif '只讲概念' in payload:
                    assert '先给定义' in payload
                    assert not tools.intersection({'update_anchor_case', 'prepare_roadmap_changes',
                                                   'propose_study_plan', 'record_practice_result'})
                    text = '质数是只有两个正因数的正整数。'
                elif '青桥线' in payload:
                    assert '17 分钟和 26 分钟' in payload
                    text = '43' if '只给数字' in payload else '两段共 17 + 26 = 43 分钟。'
            events = wire_events(protocol, text)
            if args.continuity and '今天改学数据库的旁路缓存' in payload:
                change = {'op': 'set_focus', 'mode': 'switch', 'scope': '数据库', 'point': '旁路缓存',
                          'evidence': [{'ref': 'current_user', 'quote': '今天改学数据库'}]}
                call = {'index': 0, 'id': 'switch', 'type': 'function', 'function': {
                    'name': 'update_session_state', 'arguments': json.dumps({'changes': [change]})}}
                events = [{'choices': [{'index': 0, 'delta': {'content': '先更新数据库，再删除缓存。'}, 'finish_reason': None}]},
                          {'choices': [{'index': 0, 'delta': {'tool_calls': [call]}, 'finish_reason': 'tool_calls'}]}]
            wire = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            return http.Response(200, headers={"content-type": "text/event-stream"}, text=wire)

        return http.MockTransport(respond)

    with (patch("socket.socket.connect", side_effect=AssertionError("offline")),
          patch("socket.getaddrinfo", side_effect=AssertionError("offline")),
          patch("app.utils.outbound_transport._pinned_transport", new=mock_transport)):
        asyncio.run(evaluation.run(args, folder, report))
    assert len(requests) == len(report["requests"]) <= int(cap)
    print(json.dumps(report))


@pytest.mark.parametrize("protocol", evaluation.PROTOCOLS)
def test_sdk_streams_through_real_router_with_no_network(tmp_path, protocol):
    text = isolated(tmp_path, Path(__file__).resolve(), protocol, "8", "--lesson-cases")
    assert not any(s in text for s in ("private reply", "synthetic-key", "model.invalid", "哪个是质数"))
    report = json.loads(text)
    assert report["summary"]["failed"] == 0, json.dumps({
        name: case for name, case in report["cases"].items() if case["status"] == "failed"
    })
    assert [c["case"] for c in report["requests"]] == [
        "chapter_source", "chapter_source",
        "generated_prime", "generated_prime",
        "explicit_negation", "question_discussion",
        'guided_direct', 'guided_demo',
    ]
    assert report["window"] == 32000 and all(c["protocol"] == protocol for c in report["requests"])
    assert report["summary"]["reported_tokens"] == {"input_tokens": 80, "output_tokens": 40, "total_tokens": 120}
    assert report["summary"]["estimated_cost_usd"] == 0.00016
    assert report["summary"]["delivery_rate"] == 1 and report["summary"]["false_triggers"] == 0
    assert all(c["same_saved_turn"] and c["progress_unchanged"] for c in report["cases"].values())


def test_exhausted_budget_cannot_turn_failed_chat_into_passing_negative(tmp_path):
    report = json.loads(isolated(tmp_path, Path(__file__).resolve(), "messages", "1"))
    assert len(report["requests"]) == 1
    for name in ("explicit_negation", "question_discussion"):
        assert report["cases"][name]["status"] == "failed"
        assert "request_cap" in report["cases"][name]["blocked_attempts"], report["cases"][name]
        assert report["cases"][name]["progress_unchanged"]


def test_missing_usage_is_not_free():
    known = dict(usage=dict(input_tokens=10, output_tokens=5, total_tokens=15), estimated_cost_usd=0.00002)
    unknown = dict(usage=None, estimated_cost_usd=None)
    assert evaluation.totals([known, unknown])["estimated_cost_usd"] is None
    assert evaluation.totals([unknown])["reported_tokens"] is None


def test_continuity_runs_all_forks_and_reports_only_signals_by_default(tmp_path):
    raw = isolated(tmp_path, Path(__file__).resolve(), 'chat_completions', '4', '--continuity')
    report = json.loads(raw)
    assert len(report['requests']) == 4 and report['summary']['failed'] == 0, report['cases']
    assert '先更新数据库' not in raw and 'synthetic-key' not in raw
    assert report['cases']['switch']['switched'] and report['cases']['switch']['state_revision'] == 2
    assert report['cases']['correction']['retained_turns'] == 5
    assert not report['cases']['resume']['switched']


def test_personalized_delivery_requires_real_requests_for_every_learner(tmp_path):
    raw = isolated(tmp_path, Path(__file__).resolve(), 'responses', '6', '--personalized')
    report = json.loads(raw)
    assert len(report['requests']) == 6 and report['summary']['failed'] == 0, report['cases']
    assert all(item['status'] == 'delivered_for_review' for item in report['cases'].values())
    assert '合成回答' not in raw and 'synthetic-key' not in raw


@pytest.mark.parametrize("bad", [
    {"format": "free_text"}, {"text": "哪个是偶数？"}, {"options": ["A. 5", "B. 5"]},
    {"binding_kind": "summary_cited"}, {"answer": "B"}, {"text": "哪个是质数？答案：B"},
])
def test_malformed_or_misrepresented_delivery_is_not_a_success(bad):
    question = dict(id=1, text="哪个是质数？", format="single_choice", binding_kind="free_ai", options=["4", "5"])
    block = dict(block_id="fixture", version=2, kind="question_set", action="submit_inline", questions=[question | bad])
    assert not evaluation.valid_card([block], local=False)


def test_live_flags_never_fall_back_to_provider_or_file_credentials(monkeypatch, capsys):
    monkeypatch.setenv("EVAL_MODEL", "example")
    monkeypatch.setenv("EVAL_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "unrelated-key")
    monkeypatch.setenv("EVAL_KEY_FILE", "unrelated-file")
    monkeypatch.delenv("EVAL_API_KEY", raising=False)
    with pytest.raises(SystemExit):
        evaluation.arguments(["--live"])
    monkeypatch.setenv("EVAL_API_KEY", "example-key")
    for url in ("https://user:pass@model.invalid", "https://model.invalid/v1?key=example-key", "http://model.invalid"):
        monkeypatch.setenv("EVAL_BASE_URL", url)
        with pytest.raises(SystemExit):
            evaluation.arguments(["--live"])
    monkeypatch.setenv('EVAL_BASE_URL', 'https://model.invalid/v1')
    monkeypatch.setenv('EVAL_MODEL', 'example-key')
    with pytest.raises(SystemExit):
        evaluation.arguments(['--live', '--continuity'])
    assert "example-key" not in capsys.readouterr().err


if __name__ == "__main__":
    offline_sdk_check(*sys.argv[1:])
