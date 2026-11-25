"""Shared, deterministic context selection. Scores never establish truth."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
import re
from typing import Any
from zoneinfo import ZoneInfo

from app.utils.utc import to_utc, utc_now_db

POLICY_VERSION = "context-selection-v1"
_STOP = {"什么", "怎么", "如何", "可以", "现在", "今天", "一下", "我的", "这个", "那个", "学习", "请问"}


def query_terms(query: str) -> tuple[str, ...]:
    terms = []
    for part in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", query.lower()[:2000]):
        terms.append(part)
        if re.fullmatch(r"[\u4e00-\u9fff]+", part):
            terms.extend(part[i:i + 2] for i in range(len(part) - 1))
    return tuple(dict.fromkeys(t for t in terms if len(t) >= 2 and t not in _STOP))[:100]


def relevance(query: str, *texts: str) -> float:
    text = "\n".join(str(t or "") for t in texts).lower()
    terms = query_terms(query)
    return sum(min(len(t), 8) for t in terms if t in text) / max(1, sum(min(len(t), 8) for t in terms))


def calendar_scope(payload: dict[str, Any]) -> dict[str, Any]:
    """Derive calendar fields without changing saved evidence identities."""
    values = dict(payload)
    raw_day = payload.get("local_date") or payload.get("independence_day")
    try:
        day = date.fromisoformat(str(raw_day))
        values.update(weekday=day.weekday(), day_type="weekday" if day.weekday() < 5 else "weekend")
    except ValueError:
        pass
    return values


@dataclass(frozen=True)
class ContextRequest:
    query: str
    now: datetime = field(default_factory=utc_now_db)
    time_zone: str = "UTC"
    material_ids: tuple[int, ...] = ()
    target_scope: dict[str, Any] = field(default_factory=dict)
    mode: str = "current"
    conversation_id: int | None = None

    @classmethod
    def from_query(cls, query: str, *, now=None, time_zone="UTC", material_ids=(), target_scope=None):
        """Only resolve explicit calendar cues; uncertain future scope stays unknown.

        A query about next week's nights must never inherit Saturday afternoon.
        Callers with structured task data can supply scope directly.
        """
        now = now or utc_now_db()
        local = to_utc(now).astimezone(ZoneInfo(time_zone))
        historical = bool(re.search(r"上次|之前|过去|历史|曾经|当时|上周|昨天|回顾|last week|previous|histor", query, re.I))
        future = bool(re.search(r"明天|后天|下周|下个|未来|计划|安排|tomorrow|next|plan", query, re.I))
        explicit = bool(re.search(r"工作日|周末|周[一二三四五六日天]|星期|\d{1,2}\s*[点时:]|早上|上午|下午|晚上|深夜|weekday|weekend", query, re.I))
        mode = "historical" if historical else "target" if future or explicit else "current"
        scope = {}
        if mode == "current":
            scope.update(local_hour=local.hour, weekday=local.weekday(), day_type="weekday" if local.weekday() < 5 else "weekend")
        if "明天" in query or re.search(r"\btomorrow\b", query, re.I):
            day = local.date() + timedelta(days=1)
            scope.update(weekday=day.weekday(), day_type="weekday" if day.weekday() < 5 else "weekend")
        has_weekdays = bool(re.search(r"工作日|weekday", query, re.I))
        has_weekends = bool(re.search(r"周末|weekend", query, re.I))
        if has_weekdays and not has_weekends:
            scope["day_type"] = "weekday"
        elif has_weekends and not has_weekdays:
            scope["day_type"] = "weekend"
        weekday = re.search(r"(?:星期|周)([一二三四五六日天])", query)
        if weekday:
            day = "一二三四五六日天".index(weekday[1])
            scope.update(weekday=min(day, 6), day_type="weekday" if day < 5 else "weekend")
        hours = list(re.finditer(r"(?<!\d)([01]?\d|2[0-3])\s*(?:点|时|:\d{2})", query))
        if len(hours) == 1:
            hour = hours[0]
            value = int(hour[1])
            if re.search(r"下午|晚上", query) and value < 12:
                value += 12
            scope["local_hour"] = value
        scope.update(target_scope or {})
        return cls(query, now, time_zone, tuple(material_ids), scope, mode)

    def match_scope(self, conditions: list[dict[str, Any]]) -> str:
        # A historical question may inspect an old scoped statement without
        # applying it to today's task. Current truth is never implied.
        if self.mode == "historical":
            return "historical_reference"
        unknown = False
        for condition in conditions:
            actual = self.target_scope.get(condition.get("field"))
            if actual is None:
                unknown = True
                continue
            expected = condition.get("value")
            try:
                op = condition.get("op", "eq")
                matched = actual == expected if op == "eq" else float(actual) >= float(expected) if op == "ge" else float(actual) <= float(expected) if op == "le" else False
            except (TypeError, ValueError):
                unknown = True
                continue
            if not matched:
                return "mismatch"
        return "unknown" if unknown else "matched"


async def request_for_user(db, user_id, query, *, material_ids=(), target_scope=None, now=None,
                           browser_time_zone=None):
    from app.services.behavior_evidence_service import resolve_analysis_time_zone
    time_zone, source = await resolve_analysis_time_zone(db, user_id)
    if browser_time_zone:
        from app.services.coach_time_service import normalize_coach_time_zone
        try:
            time_zone = normalize_coach_time_zone(browser_time_zone)
            source = "browser"
        except ValueError:
            pass
    request = ContextRequest.from_query(query, time_zone=time_zone, material_ids=material_ids,
        target_scope=target_scope, now=now)
    if source not in {"coach_preference", "browser"} and request.mode == "current":
        # UTC is a storage fallback, not evidence of the user's local clock.
        request = replace(request, target_scope=dict(target_scope or {}))
    elif source not in {"coach_preference", "browser"} and re.search(r"明天|\btomorrow\b", query, re.I) and not re.search(r"工作日|周末|(?:星期|周)[一二三四五六日天]|weekday|weekend", query, re.I):
        request = replace(request, target_scope={key: value for key, value in request.target_scope.items()
            if key not in {"weekday", "day_type"} or key in (target_scope or {})})
    return request
