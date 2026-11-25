"""Disposable real-HTTP learning acceptance. Scripted model output is not quality evidence."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from datetime import date
from collections import defaultdict

def guard():
    from app.config import settings
    from sqlalchemy.engine import make_url
    url = make_url(settings.DATABASE_URL)
    folder = Path(url.database or "").resolve().parent
    if (os.environ.get("MNEMOX_FEEDBACK_ACCEPTANCE") != "1" or settings.ENVIRONMENT != "test"
            or url.drivername != "sqlite+aiosqlite" or not folder.name.startswith("feedback-real-")
            or Path(url.database).name != "acceptance.db"):
        raise RuntimeError("Refusing to run outside a disposable feedback acceptance database")

async def seed(username):
    guard()
    if not username.startswith("feedback_e2e_"):
        raise RuntimeError("Only synthetic users are accepted")
    import app.main
    from sqlalchemy import select
    from app.database import async_session_maker, engine
    from app.models.user import User
    from app.models.material import Material, Chapter
    from app.models.goal import Goal, Task
    from app.models.concept import Concept, ConceptLink
    from app.models.learning_event import LearningEvent
    async with async_session_maker.begin() as db:
        user = await db.scalar(select(User).where(User.username == username))
        if not user:
            raise RuntimeError("Register the test user first")
        content = "An index can reduce scanned rows. A low-selectivity query may read most rows, so a table scan may be faster."
        material = Material(user_id=user.id, title="Index practice", content=content, content_hash="feedback-fixture-v1")
        db.add(material); await db.flush()
        chapter = Chapter(material_id=material.id, title="Index selectivity", content=content,
                          source_start=0, source_end=len(content))
        goal = Goal(user_id=user.id, material_id=material.id, title="Explain database indexes")
        db.add_all([chapter, goal]); await db.flush()
        task = Task(goal_id=goal.id, chapter_id=chapter.id, title="Explain when an index helps",
                    task_type="learn", status="pending", planned_date=date.today())
        concept = Concept(user_id=user.id, name="Index selectivity", name_normalized="index selectivity", review_status="confirmed")
        db.add_all([task, concept]); await db.flush()
        db.add(ConceptLink(user_id=user.id, concept_id=concept.id, target_type="chapter", target_id=chapter.id))
        result = {"material_id":material.id,"chapter_id":chapter.id,"task_id":task.id,"concept_id":concept.id}
    await engine.dispose()
    return result

async def initialize():
    guard()
    import app.main
    from app.database import engine, Base
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    await engine.dispose()

def serve(port):
    guard()
    from app.config import settings
    # The production validator substitutes a default for blank environment values.
    # Disable only the update checker after the disposable-test guard has passed.
    settings.APP_UPDATE_MANIFEST_URL = ""
    from sqlalchemy import select
    from app.ai.factory import AIProviderFactory
    from app.models.concept import Concept
    import httpx
    calls = defaultdict(lambda: defaultdict(int))
    async def factory(db=None, user_id=None, scenario=None, **kwargs):
        cid = await db.scalar(select(Concept.id).where(Concept.user_id == user_id).order_by(Concept.id).limit(1))
        class Provider:
            provider_name = "isolated-scripted"
            model = "feedback-acceptance-v1"
            async def chat(self, messages, **options):
                prompt = messages[0]["content"]
                if scenario == "output_evaluate":
                    calls[user_id]["evaluation"] += 1
                    correct = calls[user_id]["evaluation"] > 1
                    return json.dumps({"score":85 if correct else 45, "verdict":"通过" if correct else "需改进",
                        "strengths":["Mentions scanned rows"], "gaps":[] if correct else ["Explain low selectivity"],
                        "next_actions":["Try an application question"],
                        "concepts":[{"name":"Index selectivity","verdict":"covered" if correct else "wrong"}]})
                if "Create exactly THREE" in prompt:
                    calls[user_id]["generation"] += 1
                    run = calls[user_id]["generation"]
                    return json.dumps({"questions":[{"index":i,"question":f"Scenario {run}.{i}: when could a table scan help?",
                        "reference_answer":"Low selectivity can make an index less useful.","concept_id":cid} for i in range(3)]})
                if "Assess these three answers" in prompt:
                    calls[user_id]["grading"] += 1
                    correct = calls[user_id]["grading"] > 1
                    return json.dumps({"feedback":"Check the selectivity condition.", "items":[
                        {"index":i,"verdict":"correct" if correct else "partial","score":100 if correct else 50,
                         "explanation":"Check how many rows the query matches."} for i in range(3)]})
                raise RuntimeError("Unexpected model scenario in acceptance")
        return Provider()
    async def reject_network(*args, **kwargs):
        raise RuntimeError("External HTTP is forbidden in isolated feedback acceptance")
    httpx.AsyncHTTPTransport.handle_async_request = reject_network
    AIProviderFactory.create_provider = staticmethod(factory)
    import uvicorn
    from app.main import app
    uvicorn.run(app,host="127.0.0.1",port=port,lifespan="off",log_level="warning")

if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--seed")
    parser.add_argument("--port",type=int,default=18194)
    args=parser.parse_args()
    if args.seed:
        print(json.dumps(asyncio.run(seed(args.seed))))
    else:
        asyncio.run(initialize())
        serve(args.port)
