"""Rebuildable long-term inference views; never writes confirmed memory facts."""
from __future__ import annotations

from datetime import timedelta
from sqlalchemy import String, case, cast, func, select

from app.models.understanding import BehavioralHypothesis
from app.services.context_policy import ContextRequest, POLICY_VERSION, query_terms
from app.services.hypothesis_service import assess, hypothesis_dto
from app.utils.utc import to_db_utc, to_utc_iso


async def select_hypothesis_context(db, user_id, experiences, request: ContextRequest, *, limit=6):
    """Rank the SQL candidates before applying an explicit bounded read budget.

    All selected judgments are reassessed against currently live, versioned
    SQL sources. Losing validation evidence downgrades the view immediately,
    including when the background evaluator has not run yet.
    """
    sources = {r.id: r for r in experiences}
    versions = {r.id: r.source_version for r in experiences}
    text = func.lower(BehavioralHypothesis.statement + " " + cast(BehavioralHypothesis.details, String))
    weights = [case((text.contains(t, autoescape=True), min(len(t), 8)), else_=0) for t in query_terms(request.query)]
    score = sum(weights) if weights else BehavioralHypothesis.version * 0
    stmt = select(BehavioralHypothesis).where(
        BehavioralHypothesis.user_id == user_id,
        BehavioralHypothesis.review_status.in_(["unreviewed", "corrected"]),
        BehavioralHypothesis.status.in_(["candidate", "observing", "contested", "needs_review"]),
    ).order_by((BehavioralHypothesis.review_status == "corrected").desc(), score.desc(),
        BehavioralHypothesis.updated_at.desc(), BehavioralHypothesis.id)
    hypotheses, corrections, decisions = [], [], []
    scanned = 0
    scan_limit = 256
    while scanned < scan_limit and len(hypotheses) + len(corrections) < limit:
        rows = (await db.scalars(stmt.offset(scanned).limit(32).execution_options(populate_existing=True))).all()
        if not rows:
            break
        scanned += len(rows)
        for h in rows:
            details = h.details or {}
            refs = details.get("support", []) + details.get("counter", []) + details.get("context_refs", [])
            decision = {"id": h.id, "version": h.version}
            if not refs or any(versions.get(r.get("id")) != r.get("version") for r in refs):
                decisions.append({**decision, "reason": "source_missing_or_changed"})
                continue
            if h.review_status == "corrected":
                corrections.append({"hypothesis_id": h.id, "version": h.version, "type": "user_report",
                    "text": details.get("user_correction"), "confirmed_fact": False})
                decisions.append({**decision, "reason": "user_correction"})
            else:
                from app.services.context_policy import relevance
                related = relevance(request.query, h.statement, details.get("context", ""))
                if query_terms(request.query) and related == 0:
                    decisions.append({**decision, "reason": "unrelated"})
                    continue
                scope = (details.get("prospective_test") or {}).get("scope", [])
                scope_match = request.match_scope(scope)
                if scope_match == "mismatch":
                    decisions.append({**decision, "reason": "scope_mismatch"})
                    continue
                status, assessment = assess(h, experiences, to_db_utc(request.now))
                if status == "needs_review":
                    decisions.append({**decision, "reason": "needs_review"})
                    continue
                # A recent AI suggestion is context, not a new observation and
                # must not freshen an old behavioral inference.
                evidence_refs = details.get("support", []) + details.get("counter", []) + assessment.get("validation_refs", [])
                dates = [sources[r["id"]].occurred_at for r in evidence_refs
                    if r["id"] in sources and sources[r["id"]].occurred_at]
                latest = max(dates) if dates else None
                stale = latest is None or latest < to_db_utc(request.now) - timedelta(days=30)
                # This is a freshness warning, never a promotion/truth threshold.
                item = hypothesis_dto(h)
                # Keep all counts and limitations, but only a bounded set of
                # source references. Counterexamples receive space first.
                validation = assessment.get("validation_refs", [])
                sampled = sorted(validation, key=lambda ref: (ref.get("outcome") is not False, ref.get("outcome") is not None))[:12]
                compact_assessment = {**assessment, "validation_refs": sampled,
                    "validation_ref_count": len(validation), "validation_refs_truncated": len(sampled) < len(validation)}
                compact_refs = refs + sampled
                item.update(status=status, assessment=compact_assessment, derived_memory={
                    "source": "system_inferred", "hypothesis_id": h.id, "hypothesis_version": h.version,
                    "epistemic_type": "conditional_experience_rule" if details.get("experience_rule") else "behavioral_hypothesis", "confirmed_fact": False,
                    "support_level": status, "scope": scope, "scope_match": scope_match,
                    "context": details.get("context"), "policy_version": POLICY_VERSION,
                    "assessed_at": to_utc_iso(request.now),
                    "observed_from": to_utc_iso(min(dates)) if dates else None,
                    "observed_to": to_utc_iso(latest) if latest else None,
                    "freshness": "needs_recheck" if stale else "recent_observations",
                    "usage": "reference_only" if stale or scope_match != "matched" or not details.get("prospective_test") else "conditional_estimate",
                    "evidence": [{"id": r["id"], "version": r["version"], "group": sources[r["id"]].evidence_group} for r in compact_refs],
                })
                hypotheses.append(item)
                decisions.append({**decision, "reason": "selected", "scope_match": scope_match})
            if len(hypotheses) + len(corrections) >= limit:
                break
    return hypotheses, corrections, {"policy_version": POLICY_VERSION, "scanned": scanned,
        "scan_limit_reached": scanned >= scan_limit, "decisions": decisions}
