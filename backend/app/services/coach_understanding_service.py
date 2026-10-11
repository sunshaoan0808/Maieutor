"""SQL-only Coach provenance and feedback reassessment; caller owns transactions.

Snapshots contain references/counts, never duplicate hypothesis or evidence text.
Clicks are context only: assess() still admits only eligible domain observations.
"""
from sqlalchemy import select
from app.config import settings
from app.models.learning_event import LearningEvent
from app.models.understanding import BehavioralHypothesis, UnderstandingPreference
from app.services.experience_service import live_experiences, refresh_experiences
from app.services.hypothesis_service import evaluate_all
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db


def assessment_summary(h):
    a = h.assessment or {}
    return {
        'version': h.version, 'status': h.status, 'review_status': h.review_status,
        'support_groups': a.get('support_groups', 0),
        'counter_groups': a.get('counter_groups', 0),
        'unknown_groups': a.get('unknown_groups', 0),
        'reason': a.get('reason'), 'verified': False,
    }


def evidence_refs(h):
    d, a = h.details or {}, h.assessment or {}
    refs = d.get('support', []) + d.get('counter', []) + d.get('context_refs', []) + a.get('validation_refs', [])
    return list({(r['id'], str(r['version'])): {'id': r['id'], 'version': str(r['version'])}
                 for r in refs if r.get('id') and r.get('version')}.values())


async def snapshot_coach_understanding(db, user_id, sources):
    """Freeze only references actually supplied to the generating Coach skill."""
    snapshot = {'schema_version': 1, 'captured_at': to_utc_iso(utc_now_db()),
                'backend': 'sql', 'hypotheses': [], 'omitted_stale': 0}
    pref = await db.get(UnderstandingPreference, user_id)
    if not settings.UNDERSTANDING_ENABLED or not pref or not pref.consume_enabled:
        return {**snapshot, 'reason': 'consumption_disabled'}
    selected = {str(s.get('id')): str(s.get('version')) for s in sources
                if isinstance(s, dict) and s.get('type') in {'hypothesis', 'correction'}}
    if not selected:
        return snapshot
    live, _ = await live_experiences(db, user_id)
    versions = {r.id: r.source_version for r in live}
    rows = (await db.scalars(select(BehavioralHypothesis).where(
        BehavioralHypothesis.user_id == user_id, BehavioralHypothesis.id.in_(list(selected)[:12]),
        BehavioralHypothesis.status.notin_(['deleted', 'withdrawn', 'superseded']),
        BehavioralHypothesis.review_status != 'ignored'))).all()
    for h in rows:
        refs = evidence_refs(h)
        if selected[h.id] != str(h.version) or not refs or any(versions.get(r['id']) != r['version'] for r in refs):
            snapshot['omitted_stale'] += 1
            continue
        snapshot['hypotheses'].append({'id': h.id, 'version': h.version,
                                      'evidence': refs, 'assessment': assessment_summary(h)})
    return snapshot


async def reassess_coach_feedback(db, user_id, nudge, event_id, outcome, attribution=None):
    """Persist one reevaluation receipt alongside an existing feedback event."""
    event = await db.scalar(select(LearningEvent).where(
        LearningEvent.id == event_id, LearningEvent.user_id == user_id))
    if event is None:
        raise ValueError('Coach feedback event is not owned by the learner')
    payload = dict(event.event_data or {})
    if payload.get('understanding_reassessment') is not None:
        return payload['understanding_reassessment']
    pref = await db.get(UnderstandingPreference, user_id)
    receipt = {'schema_version': 1, 'backend': 'sql', 'at': to_utc_iso(utc_now_db()),
               'outcome': outcome, 'source': (attribution or {}).get('method') or 'learner_report',
               'mastery_evidence': False, 'hypotheses': []}
    if not settings.UNDERSTANDING_ENABLED or not pref or not pref.analysis_enabled:
        receipt['state'] = 'analysis_disabled'
    else:
        await lock_user_mutation(db, user_id)
        links = ((nudge.explainability or {}).get('understanding_snapshot') or {}).get('hypotheses', [])
        ids = [r['id'] for r in links]
        rows = (await db.scalars(select(BehavioralHypothesis).where(
            BehavioralHypothesis.user_id == user_id, BehavioralHypothesis.id.in_(ids)))).all() if ids else []
        before = {h.id: assessment_summary(h) for h in rows}
        live, _ = await refresh_experiences(db, user_id)
        await evaluate_all(db, user_id, live)
        for h in rows:
            if h.status == 'deleted':
                continue
            after = assessment_summary(h)
            receipt['hypotheses'].append({'id': h.id, 'before': before[h.id], 'after': after,
                                         'changed': before[h.id] != after})
        receipt['state'] = 'reassessed' if rows else 'no_linked_hypotheses'
    event.event_data = {**payload, 'understanding_reassessment': receipt}
    await db.flush()
    return receipt


async def coach_understanding_replay(db, user_id, nudge, timeline, attempts=None):
    """Resolve references against current SQL; deleted/changed sources stay redacted."""
    snapshot = (nudge.explainability or {}).get('understanding_snapshot') or {}
    live, _ = await live_experiences(db, user_id)
    versions = {r.id: r.source_version for r in live}
    hypotheses, visible_ids = [], set()
    for ref in snapshot.get('hypotheses', []):
        h = await db.scalar(select(BehavioralHypothesis).where(
            BehavioralHypothesis.user_id == user_id, BehavioralHypothesis.id == ref['id']))
        valid = (h is not None and h.status != 'deleted' and
                 all(versions.get(r['id']) == r['version'] for r in ref.get('evidence', [])))
        item = {'id': ref['id'], 'generated_version': ref['version'], 'redacted': not valid}
        if valid:
            visible_ids.add(h.id)
            item.update(statement=h.statement, generated=ref['assessment'], current=assessment_summary(h),
                        evidence=ref['evidence'], review_route='/eda')
        hypotheses.append(item)
    receipts = []
    for event in timeline:
        receipt = (event.get('payload') or {}).get('understanding_reassessment')
        if receipt:
            receipts.append({**receipt, 'event_id': event['id'],
                             'hypotheses': [h for h in receipt.get('hypotheses', []) if h['id'] in visible_ids]})
    return {'backend': 'sql', 'snapshot_at': snapshot.get('captured_at'), 'hypotheses': hypotheses,
            'reassessments': receipts, 'outcome_known': (any(a['outcome'] in {'completed', 'abandoned'} for a in receipts)
                              or any(a.get('status') in {'completed', 'abandoned'} for a in (attempts or []))
                              or nudge.status in {'completed', 'abandoned'}),
            'no_response_is_failure': False, 'mastery_evidence': False}
