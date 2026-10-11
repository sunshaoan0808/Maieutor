"""AI first-pass review + offline human spot checks of an existing RAG report.

The default offline mode makes no model calls. --mode ai explicitly calls an
owned provider. Source datasets, business records and human scores are unchanged.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models
from app.ai.factory import AIProviderFactory
from app.config import settings
from app.services.context_builder import estimate_tokens
from app.services.rag_ai_review import (
    JUDGE_PROMPT, POLICY_VERSION, PROMPT_SHA256, apply_spot_checks, automatic_checks,
    build_audit_plan, case_fingerprint, judge_payload, parse_judgement,
    render_audit_html, review_summary,
)


def atomic_write(path, text):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".rag-review-", dir=target.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(text)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_report(args, report):
    report["audit_plan"] = build_audit_plan(report["cases"], sample_rate=args.sample_rate,
        min_samples=args.min_samples, seed=args.seed)
    report["ai_review_summary"] = review_summary(report)
    # Keep the original evaluation status/verdict. This additional state cannot
    # upgrade smoke, provisional labels, failed generation or a partial audit.
    summary = report["ai_review_summary"]
    if summary["calibration_required"]:
        report["review_status"] = "calibration_required"
    elif summary["spot_checks"]["reviewed"]:
        report["review_status"] = "spot_checks_recorded"
    elif summary["ai_reviewed"]:
        report["review_status"] = "ai_reviewed_requires_spot_check"
    else:
        report["review_status"] = "awaiting_ai_review"
    atomic_write(args.output, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    atomic_write(args.html or args.output.with_suffix(".html"), render_audit_html(report))


async def run(args):
    report = json.loads(args.report.read_text())
    rows = report.get("cases")
    if not isinstance(rows, list) or not rows or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("nonempty_unique_report_cases_required")
    if args.review_decisions:
        apply_spot_checks(report, json.loads(args.review_decisions.read_text()))
    if args.mode == "offline":
        save_report(args, report)
        return report
    if not args.user_id:
        raise ValueError("ai_review_requires_owned_user_id")
    provider, engine = None, None
    run_record = {"started_at": datetime.now(timezone.utc).isoformat(),
        "policy_version": POLICY_VERSION, "prompt_sha256": PROMPT_SHA256,
        "status": "starting", "calls": [], "estimated_input_tokens": 0,
        "budgets": {key: getattr(args, key) for key in (
            "max_model_calls", "max_input_tokens", "max_output_tokens", "timeout_seconds")}}
    report.setdefault("ai_review_runs", []).append(run_record)
    try:
        engine = create_async_engine(settings.DATABASE_URL)
        async with async_sessionmaker(engine)() as db:
            provider = await AIProviderFactory.create_provider(db=db, user_id=args.user_id,
                provider_name=args.provider_name, model=args.model,
                scenario=None if args.provider_name else "chat_main")
        provider.max_output_tokens = min(provider.max_output_tokens, args.max_output_tokens)
        run_record["judge_model"] = provider.model
        run_record["judge_protocol"] = provider.api_protocol
        answer_model = report.get("configuration", {}).get("answer_model")
        run_record["same_model_as_answer"] = provider.model == answer_model if answer_model else None
        run_record["different_model_does_not_prove_independence"] = True
        if args.preflight:
            run_record["status"] = "configuration_ready_remote_not_tested"
            return report
        for row in rows:
            row["automatic_checks"] = automatic_checks(row)
            review = {"status": "not_eligible", "case_sha256": case_fingerprint(row),
                "model": provider.model, "protocol": provider.api_protocol,
                "prompt_sha256": PROMPT_SHA256, "policy_version": POLICY_VERSION}
            row["ai_review"] = review
            if not row["automatic_checks"]["judge_eligible"]:
                save_report(args, report)
                continue
            payload = json.dumps(judge_payload(row), ensure_ascii=False)
            input_tokens = estimate_tokens(JUDGE_PROMPT + payload) + 64
            if (len(run_record["calls"]) >= args.max_model_calls or
                    run_record["estimated_input_tokens"] + input_tokens > args.max_input_tokens):
                review["status"] = "budget_exhausted"
            elif provider.max_context_tokens and input_tokens + provider.max_output_tokens > provider.max_context_tokens:
                review["status"] = "context_budget_exhausted"
            else:
                call = {"case_id": row["id"], "estimated_input_tokens": input_tokens, "usage": None, "phase": "provider"}
                run_record["calls"].append(call)
                run_record["estimated_input_tokens"] += input_tokens
                review["status"] = "in_progress"
                save_report(args, report)  # Persist attempted calls before dispatch, including timeout/interrupt.
                provider.clear_last_usage()
                started = perf_counter()
                try:
                    result = await asyncio.wait_for(provider.chat(messages=[{"role": "user", "content": payload}],
                        system_prompt=JUDGE_PROMPT, temperature=0), timeout=args.timeout_seconds)
                    call["usage"] = provider.get_last_usage() or None
                    call["phase"] = "validation"
                    review["judgement"] = parse_judgement(result, row)
                    review["status"] = "completed"
                except Exception as exc:
                    review["status"] = "failed"
                    review["failure_reason"] = "invalid_judge_schema_or_evidence" if call["phase"] == "validation" else "provider_call_failed"
                    call["error_type"] = type(exc).__name__
                    # No raw error or failed response: providers may echo credentials/content.
                    call["usage"] = provider.get_last_usage() or None
                finally:
                    call["duration_ms"] = round((perf_counter() - started) * 1000, 3)
            save_report(args, report)
        run_record["status"] = "completed" if all(r["ai_review"]["status"] == "completed" for r in rows) else "partial"
    except Exception as exc:
        run_record.update(status="failed", error_type=type(exc).__name__)
    finally:
        run_record["finished_at"] = datetime.now(timezone.utc).isoformat()
        usages = [call.get("usage") or {} for call in run_record["calls"]]
        costs = [usage.get("configured_cost_usd") for usage in usages]
        run_record["configured_cost_usd"] = sum(costs) if costs and all(c is not None for c in costs) else None
        run_record["cost_is_provider_invoice"] = False
        if provider:
            try:
                await provider.close_extraction()
            except Exception:
                run_record["provider_close_failed"] = True
        if engine:
            await engine.dispose()
        save_report(args, report)
    return report


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--report", required=True, type=Path)
    result.add_argument("--output", required=True, type=Path)
    result.add_argument("--html", type=Path)
    result.add_argument("--mode", choices=("offline", "ai"), default="offline")
    result.add_argument("--user-id", type=int)
    result.add_argument("--provider-name")
    result.add_argument("--model")
    result.add_argument("--preflight", action="store_true")
    result.add_argument("--review-decisions", type=Path)
    result.add_argument("--sample-rate", type=float, default=.1)
    result.add_argument("--min-samples", type=int, default=5)
    result.add_argument("--seed", default="mnemox-audit-v1")
    result.add_argument("--max-model-calls", type=int, default=32)
    result.add_argument("--max-input-tokens", type=int, default=120000)
    result.add_argument("--max-output-tokens", type=int, default=2500)
    result.add_argument("--timeout-seconds", type=float, default=60)
    return result


def main():
    arg_parser = parser()
    args = arg_parser.parse_args()
    if min(args.max_model_calls, args.max_input_tokens, args.max_output_tokens, args.timeout_seconds, args.min_samples) <= 0:
        arg_parser.error("budgets and minimum samples must be positive")
    if not 0 <= args.sample_rate <= 1 or not 0 < args.timeout_seconds <= 300:
        arg_parser.error("sample-rate must be 0..1; timeout-seconds must be 0..300")
    if args.preflight and args.mode != "ai":
        arg_parser.error("--preflight requires --mode ai")
    if args.review_decisions and args.mode != "offline":
        arg_parser.error("import spot checks in offline mode; do not replace AI ratings during import")
    if args.mode == "ai" and not args.user_id:
        arg_parser.error("--mode ai requires --user-id")
    paths = [args.output.resolve(), (args.html or args.output.with_suffix(".html")).resolve()]
    if paths[0] == paths[1] or paths[1] == args.report.resolve():
        arg_parser.error("HTML output must not overwrite a JSON report")
    try:
        report = asyncio.run(run(args))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "review_failed", "error_type": type(exc).__name__}))
        return 1
    latest = report.get("ai_review_runs", [])[-1:] if args.mode == "ai" else []
    print(json.dumps({"output": str(args.output), "html": str(paths[1]), "review_status": report["review_status"],
        "latest_run_status": latest[0]["status"] if latest else "offline",
        "ai_reviewed": report["ai_review_summary"]["ai_reviewed"], "audit_cases": len(report["audit_plan"]["cases"])}, ensure_ascii=False))
    return 1 if latest and latest[0]["status"] in {"failed", "partial"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
