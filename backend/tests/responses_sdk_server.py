"""Strict fake OpenAI Responses endpoint driven by the real SDK through run_turn()."""
import asyncio, json, os, socket, sys, threading, time
os.environ.setdefault("ENVIRONMENT", "development")

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

LOG = []
INJECT_VENDOR_EVENT_BEFORE_CREATED = False


def ev(kind, **data):
    data["type"] = kind
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def resp_obj(rid, output, status="completed"):
    return {"id": rid, "object": "response", "created_at": 1, "status": status, "model": "gpt-5",
            "output": output, "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
            "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
                      "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}}


async def responses(request: Request):
    body = await request.json()
    LOG.append(body)
    items = body.get("input", [])
    if body.get("max_output_tokens", 0) > 128000:
        return JSONResponse({"error": {"message": "max_output_tokens too large"}}, status_code=400)
    # strict rule: every function_call replayed must be preceded by its reasoning item
    for i, it in enumerate(items):
        if isinstance(it, dict) and it.get("type") == "function_call":
            if not any(isinstance(p, dict) and p.get("type") == "reasoning" and p.get("encrypted_content") == "enc-1" for p in items[:i]):
                return JSONResponse({"error": {"message": "Item of type 'function_call' was provided without its required 'reasoning' item"}}, status_code=400)
    has_output = any(isinstance(it, dict) and it.get("type") == "function_call_output" for it in items)

    async def gen():
        if INJECT_VENDOR_EVENT_BEFORE_CREATED:
            # Some compatible relays emit vendor metadata before response.created.
            yield ev("codex.rate_limits", sequence_number=-1, rate_limits={"remaining": 123})
        yield ev("response.created", sequence_number=0, response=resp_obj("resp_1", [], "in_progress"))
        if has_output or not body.get("tools") or body.get("tool_choice") == "none":
            msg = {"id": "msg_1", "type": "message", "role": "assistant", "status": "completed",
                   "content": [{"type": "output_text", "text": "RESP-ANSWER", "annotations": []}]}
            yield ev("response.output_item.added", sequence_number=1, output_index=0,
                     item={**msg, "status": "in_progress", "content": []})
            yield ev("response.content_part.added", sequence_number=1, item_id="msg_1", output_index=0, content_index=0, part={"type": "output_text", "text": "", "annotations": []})
            yield ev("response.output_text.delta", sequence_number=2, item_id="msg_1", output_index=0, content_index=0, delta="RESP-ANSWER", logprobs=[])
            yield ev("response.output_item.done", sequence_number=3, output_index=0, item=msg)
            yield ev("response.completed", sequence_number=4, response=resp_obj("resp_1", [msg]))
            return
        reasoning = {"id": "rs_1", "type": "reasoning", "summary": [], "encrypted_content": "enc-1"}
        call = {"id": "fc_1", "type": "function_call", "call_id": "call_r1", "name": "search_notes",
                "arguments": json.dumps({"query": "积分"}), "status": "completed"}
        yield ev("response.output_item.added", sequence_number=1, output_index=0, item=reasoning)
        yield ev("response.output_item.done", sequence_number=2, output_index=0, item=reasoning)
        yield ev("response.output_item.added", sequence_number=3, output_index=1, item={**call, "arguments": "", "status": "in_progress"})
        yield ev("response.function_call_arguments.delta", sequence_number=4, item_id="fc_1", output_index=1, delta=call["arguments"])
        yield ev("response.function_call_arguments.done", sequence_number=5, item_id="fc_1", output_index=1, arguments=call["arguments"])
        yield ev("response.output_item.done", sequence_number=6, output_index=1, item=call)
        yield ev("response.completed", sequence_number=7, response=resp_obj("resp_1", [reasoning, call]))
    return StreamingResponse(gen(), media_type="text/event-stream")


app = Starlette(routes=[Route("/v1/responses", responses, methods=["POST"])])


async def main(port):
    from app.ai.factory import AIProviderFactory
    from app.ai.turn_runtime import run_turn
    from app.services.tool_registry import COACH_READ_TOOLS
    p = AIProviderFactory.create_provider_from_settings(provider_name="openai", api_key="sk-proj-x", model="gpt-5",
                                                        base_url=f"http://127.0.0.1:{port}/v1", api_protocol="responses")

    async def execute(name, args, **kw):
        return {"results": [{"id": 3, "title": "积分笔记"}]}
    out, evts, err = [], [], None
    try:
        async for c in run_turn(provider=p, messages=[{"role": "user", "content": "查我的积分笔记"}], system_prompt="sys",
                                user_id=1, execute=execute, enabled_tools=COACH_READ_TOOLS):
            (evts if isinstance(c, dict) else out).append(c if not isinstance(c, dict) else c.get("type"))
    except Exception as exc:
        err = f"{type(exc).__name__}: {str(exc)[:200]}"
    if not LOG:
        print("no request reached the server; error:", err)
        return
    print("requests:", len(LOG), "| store/include:", LOG[0].get("store"), LOG[0].get("include"),
          "| max_output_tokens:", LOG[0].get("max_output_tokens"))
    print("events:", evts, "| text:", "".join(out)[:60], "| ERROR:" if err else "| ok", err or "")
    if len(LOG) > 1:
        print("2nd request input types:", [i.get("type") or i.get("role") for i in LOG[1]["input"]])
    return {"requests": list(LOG), "events": evts, "text": "".join(out), "error": err}


if __name__ == "__main__":
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.05)
    asyncio.run(main(port))
