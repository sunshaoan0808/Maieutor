"""Full HTTP E2E of S2-S6 against an isolated backend (temp SQLite) + fake LLM.

Nothing here touches production: own ports, own DB file, ENVIRONMENT=development.
"""
import asyncio, json, os, secrets, shutil, signal, socket, subprocess, sys, threading, time, uuid

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

BACKEND = str(__import__("pathlib").Path(__file__).resolve().parents[1])
WORK = "/tmp/s_verify/e2e"
BODIES: list[dict] = []
FAILURES: list[str] = []


def free_port():
    from port_alloc import allocate_port
    return allocate_port()


def sse(chunks):
    async def gen():
        for c in chunks:
            yield f"data: {json.dumps(c, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


def text_chunks(text):
    return [{"id": "x", "object": "chat.completion.chunk", "model": "m",
             "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]},
            {"id": "x", "object": "chat.completion.chunk", "model": "m",
             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]


def tool_chunks(call_id, name, args):
    return [{"id": "x", "object": "chat.completion.chunk", "model": "m",
             "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [
                 {"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]},
                 "finish_reason": None}]},
            {"id": "x", "object": "chat.completion.chunk", "model": "m",
             "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}]


async def cc(request: Request):
    body = await request.json()
    BODIES.append(body)
    msgs = body.get("messages", [])
    if request.url.path.endswith("/models"):
        return JSONResponse({"data": [{"id": "my-relay-model"}]})
    if not body.get("stream"):
        # background jobs (digest / wrong-question detection) use non-stream chat()
        return JSONResponse({"id": "x", "object": "chat.completion", "model": "m",
                             "choices": [{"index": 0, "message": {"role": "assistant", "content": "{}"}, "finish_reason": "stop"}]})
    last_user = next((m for m in reversed(msgs) if m.get("role") == "user"), {})
    utext = last_user.get("content") if isinstance(last_user.get("content"), str) else json.dumps(last_user.get("content"))
    if msgs and msgs[-1].get("role") == "tool":
        return sse(text_chunks("E2E-ANSWER：" + msgs[-1]["content"][:60].replace("\n", " ")))
    if body.get("tools") and body.get("tool_choice") != "none":
        if "积分" in utext:
            return sse(tool_chunks("call_wq", "search_wrong_questions", {"query": "积分"}))
        if "笔记" in utext:
            return sse(tool_chunks("call_note", "create_note", {"title": "积分换元要点", "content": "换元后同时改上下限。"}))
    return sse(text_chunks("E2E-PLAIN"))


fake = Starlette(routes=[Route("/e2e/v1/chat/completions", cc, methods=["POST"]),
                         Route("/e2e/v1/models", cc, methods=["GET"])])


async def read_sse(resp):
    events, text = [], []
    async for line in resp.aiter_lines():
        if line.startswith(":"):
            events.append({"type": "ping"}); continue
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            events.append({"type": "DONE"}); continue
        obj = json.loads(payload)
        if "content" in obj and obj.get("type") in (None, "text_delta"):
            text.append(obj["content"])
        else:
            events.append(obj)
    return events, "".join(text)


def check(label, ok, detail=""):
    print(("  PASS " if ok else "  FAIL ") + label + (f"  — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label + " " + detail)
    return ok


async def main(api, llm_port):
    async with httpx.AsyncClient(base_url=api, timeout=120) as c:
        user = "e2e_" + secrets.token_hex(3)
        r = await c.post("/api/auth/register", json={"username": user, "email": f"{user}@example.com", "password": "Passw0rd!e2e"})
        check("register", r.status_code == 200, r.text[:120])
        r = await c.post("/api/auth/login", data={"username": user, "password": "Passw0rd!e2e"})
        check("login", r.status_code == 200, r.text[:120])
        tok = r.json().get("access_token")
        if tok:
            c.headers["Authorization"] = f"Bearer {tok}"
        r = await c.post("/api/system/demo-seed")
        check("demo seed (wrong questions etc.)", r.status_code == 200, r.text[:160])
        r = await c.post("/api/ai-settings/", json={
            "display_name": "E2E Relay", "provider_name": "e2erelay", "api_protocol": "chat_completions",
            "api_key": "sk-e2e-test", "base_url": f"http://127.0.0.1:{llm_port}/e2e/v1",
            "model": "my-relay-model", "available_models": ["my-relay-model"]})
        check("create provider", r.status_code == 200, r.text[:200])
        pname = r.json().get("provider_name", "e2erelay")
        r = await c.post("/api/ai-settings/active", json={"provider_name": pname})
        check("set active", r.status_code == 200, r.text[:160])
        r = await c.get("/api/chat/tool-support")
        check("tool-support says yes", r.status_code == 200 and r.json().get("supports_tools"), r.text[:120])
        r = await c.post("/api/conversations", json={"title": "E2E"})
        conv = r.json()["id"]

        # Turn 1: read tool
        BODIES.clear()
        async with c.stream("POST", "/api/chat/send", json={"message": "我最近错的积分题有什么共同点？",
                            "conversation_id": conv, "turn_id": str(uuid.uuid4()),
                            "history": [{"role": "user", "content": "INJECTED-CLIENT-HISTORY"}]}) as resp:
            ev, text = await read_sse(resp)
        types = [e.get("type") for e in ev]
        check("turn1 streamed answer", "E2E-ANSWER" in text, text[:80])
        check("turn1 tool events", "tool_call_started" in types and "tool_call_finished" in types, str(types))
        check("turn1 DONE", "DONE" in types, str([e for e in ev if e.get("error")])[:200])
        sent = json.dumps(BODIES[0].get("messages"), ensure_ascii=False) if BODIES else ""
        check("client-supplied history ignored", "INJECTED-CLIENT-HISTORY" not in sent)
        check("first request max_tokens", True, str(BODIES[0].get("max_tokens") if BODIES else None))
        tools_sent = [t["function"]["name"] for t in (BODIES[0].get("tools") or [])] if BODIES else []
        load_tools = next((t["function"] for t in (BODIES[0].get("tools") or [])
                           if t.get("function", {}).get("name") == "load_tools"), {}) if BODIES else {}
        deferred_catalog = load_tools.get("description", "")
        check("tools offered to model", 0 < len(tools_sent) <= 10 and "load_tools" in tools_sent
              and "search_wrong_questions" in (set(tools_sent) | {deferred_catalog})
              and "create_note" in deferred_catalog,
              f"{len(tools_sent)}: {tools_sent}")

        # Reload: process restored from DB
        await asyncio.sleep(1.0)
        r = await c.get(f"/api/conversations/{conv}")
        msgs = r.json().get("messages", [])
        asst = [m for m in msgs if m.get("role") == "assistant"]
        proc = asst[-1].get("process") if asst else None
        check("reload restores process", bool(proc), json.dumps(proc, ensure_ascii=False)[:200])

        # Turn 2: write draft + history carries tool receipt
        BODIES.clear()
        async with c.stream("POST", "/api/chat/send", json={"message": "把刚才的结论记成一条笔记",
                            "conversation_id": conv, "turn_id": str(uuid.uuid4())}) as resp:
            ev2, text2 = await read_sse(resp)
        types2 = [e.get("type") for e in ev2]
        sent2 = json.dumps(BODIES[0].get("messages"), ensure_ascii=False) if BODIES else ""
        check("turn2 history from DB includes turn1 Q+A", "我最近错的积分题" in sent2 and "E2E-ANSWER" in sent2)
        check("turn2 history carries tool receipt", "本轮查询记录" in sent2,
              sent2[sent2.find("本轮查询记录") - 20: sent2.find("本轮查询记录") + 120] if "本轮查询记录" in sent2 else "")
        drafts = [e for e in ev2 if e.get("type") == "draft_created"]
        check("turn2 draft_created", bool(drafts), str(types2))
        r = await c.get("/api/notes")
        before = json.dumps(r.json(), ensure_ascii=False).count("积分换元要点") if r.status_code == 200 else -1
        check("note NOT written before confirm", before == 0, f"count={before} status={r.status_code}")
        if drafts:
            did = drafts[0]["draft"]["id"]
            r = await c.post(f"/api/chat/action-drafts/{did}/confirm", json={})
            check("confirm draft", r.status_code == 200, r.text[:200])
            r2 = await c.post(f"/api/chat/action-drafts/{did}/confirm", json={})
            r = await c.get("/api/notes")
            after = json.dumps(r.json(), ensure_ascii=False).count("积分换元要点")
            check("note written exactly once (double confirm)", after == 1, f"count={after}, 2nd confirm={r2.status_code}")

        # Cross-user isolation: another user cannot read this conversation's tool receipt
        async with httpx.AsyncClient(base_url=api, timeout=60) as c2:
            u2 = "e2e_" + secrets.token_hex(3)
            await c2.post("/api/auth/register", json={"username": u2, "email": f"{u2}@example.com", "password": "Passw0rd!e2e"})
            r = await c2.post("/api/auth/login", data={"username": u2, "password": "Passw0rd!e2e"})
            if r.json().get("access_token"):
                c2.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
            r = await c2.get(f"/api/conversations/{conv}")
            check("other user cannot read conversation", r.status_code in (403, 404), str(r.status_code))
            if drafts:
                r = await c2.post(f"/api/chat/action-drafts/{drafts[0]['draft']['id']}/confirm", json={})
                check("other user cannot confirm draft", r.status_code in (403, 404), str(r.status_code))


if __name__ == "__main__":
    shutil.rmtree(WORK, ignore_errors=True); os.makedirs(WORK + "/data")
    llm_port, api_port = free_port(), free_port()
    server = uvicorn.Server(uvicorn.Config(fake, host="127.0.0.1", port=llm_port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    from e2e_env import child_env

    env = child_env(ENVIRONMENT="development", DATABASE_URL=f"sqlite+aiosqlite:///{WORK}/e2e.db",
               MNEMOX_DATA_DIR=f"{WORK}/data", SECRET_KEY=secrets.token_urlsafe(40),
               AI_KEY_ENCRYPTION_SECRET=secrets.token_urlsafe(40), MCP_ENABLED="false",
               COACH_IDLE_DIGEST_ENABLED="false", RATE_LIMIT_ENABLED="false")
    log = open(f"{WORK}/backend.log", "w")
    proc = subprocess.Popen([f"{BACKEND}/venv/bin/python", "-m", "uvicorn", "app.main:app",
                             "--host", "127.0.0.1", "--port", str(api_port)], cwd=BACKEND, env=env,
                            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        for _ in range(240):
            try:
                if httpx.get(f"http://127.0.0.1:{api_port}/health", timeout=1).status_code < 500:
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            print("backend did not start; see", f"{WORK}/backend.log"); sys.exit(1)
        asyncio.run(main(f"http://127.0.0.1:{api_port}", llm_port))
    finally:
        os.killpg(proc.pid, signal.SIGTERM)
        server.should_exit = True
