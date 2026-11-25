"""Reversible context tiers. Canonical SQL and embedding versions never change here."""
from copy import deepcopy
from datetime import datetime, timedelta

from app.config import settings
from app.services.memory_retrieval_service import wants_history
from app.services.context_policy import query_terms
from app.utils.utc import to_db_utc

POLICY_VERSION = 'memory-context-tiers-v1'
TEXT_FIELDS = ('note', 'text', 'title', 'suggestion', 'suggested_action', 'outcome_reason')


def _date(value):
    if isinstance(value, datetime):
        return to_db_utc(value)
    try:
        return to_db_utc(datetime.fromisoformat(str(value).replace('Z', '+00:00')))
    except (ValueError, TypeError):
        return None


def _clip(text, query, cap):
    positions = [text.casefold().find(t.casefold()) for t in query_terms(query)]
    positions = [p for p in positions if p >= 0]
    start = max(0, min(positions) - cap // 3) if positions else 0
    start = min(start, max(0, len(text) - cap))
    return text[start:start + cap]


def project_experience(item, *, now, query='', protected=False, core_quotes=()):
    """Keep observations and provenance; shorten only display text, never evidence.

    Explicit historical recall can expand any tier. Unknown dates and unresolved
    records stay detailed. Facts, user corrections and hypotheses are handled by
    their existing authority paths and are never passed through this function.
    """
    view = deepcopy(item)
    dates = [_date(item.get(k)) for k in ('occurred_at', 'recorded_at', 'local_date')]
    observed = max((d for d in dates if d is not None), default=None)
    hot_days = settings.MEMORY_HOT_DAYS
    cold_days = max(hot_days, settings.MEMORY_COLD_DAYS)
    if protected or item.get('outcome') in {'pending', 'running', 'in_progress'} or observed is None:
        tier = 'hot'
    elif observed >= to_db_utc(now) - timedelta(days=hot_days):
        tier = 'hot'
    elif observed >= to_db_utc(now) - timedelta(days=cold_days):
        tier = 'warm'
    else:
        tier = 'cold'
    expanded = wants_history(query)
    cap = None if tier == 'hot' or expanded else (700 if tier == 'warm' else 240)
    shortened = []
    if cap:
        for key in TEXT_FIELDS:
            value = view.get(key)
            if isinstance(value, str) and len(value) > cap:
                view[key] = _clip(value, query, cap)
                shortened.append(key)
    # Only already-grounded rule quotes may be promoted to core fragments.
    view['retention'] = {'tier': tier, 'policy_version': POLICY_VERSION,
        'projection_only': True, 'original_available': True, 'expanded': expanded,
        'shortened_fields': shortened, 'core_quotes': list(core_quotes)[:3]}
    return view
