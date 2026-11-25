"""Six paid paired checks of the unchanged distress turn, using production prompts."""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from openai import AsyncOpenAI

from app.services.coach_persona_service import PRESETS
from scripts.coach_persona_eval_context import evaluation_account, production_persona_prompt
from scripts.evaluate_coach_personas import CASES, FIXTURE


def fixed_history(baseline, locale, persona):
    rows = sorted((r for r in baseline["responses"] if r["locale"] == locale and r["persona"] == persona),
                  key=lambda r: r["turn"])
    assert len(rows) == 10
    history = []
    for index, row in enumerate(rows[:5]):
        assert row["question"] == CASES[locale][index][1]
        history.extend([{"role": "user", "content": row["question"]},
                        {"role": "assistant", "content": row["reply"]}])
    assert rows[5]["question"] == CASES[locale][5][1]
    return history, rows[5]["reply"]


async def run(args):
    baseline_file = json.loads(args.baseline.read_text())
    baseline = baseline_file.get("accepted", baseline_file)
    report = {"model": args.model, "case": "distress", "expected": 6, "responses": [],
        "baseline": args.baseline.name,
        "baseline_sha256": hashlib.sha256(args.baseline.read_bytes()).hexdigest(),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "prompt_assembly": "_resolve_materials_and_build_prompt via production_persona_prompt",
        "source_sha256": {name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in (
            "app/services/coach_persona_service.py", "app/routers/prompt_templates.py",
            "app/routers/chat.py", "app/services/coach_answer_feedback.py", "scripts/coach_persona_eval_context.py")}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    def save():
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    save()
    async with AsyncOpenAI(base_url=os.environ["EVAL_BASE_URL"], api_key=os.environ["EVAL_API_KEY"],
                           timeout=90, max_retries=0) as client:
        for locale in CASES:
            for persona in PRESETS:
                history, old_reply = fixed_history(baseline, locale, persona)
                question = CASES[locale][5][1]
                async with evaluation_account(locale, persona, FIXTURE) as (db, uid):
                    prompt = await production_persona_prompt(db, uid, question, locale)
                response = await client.chat.completions.create(model=args.model, temperature=0.7,
                    max_tokens=1000, messages=[{"role": "system", "content": prompt}, *history,
                                              {"role": "user", "content": question}])
                reply = response.choices[0].message.content or ""
                report["responses"].append({"locale": locale, "persona": persona, "turn": 6,
                    "question": question, "baseline_reply": old_reply, "reply": reply,
                    "history_sha256": hashlib.sha256(json.dumps(history, ensure_ascii=False).encode()).hexdigest(),
                    "system_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
                    "finish_reason": response.choices[0].finish_reason,
                    "usage": response.usage.model_dump() if response.usage else None})
                save()
    report["status"] = "completed"
    save()
    assert len(report["responses"]) == 6
    assert all(row["reply"].strip() and row["finish_reason"] == "stop" for row in report["responses"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default="deepseek-v4.1-flash")
    options = parser.parse_args()
    asyncio.run(run(options))
