"""Reproducible P02/P03 synthetic capacity probe; never uses the configured DB.

Run from backend with the test SECRET_KEY / DATABASE_URL and --output PATH.
Temporary SQLite fixtures and fake gated tasks only; no provider calls.
"""
from __future__ import annotations
import argparse
import asyncio
from collections import Counter
from datetime import datetime, timedelta
import json
import hashlib
import types
import math
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import event, insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from app.database import Base
from app.main import app  # model registration only; no lifespan
from app.models.user import User
from app.models.material import Material, Chapter
from app.models.goal import Goal, Task
from app.models.question import Question, QuizRecord, WrongQuestion, ReviewSchedule
from app.models.progress import MaterialProfile, OutputEvaluation
from app.models.chat import ChatConversation, ChatMessage
from app.models.memory import ConversationSummary
from app.routers.learning import get_progress_engine, get_learning_dashboard
from app.services.coach_chat_store import load_coach_history, prepare_context_window, CoachContextPlan
from app.services.background_runner import BackgroundTaskRunner

NOW = datetime(2026, 10, 15, 12)
REPEATS = 5


async def seed(engine, materials, turns):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        async def add(model, rows):
            for offset in range(0, len(rows), 500):
                await conn.execute(insert(model), rows[offset:offset+500])
        await add(User, [dict(id=1, username="capacity-synthetic", email="capacity@example.invalid", hashed_password="hash")])
        await add(Material, [dict(id=i, user_id=1, title=f"Textbook {i}", content="x" * 16384, content_status="extracted")
                             for i in range(1, materials+1)])
        await add(MaterialProfile, [dict(material_id=i, is_textbook=True, confidence=.9, source="manual")
                                   for i in range(1, materials+1)])
        await add(Chapter, [dict(id=i, material_id=i, title=f"Chapter {i}", content="c" * 2048, order_index=1, mastery_level=40)
                           for i in range(1, materials+1)])
        await add(Goal, [dict(id=i, user_id=1, material_id=i, title=f"Goal {i}") for i in range(1, materials+1)])
        await add(Question, [dict(id=i, user_id=1, chapter_id=(i-1)//5+1, question_type="choice",
                                 content="Question content", answer="A") for i in range(1, materials*5+1)])
        await add(Task, [dict(id=i, goal_id=(i-1)//3+1, chapter_id=(i-1)//3+1, title=f"Task {i}",
                             task_type="learn", planned_date=NOW.date() if i <= 3 else (NOW-timedelta(days=30)).date(),
                             status="pending", description="t"*256) for i in range(1, materials*3+1)])
        await add(QuizRecord, [dict(question_id=(i-1)//4*5+1, is_correct=i%3!=0, created_at=NOW-timedelta(days=1))
                               for i in range(1, materials*4+1)])
        await add(WrongQuestion, [dict(id=i, user_id=1, question_id=(i-1)//2*5+(i-1)%2+1,
                                      mastery_status="partial", knowledge_point="point",
                                      created_at=NOW-timedelta(days=1)) for i in range(1, materials*2+1)])
        await add(OutputEvaluation, [dict(user_id=1, task_id=(i-1)*3+1, material_id=i,
                                         score=70, output_text="e"*2048, created_at=NOW-timedelta(days=1))
                                     for i in range(1, materials+1)])
        await add(ReviewSchedule, [dict(user_id=1, item_type="question", item_id=i, status="pending",
                                       scheduled_date=NOW-timedelta(days=1), is_archived=False)
                                  for i in range(1, materials*2+1)])
        await add(ChatConversation, [dict(id=1, user_id=1, title="Synthetic long conversation")])
        await add(ChatMessage, [dict(id=i, conversation_id=1, role="user" if i%2 else "assistant",
                                    content="message " + "m"*1024, status="completed", turn_id=f"turn-{(i+1)//2}")
                               for i in range(1, turns*2+1)])
        await add(ConversationSummary, [dict(user_id=1, conversation_id=1, summary="Durable earlier summary",
                                            covers_until_message_id=int(turns*.9)*2)])


def percentile(values, p):
    return sorted(values)[max(0, math.ceil(len(values)*p)-1)]


async def measure_endpoint(engine, sessions, name):
    counter = Counter()
    def sql(*_):
        counter["sql"] += 1
    def loaded(_session, instance):
        counter["orm_rows"] += 1
        counter[type(instance).__name__] += 1
    event.listen(engine.sync_engine, "before_cursor_execute", sql)
    event.listen(AsyncSession.sync_session_class, "loaded_as_persistent", loaded)
    async def invoke():
        async with sessions() as db:
            user = await db.get(User, 1)
            if name == "progress_engine":
                return await get_progress_engine(False, .4, .25, .2, .15, db, user)
            if name == "dashboard":
                return await get_learning_dashboard(db, user)
            history = await load_coach_history(db, 1, 1)
            if name == "coach_history":
                return [message.wire() for message in history]
            plan = CoachContextPlan(effective=10_000_000, fixed=100, extras_cap=0,
                                    tool_tokens=0, compress_at=8_000_000, compact_to=6_000_000)
            wire, system, compressed = await prepare_context_window(
                db, 1, 1, history, {"role": "user", "content": "next"}, "system", None, plan=plan)
            return {"messages": wire, "system": system, "compressed": compressed}
    try:
        await invoke()  # warm up sqlite/page/import caches
        measurements = []
        last_counts = None
        output = None
        for _ in range(REPEATS):
            counter.clear()
            started = time.perf_counter()
            output = await invoke()
            measurements.append((time.perf_counter()-started)*1000)
            last_counts = dict(counter)
        tracemalloc.start()
        await invoke()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        return {"endpoint": name, "repeats": REPEATS,
                "p50_ms": round(statistics.median(measurements), 2),
                "p95_ms": round(percentile(measurements, .95), 2),
                "samples_ms": [round(x, 2) for x in measurements],
                "sql_statements": last_counts.pop("sql", 0),
                "orm_rows": last_counts.pop("orm_rows", 0),
                "orm_rows_by_type": last_counts,
                "response_bytes": len(json.dumps(output, ensure_ascii=False, default=str).encode()),
                "response_sha256": hashlib.sha256(json.dumps(output, ensure_ascii=False, default=str, sort_keys=True).encode()).hexdigest(),
                "python_peak_bytes": peak}
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", sql)
        event.remove(AsyncSession.sync_session_class, "loaded_as_persistent", loaded)


async def measure_backlog(size, *, same_key=False):
    runner = BackgroundTaskRunner("capacity-probe", max_concurrency=4)
    release = asyncio.Event()
    running = peak = completed = 0
    waits = []
    submitted = time.perf_counter()
    async def work():
        nonlocal running, peak, completed
        waits.append((time.perf_counter()-submitted)*1000)
        running += 1
        peak = max(peak, running)
        try:
            await release.wait()
            completed += 1
        finally:
            running -= 1
    tracemalloc.start()
    for i in range(size):
        runner.submit("same" if same_key else i, work)
    await asyncio.sleep(.02)  # give all admitted tasks a scheduling turn
    _, memory = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    pending_at_gate = runner.pending_count
    at_gate = runner.snapshot()
    release.set()
    await runner.drain(timeout=5)
    return {"submitted": size, "same_key": same_key, "concurrency_limit": 4,
            "peak_running": peak, "pending_at_gate": pending_at_gate, "completed": completed,
            "pending_after_drain": runner.pending_count, "python_peak_bytes": memory,
            "telemetry_at_gate": at_gate, "telemetry_after_drain": runner.snapshot(),
            "start_wait_p50_ms": round(statistics.median(waits), 2),
            "start_wait_p95_ms": round(percentile(waits, .95), 2)}


async def measure_shutdown():
    runner = BackgroundTaskRunner("capacity-shutdown", max_concurrency=4)
    release = asyncio.Event()
    started = []
    async def work(index):
        started.append(index)
        await release.wait()
    tasks = [runner.submit(i, lambda i=i: work(i)) for i in range(20)]
    await asyncio.sleep(.01)
    await runner.drain(timeout=0)
    fresh = BackgroundTaskRunner("capacity-after-restart", max_concurrency=4)
    return {"submitted": 20, "started_before_shutdown": len(started),
            "cancelled_on_shutdown": sum(task.cancelled() for task in tasks),
            "new_runner_pending": fresh.pending_count,
            "recovery_contract": "in-process work is not durable; SQL-backed recovery is caller-owned"}


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--scales", default="100,1000")
    parser.add_argument("--learning-snapshot", help="Optional local before-change router source for matched comparison")
    args = parser.parse_args()
    global get_progress_engine, get_learning_dashboard
    source_path = Path(args.learning_snapshot) if args.learning_snapshot else Path(__file__).resolve().parents[1] / "app/routers/learning.py"
    if args.learning_snapshot:
        snapshot = types.ModuleType("app.routers.learning_capacity_snapshot")
        exec(compile(source_path.read_text(), str(source_path), "exec"), snapshot.__dict__)
        get_progress_engine, get_learning_dashboard = snapshot.get_progress_engine, snapshot.get_learning_dashboard
    result = {"environment": {"python": platform.python_version(), "platform": platform.platform(),
                               "cpu_count": os.cpu_count(), "database": "isolated temporary SQLite",
                               "transport": "direct async route/service; no HTTP/network/model",
                               "timing": "5 warm-cache samples; P95 nearest-rank max of five",
                               "memory": "one additional tracemalloc call; timing samples exclude tracing",
                               "rows": "actual ORM instances materialized, excluding scalar aggregates",
                               "learning_source_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest()},
              "p02": [], "p03": []}
    from unittest.mock import patch
    for scale in map(int, args.scales.split(",")):
        with tempfile.TemporaryDirectory(prefix="maieutor-capacity-") as root:
            engine = create_async_engine(f"sqlite+aiosqlite:///{Path(root)/'fixture.sqlite'}")
            await seed(engine, scale, scale)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            block = {"fixture": {"materials": scale, "learning_records": scale*10, "turns": scale,
                                  "messages": scale*2, "summary_covers_messages": int(scale*.9)*2,
                                  "material_body_bytes_each": 16384, "chapter_body_bytes_each": 2048},
                     "results": []}
            with patch.dict(get_learning_dashboard.__globals__, {"utc_now_db": lambda: NOW}), patch(
                "app.services.chapter_mastery_service.utc_now_db", return_value=NOW
            ):
                for name in ("progress_engine", "dashboard", "coach_history", "coach_context"):
                    measured = await measure_endpoint(engine, sessions, name)
                    block["results"].append(measured)
                    print(json.dumps({"scale": scale, **measured}), flush=True)
            result["p02"].append(block)
            await engine.dispose()
    for size in (100, 1000):
        result["p03"].append(await measure_backlog(size))
    result["p03"].append(await measure_backlog(1000, same_key=True))
    result["shutdown"] = await measure_shutdown()
    Path(args.output).write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n")
    print(json.dumps({"p03": result["p03"], "shutdown": result["shutdown"]}), flush=True)

if __name__ == "__main__":
    asyncio.run(main())
