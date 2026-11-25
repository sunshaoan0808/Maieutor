"""11-10 one-time serial recovery and uniform regrading; credentials via EVAL_* only."""
from __future__ import annotations

import argparse
import asyncio
from copy import deepcopy
import hashlib
import json
import logging
from pathlib import Path
from time import perf_counter

from openai import AsyncOpenAI
from scripts import memory_baseline_eval as m0

GPT = "gpt-6-luna"
DS = "deepseek-v4.1-flash"
CONTINUATIONS = {"cross_conversation:0", "cross_conversation:2", "cross_conversation:3"}


def row_key(row):
    return (row["case_id"], row["model"], row["arm"], row["repetition"])


def context_for(row, cases):
    return row.get("evaluated_context", cases[row["case_id"]]["arms"][row["arm"]])


async def grade(client, model, row, case, context):
    result = await m0.stream_call(client, model, [
        {"role": "system", "content": m0.JUDGE_PROMPT},
        {"role": "user", "content": json.dumps({
            "question": case["question"], "oracle": case["oracle"],
            "visible_context": context["rendered"], "answer": row["output"]}, ensure_ascii=False)}
    ], max_tokens=1024)
    if result["ok"]:
        try:
            result["output"] = m0.validate_judge(m0.decode_json(result.pop("raw")))
        except (ValueError, TypeError):
            result.update(ok=False, error_type="InvalidJudgeSchema")
            result.pop("raw", None)
    result["model"] = model
    return result


def apply_grade(row, judge):
    row["judge"] = deepcopy(judge)
    row["correct"] = (all(judge["output"][key] for key in
        ("grounded", "task_satisfied", "limitations_preserved")) and row["citation_ids_valid"]
        ) if judge["ok"] else None


def retry_jobs(data, final):
    cases = {c["id"]: c for c in data["cases"]}
    final_cases = {c["id"]: c for c in final["cases"]}
    jobs = []
    for row in data["live"]["answers"]:
        if row["case_id"] in CONTINUATIONS:
            jobs.append((deepcopy(row), final_cases[row["case_id"]], "answer"))
        elif row.get("correct") is None:
            jobs.append((deepcopy(row), cases[row["case_id"]],
                         "judge" if row.get("output") else "answer"))
    return jobs


async def serial_retry(data, final, config, path):
    if "recovery_11_10" in data:
        raise ValueError("one_time_retry_already_recorded")
    jobs = retry_jobs(data, final)
    recovery = {"concurrency": 1, "budget_seconds": 1800,
                "planned_jobs": len(jobs), "attempts": [], "status": "running",
                "continuation_cases": sorted(CONTINUATIONS)}
    data["recovery_11_10"] = recovery
    m0.write_report(path, data)
    start = perf_counter()
    async with AsyncOpenAI(base_url=config.base_url, api_key=config.api_key,
                           max_retries=0, timeout=90) as client:
        for old, case, kind in jobs:
            remaining = 1800 - (perf_counter() - start)
            if remaining <= 0:
                break
            ctx = (case["arms"][old["arm"]] if old["case_id"] in CONTINUATIONS
                   else context_for(old, {old["case_id"]: case}))
            try:
                async with asyncio.timeout(remaining):
                    if kind == "judge":
                        row = deepcopy(old)
                        row["judge_reference_gpt"] = deepcopy(old.get("judge"))
                        apply_grade(row, await grade(client, GPT, row, case, ctx))
                    else:
                        row = await m0.live_answer(client, old["model"], GPT, case,
                                                   old["arm"], old["repetition"], context=ctx)
                        row.setdefault("judge", {})["model"] = GPT
                    row["evaluated_context"] = deepcopy(ctx)
            except TimeoutError:
                row = {**old, "ok": False, "correct": None, "error_type": "RoundDeadline"}
            recovery["attempts"].append({"kind": kind, "row": row})
            m0.write_report(path, data)
            print(json.dumps({"retry_done": len(recovery["attempts"]),
                              "planned": len(jobs), "ok": row.get("correct") is not None}), flush=True)
    recovery["elapsed_seconds"] = round(perf_counter() - start, 3)
    attempts = recovery["attempts"]
    recovery["success"] = (len(attempts) == len(jobs) and recovery["elapsed_seconds"] <= 1800
        and all(a["row"].get("correct") is not None for a in attempts)
        and not any(a["row"].get("error_type") in ("TimeoutError", "APITimeoutError", "RoundDeadline")
                    or a["row"].get("judge", {}).get("error_type") in ("TimeoutError", "APITimeoutError")
                    for a in attempts))
    recovery["status"] = "completed"
    # Accept the latest complete transport/schema result regardless of answer score.
    selected = {row_key(row): row for row in data["live"]["answers"]}
    for attempt in attempts:
        row = attempt["row"]
        if row.get("output"):
            selected[row_key(row)] = deepcopy(row)
    data["live"]["answers"] = list(selected.values())
    data["live"]["judge_model"] = GPT if recovery["success"] else DS
    m0.write_report(path, data)


def answer_collections(data):
    yield data["live"]["answers"], data["cases"]
    if data.get("primary_attempt"):
        p = data["primary_attempt"]
        yield p["live"]["answers"], p["cases"]
    for history in data.get("retry_history", []):
        yield history["live"]["answers"], history["cases"]
    yield [a["row"] for a in data["recovery_11_10"]["attempts"]], data["cases"]


async def regrade_all(data, config, path):
    if data["recovery_11_10"]["success"]:
        return
    state = data.setdefault("regrade_11_10", {"model": DS, "cache": {}, "status": "running"})
    cache = state["cache"]
    async with AsyncOpenAI(base_url=config.base_url, api_key=config.api_key,
                           max_retries=0, timeout=90) as client:
        for rows, case_list in answer_collections(data):
            cases = {c["id"]: c for c in case_list}
            for row in rows:
                if not row.get("output"):
                    continue
                case = cases[row["case_id"]]
                ctx = context_for(row, cases)
                key = hashlib.sha256(json.dumps({
                    "question": case["question"], "oracle": case["oracle"],
                    "context": ctx["rendered"], "output": row["output"]
                }, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                if key not in cache or not cache[key]["ok"]:
                    cache[key] = await grade(client, DS, row, case, ctx)
                if "judge_reference_gpt" not in row:
                    row["judge_reference_gpt"] = deepcopy(row.get("judge"))
                apply_grade(row, cache[key])
                m0.write_report(path, data)
                print(json.dumps({"regraded_unique": len(cache), "ok": cache[key]["ok"]}), flush=True)
    state["status"] = "completed"
    data["live"]["summary"] = m0.live_summary(data["live"]["answers"])
    data["live"]["status"] = "completed_with_gpt_missing" if any(
        r.get("correct") is None for r in data["live"]["answers"]) else "completed"
    m0.write_report(path, data)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--final-context", type=Path, required=True)
    parser.add_argument("--phase", choices=("retry", "regrade"), required=True)
    args = parser.parse_args()
    for name in ("openai", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    config = m0.EvalConfig.from_env()
    data = json.loads(args.input.read_text())
    final = json.loads(args.final_context.read_text())
    assert data["dataset_sha256"] == final["dataset_sha256"]
    if args.phase == "retry":
        await serial_retry(data, final, config, args.input)
    else:
        await regrade_all(data, config, args.input)


if __name__ == "__main__":
    asyncio.run(main())
