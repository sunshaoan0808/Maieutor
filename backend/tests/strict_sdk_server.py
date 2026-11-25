"""Independent strict-server check of the S1/S2 tool loop (real SDKs, real HTTP).

Each fake endpoint enforces one rule real vendors enforce; the driver runs the
committed run_turn() against it exactly as chat.py does.
"""
import asyncio, json, os, socket, sys, threading, time

os.environ.setdefault("ENVIRONMENT", "development")


import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

LOG: list[dict] = []


def sse(chunks):
    async def gen():
        for c in chunks:
            yield f"data: {json.dumps(c, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


def cc_text(text):
    return [{"id": "x", "object": "chat.completion.chunk", "model": "m",
             "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]},
            {"id": "x", "object": "chat.completion.chunk", "model": "m",
             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]


def cc_tool(call_id, name, args):
    return [{"id": "x", "object": "chat.completion.chunk", "model": "m",
             "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [
                 {"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": ""}}]},
                 "finish_reason": None}]},
            {"id": "x", "object": "chat.completion.chunk", "model": "m",
             "choices": [{"index": 0, "delta": {"tool_calls": [
                 {"index": 0, "function": {"arguments": json.dumps(args)}}]}, "finish_reason": None}]},
            {"id": "x", "object": "chat.completion.chunk", "model": "m",
             "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}]


async def chat_completions(request: Request):
    mode = request.path_params["mode"]
    body = await request.json()
    LOG.append({"mode": mode, "max_tokens": body.get("max_tokens"), "tools": bool(body.get("tools")),
                "tool_choice": body.get("tool_choice"), "temperature": body.get("temperature")})
    msgs = body.get("messages", [])
    if mode == "deepseek" and (body.get("max_tokens") or 0) > 8192:
        return JSONResponse({"error": {"message": "Invalid max_tokens value, the valid range of max_tokens is [1, 8192]",
                                       "type": "invalid_request_error"}}, status_code=400)
    if mode == "gpt4o" and (body.get("max_tokens") or 0) > 16384:
        return JSONResponse({"error": {"message": "max_tokens is too large: %d. This model supports at most 16384 completion tokens, whereas you provided %d." % (body["max_tokens"], body["max_tokens"]),
                                       "type": "invalid_request_error", "param": "max_tokens", "code": "invalid_value"}}, status_code=400)
    if mode == "notools" and body.get("tools"):
        return JSONResponse({"error": {"message": "tools is not supported for this model", "type": "invalid_request_error"}}, status_code=400)
    if mode == "notemp" and "temperature" in body:
        return JSONResponse({"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model.",
                                       "type": "invalid_request_error", "param": "temperature", "code": "unsupported_parameter"}}, status_code=400)
    if any(m.get("role") == "tool" for m in msgs) and not body.get("tools"):
        return JSONResponse({"error": {"message": "tool messages require tools"}}, status_code=400)
    if mode == "loop":
        if body.get("tools") and body.get("tool_choice") != "none":
            n = sum(1 for m in msgs if m.get("role") == "tool")
            return sse(cc_tool(f"call_{n}", "search_wrong_questions", {"query": f"q{n}"}))
        return sse(cc_text("final after loop"))
    if msgs and msgs[-1].get("role") == "tool":
        return sse(cc_text("基于查询结果的回答"))
    if body.get("tools") and body.get("tool_choice") != "none":
        return sse(cc_tool("call_1", "search_wrong_questions", {"query": "积分"}))
    return sse(cc_text("普通回答"))


def anth_events(blocks):
    ev = [{"type": "message_start", "message": {"id": "msg", "type": "message", "role": "assistant", "content": [],
           "model": "c", "usage": {"input_tokens": 10, "output_tokens": 0}}}]
    for i, b in enumerate(blocks):
        if b["type"] == "thinking":
            ev.append({"type": "content_block_start", "index": i, "content_block": {"type": "thinking", "thinking": ""}})
            ev.append({"type": "content_block_delta", "index": i, "delta": {"type": "thinking_delta", "thinking": b["thinking"]}})
            ev.append({"type": "content_block_delta", "index": i, "delta": {"type": "signature_delta", "signature": b["signature"]}})
        elif b["type"] == "text":
            ev.append({"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}})
            ev.append({"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": b["text"]}})
        elif b["type"] == "tool_use":
            ev.append({"type": "content_block_start", "index": i, "content_block": {"type": "tool_use", "id": b["id"], "name": b["name"], "input": {}}})
            ev.append({"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}})
        ev.append({"type": "content_block_stop", "index": i})
    stop = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
    ev.append({"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 5}})
    ev.append({"type": "message_stop"})

    async def gen():
        for e in ev:
            yield f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


async def messages(request: Request):
    mode = request.path_params["mode"]
    body = await request.json()
    msgs = body.get("messages", [])
    LOG.append({"mode": "anth-" + mode, "max_tokens": body.get("max_tokens"), "tools": bool(body.get("tools")),
                "tool_choice": body.get("tool_choice")})
    def err(msg):
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": msg}}, status_code=400)
    if mode == "sonnet4" and (body.get("max_tokens") or 0) > 64000:
        return err(f"max_tokens: {body['max_tokens']} > 64000, which is the maximum allowed number of output tokens for claude-sonnet-4-20250514")
    has_tool_blocks = any(isinstance(m.get("content"), list) and any(b.get("type") in ("tool_use", "tool_result") for b in m["content"]) for m in msgs)
    if has_tool_blocks and not body.get("tools"):
        return err("Requests which include `tool_use` or `tool_result` blocks must define tools.")
    for m in msgs:
        if m.get("role") == "assistant" and isinstance(m.get("content"), list):
            types = [b.get("type") for b in m["content"]]
            if "tool_use" in types:
                if types[0] != "thinking" or m["content"][0].get("signature") != "sig-ok":
                    return err("messages: assistant tool_use turn must start with the original signed thinking block")
        if m.get("role") == "user" and isinstance(m.get("content"), list):
            types = [b.get("type") for b in m["content"]]
            if "tool_result" in types and types[0] != "tool_result":
                return err("tool_result blocks must come first")
    if mode == "loop":
        if body.get("tools") and (body.get("tool_choice") or {}).get("type") != "none":
            n = sum(1 for m in msgs if m.get("role") == "assistant")
            return anth_events([{"type": "thinking", "thinking": "plan", "signature": "sig-ok"},
                                {"type": "tool_use", "id": f"toolu_{n}", "name": "search_wrong_questions", "input": {"query": f"q{n}"}}])
        return anth_events([{"type": "text", "text": "final after loop"}])
    last = msgs[-1] if msgs else {}
    if isinstance(last.get("content"), list) and any(b.get("type") == "tool_result" for b in last["content"]):
        return anth_events([{"type": "text", "text": "基于查询结果的回答"}])
    return anth_events([{"type": "thinking", "thinking": "need data", "signature": "sig-ok"},
                        {"type": "tool_use", "id": "toolu_1", "name": "search_wrong_questions", "input": {"query": "积分"}}])


app = Starlette(routes=[
    Route("/{mode}/v1/chat/completions", chat_completions, methods=["POST"]),
    Route("/{mode}/v1/messages", messages, methods=["POST"]),
])


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


async def drive(name, protocol, model, mode, *, max_rounds=30, path="v1"):
    from app.ai.factory import AIProviderFactory
    from app.services.tool_registry import COACH_READ_TOOLS
    from app.ai.turn_runtime import run_turn
    provider = AIProviderFactory.create_provider_from_settings(
        provider_name="custom", api_key="sk-test-key", model=model,
        base_url=(f"http://127.0.0.1:{PORT}/{mode}/{path}" if path else f"http://127.0.0.1:{PORT}/{mode}"), api_protocol=protocol)

    async def execute(tool, args, **kw):
        return {"results": [{"id": 12, "title": "定积分换元", "snippet": "换元忘记改上下限"}]}
    before = len(LOG)
    text, events, error = [], [], None
    try:
        async for chunk in run_turn(provider=provider, messages=[{"role": "user", "content": "我最近错的积分题有什么共同点？"}],
                                    system_prompt="你是学习教练。", user_id=1, execute=execute,
                                    enabled_tools=COACH_READ_TOOLS, max_rounds=max_rounds):
            if isinstance(chunk, dict):
                events.append(chunk.get("type"))
            else:
                text.append(chunk)
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:160]}"
    calls = LOG[before:]
    print(f"\n### {name}")
    print("  requests:", len(calls), "| first max_tokens:", calls[0].get("max_tokens") if calls else None,
          "| last tools/tool_choice:", (calls[-1].get("tools"), calls[-1].get("tool_choice")) if calls else None)
    print("  events:", sorted(set(events)), "| tool_call_finished:", events.count("tool_call_finished"))
    print("  text:", ("".join(text))[:80] or "-")
    print("  ERROR:" if error else "  ok", error or "")
    return {"calls": calls, "text": "".join(text), "events": events, "error": error}


async def main():
    if os.environ.get("ONLY_ANTH"):
        await drive("F. Claude Sonnet 4.6 (in catalog), thinking + tool", "messages", "claude-sonnet-4-6", "anth_ok", path="")
        await drive("G. Claude Sonnet 4 (2025-05), max output 64000", "messages", "claude-sonnet-4-20250514", "sonnet4", path="")
        await drive("I. Claude: model always calls tools, max_rounds=3", "messages", "claude-sonnet-4-6", "loop", max_rounds=3, path="")
        return
    await drive("A. Chat Completions, unknown model, no limit (control)", "chat_completions", "my-relay-model", "ok")
    await drive("B. DeepSeek-style: max_tokens must be <= 8192", "chat_completions", "deepseek-chat", "deepseek")
    await drive("C. GPT-4o-style: at most 16384 completion tokens", "chat_completions", "gpt-4o", "gpt4o")
    await drive("D. Endpoint without tool support", "chat_completions", "some-relay-model", "notools")
    await drive("E. Model rejects temperature (not in static rules)", "chat_completions", "o-relay-x", "notemp")
    await drive("F. Claude Sonnet 4.6 (in catalog), thinking + tool", "messages", "claude-sonnet-4-6", "anth_ok", path="")
    await drive("G. Claude Sonnet 4 (2025-05), max output 64000", "messages", "claude-sonnet-4-20250514", "sonnet4", path="")
    await drive("H. Chat Completions: model always calls tools, max_rounds=30", "chat_completions", "my-relay-model", "loop")
    await drive("I. Claude: model always calls tools, max_rounds=3", "messages", "claude-sonnet-4-6", "loop", max_rounds=3, path="")


if __name__ == "__main__":
    PORT = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True); t.start()
    while not server.started:
        time.sleep(0.05)
    asyncio.run(main())
    server.should_exit = True
