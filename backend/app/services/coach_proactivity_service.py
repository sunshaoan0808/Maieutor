"""Local routine windows and bounded proactive policy context. No model calls."""
from __future__ import annotations

import hashlib
import unicodedata
from datetime import date, datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models.coach import CoachEvent, CoachNudge, CoachMetacognitiveInsight
from app.models.learning_event import LearningEvent
from app.models.notification import UserNotification
from app.services.coach_time_service import local_day_utc_bounds, normalize_coach_time_zone, is_quiet_time
from app.utils.utc import to_db_utc, to_utc, to_utc_iso, utc_now_db

LEVEL_CAPS = {"quiet": 0, "medium": 3, "active": 5}
MODEL_CAPS = {"quiet": 0, "medium": 4, "active": 7}


def proactivity_level(prefs: dict) -> str:
    if not prefs.get('enabled', True) or not prefs.get("proactive_enabled", False):
        return "quiet"
    level = prefs.get("proactivity_level")
    return level if level in {"medium", "active"} else "medium"


def nudge_cap(prefs: dict) -> int:
    ceiling = LEVEL_CAPS[proactivity_level(prefs)]
    value = int(prefs.get("max_nudges_per_day") or ceiling)
    return min(ceiling, max(1, value)) if ceiling else 0


_DEFAULT_STUDY = (19 * 60, True)
_LEAD = 30


def _clock_delta(minute: int, center: int) -> int:
    return (minute - center + 720) % 1440 - 720


def _study_peak(starts, feedback, today: date, weekend: bool) -> tuple[int, bool]:
    """Choose a supported local peak. A busy day has one vote per peak."""
    matching = [s for s in starts if (s[0].weekday() >= 5) == weekend]
    # A sparse day type may borrow support from other days only if it has
    # evidence for that same peak. Never transplant a weekday into a weekend.
    if not matching:
        return _DEFAULT_STUDY
    if len({day for day, _ in matching}) >= 3:
        starts = matching
    feedback = [f for f in feedback if (f[0].weekday() >= 5) == weekend]
    candidates = []
    for center in sorted({minute for _, minute in matching}):
        by_day = {}
        for day, minute in starts:
            offset = _clock_delta(minute, center)
            if abs(offset) <= 60 and abs(offset) < abs(by_day.get(day, 61)):
                by_day[day] = offset
        if len(by_day) < 3:
            continue
        peak = (center + int(median(by_day.values()))) % 1440
        slot = (peak - _LEAD) % 1440
        # Repeated sessions or feedback cannot manufacture a new cluster.
        weight = sum(2 if (today - day).days < 7 else 1 for day in by_day)
        responses = {day: vote for day, minute, vote in feedback if abs(_clock_delta(minute, slot)) <= 45}
        score = weight + sum(responses.values())
        candidates.append((score, len(by_day), max(by_day), -sum(map(abs, by_day.values())), slot))
    return (max(candidates)[-1], False) if candidates else _DEFAULT_STUDY


async def _study_peaks(db, user_id: int, now: datetime, zone: str) -> dict[bool, tuple[int, bool]]:
    from app.models.session import StudySession
    from app.models.pomodoro import Pomodoro

    tz = ZoneInfo(zone)
    today = to_utc(now).astimezone(tz).date()
    now = to_db_utc(now)
    start = now - timedelta(days=14)
    # Match the behavior-evidence clock contract. Reconstructed offline
    # starts and synthetic clocks are not observed local study starts.
    query = select(StudySession.started_at).where(
        StudySession.user_id == user_id, StudySession.started_at.between(start, now),
        StudySession.ended_at.is_(None) | (StudySession.ended_at >= StudySession.started_at),
    ).union(select(Pomodoro.started_at).where(
        Pomodoro.user_id == user_id, Pomodoro.started_at.between(start, now),
        Pomodoro.time_basis == 'utc', Pomodoro.record_origin.not_in(('simulation', 'demo', 'offline_estimated')),
        Pomodoro.ended_at.is_(None) | (Pomodoro.ended_at >= Pomodoro.started_at),
    ))
    starts = set()
    for stamp in await db.scalars(query):
        local = to_utc(stamp).astimezone(tz)
        starts.add((local.date(), local.hour * 60 + local.minute))
    if len({day for day, _ in starts}) < 3:
        return {False: _DEFAULT_STUDY, True: _DEFAULT_STUDY}

    # A shown/expired nudge is not a refusal. Only use explicit outcomes of
    # visible proactive nudges at their original delivery time.
    votes = {'accepted': 1, 'started': 1, 'completed': 1, 'snoozed': -1, 'dismissed': -1}
    feedback = []
    for stamp, status in await db.execute(select(CoachNudge.created_at, CoachNudge.status).where(
        CoachNudge.user_id == user_id, CoachNudge.created_at.between(start, now),
        CoachNudge.status.in_(votes), CoachNudge.channel.not_in(('silent_prep', 'chat_inline')),
    ).order_by(CoachNudge.created_at, CoachNudge.id)):
        local = to_utc(stamp).astimezone(tz)
        feedback.append((local.date(), local.hour * 60 + local.minute, votes[status]))
    ordered = sorted(starts)
    return {weekend: _study_peak(ordered, feedback, today, weekend) for weekend in (False, True)}


async def study_window_minutes(db, user_id: int, now: datetime, zone: str) -> tuple[int, bool]:
    peaks = await _study_peaks(db, user_id, now, zone)
    return peaks[to_utc(now).astimezone(ZoneInfo(zone)).weekday() >= 5]


def _resolve_local_wall_time(value: datetime, zone: str) -> datetime:
    """Resolve a local wall time deterministically through DST gaps/folds.

    During a spring-forward gap, shift the nonexistent wall time forward by
    the DST gap. During a fall-back fold, use the first occurrence (fold=0).
    """
    tz = ZoneInfo(zone)
    candidate = value.replace(tzinfo=tz, fold=0)
    roundtrip = to_utc(candidate).astimezone(tz)
    if roundtrip.replace(tzinfo=None) != value:
        return roundtrip
    return candidate


def routine_windows(user_id: int, local_day, zone: str, level: str, study_minutes: int) -> list[dict]:
    """Stable per-user/day random offset; repeated polling cannot move a window."""
    from datetime import time
    if level == "quiet":
        return []
    points = [(750, "midday"), (study_minutes, "study"), (1290, "evening")]
    if level == "active":
        points += [(540, "morning"), (960, "afternoon")]
    merged = []
    for minute, kind in sorted(points):
        if merged and minute - merged[-1]["last_minute"] < 90:
            merged[-1]["last_minute"] = minute
            merged[-1]["kinds"].append(kind)
        else:
            merged.append({"minute": minute, "last_minute": minute, "kinds": [kind]})
    windows = []
    for point in merged:
        minute = point["minute"]
        seed = f"{user_id}:{local_day}:{zone}:{minute}".encode()
        offset = int.from_bytes(hashlib.sha256(seed).digest()[:4], "big") % 21
        wall = datetime.combine(local_day, time(minute // 60, minute % 60))
        base_utc = to_db_utc(_resolve_local_wall_time(wall, zone))
        # Jitter and the 30-minute window are elapsed durations in UTC;
        # applying them as wall-clock arithmetic can invert the bounds on DST.
        wake = base_utc + timedelta(minutes=offset)
        end = base_utc + timedelta(minutes=30)
        windows.append({"id": f"{local_day}:{minute}", "time": f"{minute // 60:02}:{minute % 60:02}",
                        "kinds": point["kinds"], "wake": wake, "end": end})
    return windows


async def schedule_context(db, user_id: int, prefs: dict, now: datetime | None = None) -> dict:
    current = to_db_utc(now) if now else utc_now_db()
    zone = normalize_coach_time_zone(prefs.get("time_zone"))
    day = to_utc(current).astimezone(ZoneInfo(zone)).date()
    level = proactivity_level(prefs)
    peaks = await _study_peaks(db, user_id, current, zone) if level != 'quiet' else dict.fromkeys((False, True), _DEFAULT_STUDY)
    study, default = peaks[day.weekday() >= 5]
    today = routine_windows(user_id, day, zone, level, study)
    upcoming = []
    current_window = None
    # A late study slot can spill into the next civil day. Include yesterday
    # when looking for a window active just after midnight.
    for delta in range(-1, 3):
        target_day = day + timedelta(days=delta)
        slot, _ = peaks[target_day.weekday() >= 5]
        for window in routine_windows(user_id, target_day, zone, level, slot):
            if window["wake"] <= current < window["end"]:
                current_window = window
            if window["wake"] > current and not is_quiet_time(window["wake"], time_zone=zone,
                    start=prefs.get("quiet_hours_start"), end=prefs.get("quiet_hours_end")):
                upcoming.append(window["wake"])
    return {"windows": today, "current": current_window, "next": min(upcoming) if upcoming else None,
            "study_window_time": f"{study // 60:02}:{study % 60:02}", "study_window_default": default}


def concept_id_for(nudge, event=None):
    metadata = (nudge.explainability or {}).get("proactive") or {}
    return metadata.get("concept_id") or ((event.payload or {}).get("concept_id") if event else None)


async def proactive_policy_context(db, user_id: int, now: datetime, *, time_zone: str = "UTC") -> dict:
    # Lifetime, not the sliding window below: a commitment never gets a new
    # Push budget just because its previous reminders aged out.
    history_rows = (await db.execute(select(
        CoachNudge.id, CoachNudge.channel, CoachNudge.explainability,
    ).where(
        CoachNudge.user_id == user_id, CoachNudge.created_at <= now,
    ).order_by(CoachNudge.created_at.desc()).limit(500))).all()
    commitment_counts, commitment_stopped, commitment_by_nudge = {}, set(), {}
    for nudge_id, channel, explainability in history_rows:
        meta = (explainability or {}).get("proactive") or {}
        cid = meta.get("commitment_id")
        if not cid:
            continue
        commitment_by_nudge[nudge_id] = cid
        if channel != "silent_prep":
            commitment_counts[cid] = commitment_counts.get(cid, 0) + 1
    if commitment_by_nudge:
        lifetime_feedback = await db.scalars(select(LearningEvent.event_data).where(
            LearningEvent.user_id == user_id, LearningEvent.source == "coach",
            LearningEvent.timestamp <= now).order_by(LearningEvent.timestamp.desc()).limit(500))
        for raw_data in lifetime_feedback:
            data = raw_data or {}
            cid = commitment_by_nudge.get(data.get("nudge_id"))
            if cid and data.get("outcome") in {"later", "too_disruptive"}:
                commitment_stopped.add(cid)
    rows = (await db.execute(select(CoachNudge, CoachEvent).outerjoin(CoachEvent,
        (CoachEvent.id == CoachNudge.event_id) & (CoachEvent.user_id == user_id)).where(
            CoachNudge.user_id == user_id, CoachNudge.created_at >= now - timedelta(days=14),
            CoachNudge.created_at <= now))).all()
    nudges = [{"skill_id": n.skill_id, "channel": n.channel, "concept_id": concept_id_for(n, e), "body": n.body,
               "created_at": to_utc_iso(n.created_at),
               "window_key": ((n.explainability or {}).get("proactive") or {}).get("window_key"),
               "proactive": bool(((n.explainability or {}).get("proactive") or {}).get("source") in {"agent_runtime", "automatic"}
                                  or (e and e.source != "chat") or (not e and n.channel != "chat_inline"))} for n, e in rows]
    insight_rows = (await db.scalars(select(CoachMetacognitiveInsight).where(
        CoachMetacognitiveInsight.user_id == user_id,
        CoachMetacognitiveInsight.delivery_mode == "orb_whisper",
        CoachMetacognitiveInsight.created_at >= now - timedelta(days=14),
        CoachMetacognitiveInsight.created_at <= now,
    ))).all()
    nudges.extend({
        "skill_id": "metacognitive_insight", "channel": "orb_whisper", "concept_id": None,
        "body": row.observation, "created_at": to_utc_iso(row.created_at),
        "window_key": None, "proactive": True,
    } for row in insight_rows)
    feedback = []
    ignored_skill, ignored_kind = {}, {}
    events = (await db.scalars(select(LearningEvent).where(LearningEvent.user_id == user_id,
        LearningEvent.source == "coach", LearningEvent.timestamp >= now - timedelta(days=14),
        LearningEvent.timestamp <= now))).all()
    for event in events:
        data = event.event_data or {}
        from app.services.learning_event_service import CanonicalEventType
        if (event.event_type == CanonicalEventType.COACH_NUDGE_EXPIRED and
                event.timestamp >= now - timedelta(days=7) and data.get("outcome") == "ignored_after_shown"):
            skill = data.get("skill_id")
            kind = data.get("candidate_kind")
            nudge = await db.scalar(select(CoachNudge).where(CoachNudge.user_id == user_id,
                CoachNudge.id == data.get("nudge_id")))
            if nudge:
                skill = skill or nudge.skill_id
                kind = kind or ((nudge.explainability or {}).get("proactive") or {}).get("candidate_kind")
            if skill:
                ignored_skill[skill] = ignored_skill.get(skill, 0) + 1
            if kind:
                ignored_kind[kind] = ignored_kind.get(kind, 0) + 1
        if data.get("outcome") != "irrelevant" or not data.get("nudge_id"):
            continue
        nudge = await db.scalar(select(CoachNudge).where(CoachNudge.user_id == user_id,
            CoachNudge.id == data["nudge_id"]))
        if nudge:
            original = await db.scalar(select(CoachEvent).where(CoachEvent.user_id == user_id,
                CoachEvent.id == nudge.event_id))
            feedback.append({"concept_id": concept_id_for(nudge, original), "recorded_at": to_utc_iso(event.timestamp)})
    last_review = await db.scalar(select(UserNotification.created_at).where(
        UserNotification.user_id == user_id, UserNotification.kind == "review",
        UserNotification.dedupe_key.like("review_reminder:%"), UserNotification.created_at <= now,
        UserNotification.created_at > now - timedelta(minutes=60)).order_by(UserNotification.created_at.desc()).limit(1))
    _, day_start, day_end = local_day_utc_bounds(now, time_zone=time_zone)
    count = sum(1 for n, e in rows if n.channel != "silent_prep" and day_start <= n.created_at < day_end
        and (((n.explainability or {}).get("proactive") or {}).get("source") in {"agent_runtime", "automatic"}
             or (e and e.source != "chat") or (not e and n.channel != "chat_inline")))
    count += sum(day_start <= r.created_at < day_end for r in insight_rows)
    return {"recent_nudges": nudges, "irrelevant_feedback": feedback, "recent_f11": bool(last_review),
            "commitment_push_counts": commitment_counts, "commitment_push_stopped": sorted(commitment_stopped),
            "today_proactive_count": count,
            "ignored_after_shown_by_skill": ignored_skill, "ignored_after_shown_by_kind": ignored_kind}


def normalized_bigrams(text: str) -> set[str]:
    value = "".join(c.lower() for c in unicodedata.normalize("NFKC", text)
                    if unicodedata.category(c).startswith("L"))
    return {value[i:i+2] for i in range(len(value)-1)} or ({value} if value else set())


def duplicate_message(message: str, previous: str) -> bool:
    a, b = normalized_bigrams(message), normalized_bigrams(previous)
    return bool(a and b) and len(a & b) / len(a | b) >= 0.6


async def preference_status(db, user_id: int, prefs: dict, now: datetime | None = None) -> dict:
    current = to_db_utc(now) if now else utc_now_db()
    schedule = await schedule_context(db, user_id, prefs, current)
    _, start, end = local_day_utc_bounds(current, time_zone=prefs.get("time_zone"))
    context = await proactive_policy_context(db, user_id, current, time_zone=prefs.get("time_zone") or "UTC")
    count = sum(1 for n in context["recent_nudges"] if n["proactive"] and n["channel"] != "silent_prep" and
                start <= to_db_utc(datetime.fromisoformat(n["created_at"].replace("Z", "+00:00"))) < end)
    return {"today_nudges_sent": count, "today_nudge_cap": nudge_cap(prefs),
            "ai_model_call_cap": MODEL_CAPS[proactivity_level(prefs)] if prefs.get("ai_judgement_enabled", True) else 0,
            "next_window_at": to_utc_iso(schedule["next"]) if schedule["next"] else None,
            "windows": [{"id": w["id"], "time": w["time"], "kinds": w["kinds"],
                         "scheduled_at": to_utc_iso(w["wake"])} for w in schedule["windows"]],
            "study_window_time": schedule["study_window_time"], "study_window_default": schedule["study_window_default"]}


async def window_already_evaluated(db, user_id: int, window: dict) -> bool:
    """A routine opportunity is one-shot even if new evidence moves its clock.

    An evaluated merged window claims every contained kind for that local day.
    The AgentJob row is the durable ownership record; no model call is needed.
    """
    from app.models.agent import AgentJob
    day, minute = str(window['id']).split(':', 1)
    same_day = AgentJob.run_key.like(f'proactive-learning:{day}:%')
    if 'study' in window['kinds'] and int(minute) < 90:
        # A small shift of the learned start can move a previously claimed
        # late slot to just after midnight. This is still one opportunity.
        previous = date.fromisoformat(day) - timedelta(days=1)
        same_day = same_day | AgentJob.run_key.like(f'proactive-learning:{previous}:%')
    rows = (await db.scalars(select(AgentJob).where(
        AgentJob.user_id == user_id,
        AgentJob.scenario == 'proactive_learning_v1',
        same_day,
        AgentJob.status.in_(('completed', 'skipped')),
    ))).all()
    for job in rows:
        if not job.run_key.startswith(f'proactive-learning:{day}:'):
            prev_minute = job.run_key.rsplit(':', 1)[-1]
            if not prev_minute.isdigit() or 1440 + int(minute) - int(prev_minute) >= 90:
                continue
        if job.run_key == f"proactive-learning:{window['id']}":
            return True
        if set((job.payload or {}).get('window_kinds') or ()) & set(window['kinds']):
            return True
    return False


async def refresh_proactivity_schedule(db, user_id: int, *, now: datetime | None = None) -> None:
    """Persist the same schedule displayed by GET after authoritative evidence writes.

    Caller must hold the user's mutation lock before changing study evidence;
    taking it again is safe and keeps direct callers serialized as well.
    """
    from app.models.coach import CoachPreference
    from app.utils.mutation_lock import lock_user_mutation
    from app.services.coach_preference_service import coach_preferences_to_dict
    await lock_user_mutation(db, user_id)
    preference = await db.get(CoachPreference, user_id, populate_existing=True)
    if preference is None or not preference.enabled or not preference.proactive_enabled:
        return
    current = to_db_utc(now) if now is not None else utc_now_db()
    schedule = await schedule_context(db, user_id, coach_preferences_to_dict(preference), current)
    current_window = schedule['current']
    if (current_window and
            not await window_already_evaluated(db, user_id, current_window)):
        # Due immediately, but never recreate a previously evaluated window.
        preference.proactive_next_evaluate_at = current
    else:
        preference.proactive_next_evaluate_at = schedule['next'] or current + timedelta(days=1)
    await db.flush()
