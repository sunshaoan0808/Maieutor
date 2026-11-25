"""Offline public-card acceptance. Originals stay in a temporary directory."""
import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.database import Base
import app.models
from app.models.user import User
from app.services.coach_persona_import_service import check_persona_card, save_persona
from app.services.coach_persona_service import build_coach_persona_prompt
from app.services.chapter_quiz_ai import generate_quiz, grade_quiz

async def main(args):
    root = Path(args.cards_dir)
    index = json.loads((root / "index.json").read_text())
    selected = [int(value) for value in args.indices.split(",")]
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    source = {"chapter_id": 1, "title": "递归", "content": "递归要有终止条件，并在每步缩小问题。", "concepts": []}
    questions = [{"index": i, "question": f"递归示例 {i} 的终止条件是什么？",
                  "reference_answer": "到达最小输入时停止调用。", "concept_id": None} for i in range(3)]
    grades = {"feedback": "检查终止条件。", "items": [
        {"index": i, "verdict": "partial", "score": 50, "explanation": "说明了终止，但没有具体输入。"} for i in range(3)]}
    async def structured_round():
        provider = AsyncMock()
        provider.chat.side_effect = [json.dumps({"questions": questions}), json.dumps(grades)]
        generated = await generate_quiz(provider, source, "Respond in Chinese.")
        graded = await grade_quiz(provider, source, generated, {str(i): "最小输入" for i in range(3)}, "Respond in Chinese.")
        assert len(generated) == len(graded["items"]) == 3
        payload = json.dumps([{"args": call.args, "kwargs": call.kwargs} for call in provider.chat.call_args_list], sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode()).hexdigest()
    rows = []
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        user = User(username="community-card-eval", email="community-cards@eval.invalid", hashed_password="x")
        db.add(user); await db.commit()
        baseline = await structured_round()
        for idx in selected:
            metadata = index[idx]
            raw = (root / f"{idx}.txt").read_text()
            checked = check_persona_card(raw, metadata["name"])
            assert checked["valid"]
            saved = await save_persona(db, user.id, checked, activate=True)
            await db.commit()
            prompt = await build_coach_persona_prompt(db, user.id)
            assert json.dumps(checked["fields"]["description"], ensure_ascii=False)[1:-1] in prompt
            assert await build_coach_persona_prompt(db, user.id, purpose="grading") == ""
            assert await build_coach_persona_prompt(db, user.id, chat_mode="quiz") == ""
            digest = await structured_round()
            assert digest == baseline
            variant = check_persona_card(raw + "\n我会消失。", metadata["name"])
            assert len(variant["removed"]) == len(checked["removed"]) + 1
            assert "我会消失" not in variant["fields"]["description"]
            rows.append({**metadata, "synthetic_distress_variant_removed": True, "source": args.source, "saved_and_activated": True,
                "retained_sentences": checked["retained_sentences"],
                "removed_count": len(checked["removed"]),
                "removed_reasons": sorted({item["reason"] for item in checked["removed"]}),
                "structured_json_schema_passed": True, "structured_request_sha256": digest})
    await engine.dispose()
    report = {"tested_at": "2026-11-11", "mode": "offline, isolated in-memory SQLite",
        "structured_check": "Actual generate_quiz/grade_quiz functions with deterministic provider JSON; request bytes unchanged after import. No paid model calls.",
        "originals_committed": False, "cards": rows}
    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"cards": len(rows), "all_passed": True, "removed_counts": [r["removed_count"] for r in rows]}))

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cards-dir", required=True)
    parser.add_argument("--indices", default="8,12,13,16,17")
    parser.add_argument("--source", default="https://aigengtu.com/persona")
    parser.add_argument("--output", required=True)
    asyncio.run(main(parser.parse_args()))
