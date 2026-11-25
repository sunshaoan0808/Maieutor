"""Build and photograph the beta locally with a disposable synthetic workspace."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
OUTPUT = ROOT / "docs/assets/beta-20261124"
FRAMES = ("today", "roadmap", "practice", "evidence", "coach")
MATERIAL_TITLE = "读懂地图：经纬度入门"
MATERIAL = """# 读懂地图：经纬度入门

## 经纬线
纬度以赤道为零度，描述南北位置。纬线沿东西方向延伸。
经度以本初子午线为零度，描述东西位置。经线连接南北两极。

## 读坐标
先识别 N/S（北纬/南纬），再识别 E/W（东经/西经）。
例如，北纬 30°、东经 120° 位于北半球和东半球。
"""
OUTLINE = """## 认识经纬网
- 找到赤道与本初子午线
- 分辨纬度与经度
## 用坐标定位
- 根据 N/S、E/W 判断半球
- 在地图上标出城市坐标
## 独立验收
- 解释经纬线的方向
- 用一道新题检验理解
"""


async def seed(password: str) -> None:
    from datetime import timedelta
    import json

    from app.auth import hash_password
    from app.database import async_session_maker, close_db, init_db
    from app.models.chat import ChatConversation, ChatMessage
    from app.models.daily_plan import DailyPlan
    from app.models.goal import Goal, Task
    from app.models.material import Chapter, Material
    from app.models.note import Note, NoteLink
    from app.models.user import User
    from app.services.roadmap_canvas_service import import_canvas
    from app.services.roadmap_version_service import confirm_draft
    from app.utils.utc import utc_now_db, utc_today

    await init_db()
    async with async_session_maker() as db:
        today = utc_today()
        user = User(id=1, username="test", email="test@example.test",
                    hashed_password=hash_password(password), locale="zh-CN", is_active=True)
        material = Material(id=1, user_id=1, title=MATERIAL_TITLE, file_type="md",
                            content=MATERIAL, content_status="extracted",
                            content_hash=hashlib.sha256(MATERIAL.encode()).hexdigest())
        db.add(user)
        await db.flush()
        db.add(material)
        await db.flush()
        db.add_all([
            Chapter(id=1, material_id=1, title="经纬线", content=MATERIAL.split("## 读坐标")[0], order_index=1),
            Chapter(id=2, material_id=1, title="读坐标", content=MATERIAL.split("## 读坐标")[1].strip(), order_index=2),
            Goal(id=1, user_id=1, material_id=1, title="看懂地图上的经纬度",
                 description="能用经纬度判断位置，并向同伴解释经线、纬线与半球的关系。",
                 status="active", deadline=today + timedelta(days=14)),
            ChatConversation(id=1, user_id=1, title="为什么纬线延伸方向和纬度不同？", is_pinned=True),
        ])
        await db.flush()

        draft = await import_canvas(db, 1, 1, OUTLINE, "general", False)
        await confirm_draft(
            db, 1, draft["id"], expected_revision=draft["revision"], preview_hash=draft["preview_hash"],
            auto_shift_unlocked=False, direction_change_acknowledged=False,
        )
        # Preserve the roadmap's own generated tasks. Add separately identified study records.
        db.add_all([
            Task(id=101, goal_id=1, chapter_id=1, title="分辨纬度与经度", task_type="practice",
                 description="独立判断：哪一个量描述南北位置？", status="pending", planned_date=today,
                 estimated_minutes=15),
            Task(id=102, goal_id=1, chapter_id=1, title="找到赤道与本初子午线", task_type="learn",
                 status="completed", planned_date=today, completed_at=utc_now_db() - timedelta(minutes=55)),
            Task(id=103, goal_id=1, chapter_id=2, title="根据坐标判断半球", task_type="review",
                 status="pending", planned_date=today + timedelta(days=1)),
            DailyPlan(user_id=1, date=today.isoformat(), task_ids=json.dumps([101, 102]),
                      content="## 本日目标\n区分经纬线的延伸方向与经纬度描述的位置。"),
            Note(id=1, user_id=1, material_id=1, chapter_id=1, title="经纬度辨析笔记",
                 content="纬线向东西延伸，但纬度描述南北位置。\n\n判断时先找零度基准，再看离基准的方向。",
                 tags=json.dumps(["地理", "经纬度"], ensure_ascii=False), note_type="summary"),
            ChatMessage(conversation_id=1, role="user", content="纬线明明是横着画的，为什么纬度表示南北位置？"),
            ChatMessage(conversation_id=1, role="assistant", content=(
                "可以先把**线延伸的方向**和**你量距离的方向**分开。\n\n"
                "想象你沿赤道往东走。你一直留在同一条纬线上，离赤道的纬度是多少？"
                "如果改成往正北走，哪个量会改变？\n\n"
                "试着用一句话说清这两种走法的区别，再拿北纬 30°、东经 120° 的坐标验证。"
            )),
        ])
        await db.flush()
        db.add(NoteLink(note_id=1, link_type="task", link_id=101))
        await db.commit()
    await close_db()


def serve() -> None:
    # This internal entry point accepts only the isolated workspace created below.
    work = Path.cwd().resolve()
    if (work.parent != ROOT or not work.name.startswith(".beta-showcase-")
            or os.environ.get("ENVIRONMENT") != "test"
            or os.environ.get("DATABASE_URL") != f"sqlite+aiosqlite:///{work}/showcase.db"):
        raise SystemExit("Expected the disposable beta screenshot workspace")
    import base64
    from datetime import timedelta
    import json

    import httpx
    from app.main import app
    from app.services import outcome_attempt_service, outcome_service, task_completion
    from app.utils.utc import utc_now_db, utc_today

    clock = work / "elapsed-days"

    def elapsed() -> timedelta:
        return timedelta(days=int(clock.read_text()) if clock.exists() else 0)

    outcome_service.utc_today = lambda: utc_today() + elapsed()
    task_completion.utc_now_db = lambda: utc_now_db() + elapsed()
    outcome_attempt_service.utc_now_db = lambda: utc_now_db() + elapsed()
    async def run() -> None:
        protocol = sys.stdout
        sys.stdout = sys.stderr
        await seed(os.environ.pop("BETA_SHOWCASE_PASSWORD"))
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://127.0.0.1",
        ) as client:
            while line := await asyncio.to_thread(sys.stdin.buffer.readline):
                request = json.loads(line)
                # Keep browser cookie behavior independent of httpx's shared jar.
                client.cookies.clear()
                response = await client.request(
                    request["method"], request["path"], headers=request["headers"],
                    content=base64.b64decode(request["body"]),
                )
                headers = [(name, value) for name, value in response.headers.multi_items()
                           if name not in {"content-encoding", "content-length", "transfer-encoding"}]
                print(json.dumps({
                    "id": request["id"], "status": response.status_code, "headers": headers,
                    "body": base64.b64encode(response.content).decode("ascii"),
                }), file=protocol, flush=True)

    asyncio.run(run())


def capture() -> None:
    if not (FRONTEND / "node_modules/playwright").is_dir():
        raise SystemExit("Install the frontend dependencies before capturing")
    node = shutil.which("node")
    if not node:
        raise SystemExit("Node.js is required")

    with TemporaryDirectory(prefix=".beta-showcase-", dir=ROOT) as directory:
        work = Path(directory)
        password = secrets.token_urlsafe(30)
        # Intentionally do not inherit .env settings, proxy configuration, or provider credentials.
        env = {
            "PATH": os.environ.get("PATH", os.defpath), "HOME": directory,
            "PYTHONPATH": str(BACKEND), "PYTHONDONTWRITEBYTECODE": "1", "ENVIRONMENT": "test",
            "DATABASE_URL": f"sqlite+aiosqlite:///{work}/showcase.db",
            "MNEMOX_DATA_DIR": str(work / "data"), "SECRET_KEY": secrets.token_urlsafe(48),
            "BETA_SHOWCASE_PASSWORD": password, "RAG_ENABLED": "false", "MCP_ENABLED": "false",
            "AGENT_RUNTIME_SCHEDULER_ENABLED": "false", "COACH_IDLE_DIGEST_ENABLED": "false",
            "MEMORY_SEMANTIC_ENABLED": "false", "MEMORY_CONSOLIDATION_ENABLED": "false",
            "OUTBOX_WORKER_ENABLED": "false", "UNDERSTANDING_ENABLED": "false",
            "EXTERNAL_CONNECTOR_INGEST_ENABLED": "false", "EXTERNAL_CONNECTOR_WORKER_ENABLED": "false",
            "OBSIDIAN_SCHEDULE_ENABLED": "false",
        }
        browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / ".cache/ms-playwright"))
        browser_env = {
            **env, "LANG": "C.UTF-8", "XDG_CACHE_HOME": str(work / "cache"), "TZ": "UTC",
            "PLAYWRIGHT_BROWSERS_PATH": browsers, "BETA_SHOWCASE_DIR": directory,
            "BETA_SHOWCASE_PYTHON": sys.executable, "BETA_SHOWCASE_FIXTURE": __file__,
        }
        subprocess.run([node, "scripts/capture-beta-showcase.mjs"], cwd=FRONTEND,
                       env=browser_env, check=True, timeout=180)
        frames = [work / f"{name}.png" for name in FRAMES]
        if any(not frame.is_file() or frame.stat().st_size < 10_000 for frame in frames):
            raise RuntimeError("The browser did not capture all five populated screens")
        OUTPUT.mkdir(parents=True, exist_ok=True)
        for frame in frames:
            frame.replace(OUTPUT / frame.name)
    print(f"Captured {len(FRAMES)} screens in {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-server", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fixture_server:
        serve()
    else:
        capture()
