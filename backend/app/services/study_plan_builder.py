"""D1 deterministic, inspectable study schedules. No SQL or model calls.

A preview is a complete Task list and dates. Only the separately authenticated
confirm endpoint may later persist those exact task fields.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Sequence


class PlanBuildError(ValueError):
    pass


@dataclass(frozen=True)
class PlanParams:
    weekdays: tuple[int, ...] | list[int]
    per_session: int
    start_date: date
    chapter_ids: tuple[int, ...] | list[int]
    deadline: date | None = None


@dataclass(frozen=True)
class PlannedTask:
    chapter_id: int
    title: str
    planned_date: date
    task_type: str = "learn"
    minutes: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_id": self.chapter_id, "title": self.title,
            "planned_date": self.planned_date.isoformat(),
            "task_type": self.task_type, "minutes": self.minutes,
        }


@dataclass(frozen=True)
class PlanOption:
    key: str
    label: str
    summary: str
    params: PlanParams
    tasks: tuple[PlannedTask, ...]
    recommended: bool = False
    deadline_warning: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "label": self.label, "summary": self.summary,
            "recommended": self.recommended,
            "params": {
                "weekdays": list(self.params.weekdays),
                "per_session": self.params.per_session,
                "start_date": self.params.start_date.isoformat(),
                "chapter_ids": list(self.params.chapter_ids),
                "deadline": self.params.deadline.isoformat() if self.params.deadline else None,
            },
            "preview": summarize_schedule(self.tasks, self.params.deadline),
            "deadline_warning": self.deadline_warning,
        }


def _chapter_details(chapter) -> tuple[int,str,int | None]:
    if isinstance(chapter, dict):
        uid = chapter.get("id") or chapter.get("chapter_id")
        title = str(chapter.get("title", "") or "")
        start, end = chapter.get("source_start"), chapter.get("source_end")
    else:
        uid = getattr(chapter,"id",None)
        title = str(getattr(chapter,"title","") or "")
        start,end = getattr(chapter,"source_start",None),getattr(chapter,"source_end",None)
    try:
        uid=int(uid)
    except (ValueError,TypeError) as exc:
        raise PlanBuildError("invalid chapter identifier") from exc
    if uid<=0 or not title.strip():
        raise PlanBuildError("chapter must have an id and title")
    minutes = None
    if start is not None and end is not None:
        length = int(end) - int(start)
        if length < 0:
            raise PlanBuildError("chapter source offsets are inconsistent")
        minutes = max(15, min(90, math.ceil(length/500) + 10))
    return uid,title.strip(),minutes


def _validated_params(params: PlanParams):
    if not isinstance(params.start_date,date) or isinstance(params.start_date,bool):
        raise PlanBuildError("invalid study start date")
    weekdays=list(params.weekdays)
    if not weekdays or len(set(weekdays))!=len(weekdays) or any(
        not isinstance(day,int) or day<0 or day>6 for day in weekdays
    ):
        raise PlanBuildError("select one or more distinct weekdays (0-6)")
    if not isinstance(params.per_session,int) or not 1<=params.per_session<=3:
        raise PlanBuildError("per_session must be between 1 and 3")
    if not params.chapter_ids or len(params.chapter_ids)>60:
        raise PlanBuildError("choose 1-60 chapters")
    if len(set(params.chapter_ids))!=len(params.chapter_ids):
        raise PlanBuildError("duplicate chapter_ids")


def build_schedule(
    chapters: Sequence[Any], params: PlanParams, *, locale: str = "zh-CN",
) -> list[PlannedTask]:
    _validated_params(params)
    all_chapters = {_chapter_details(ch)[0]:_chapter_details(ch) for ch in chapters}
    if not all(cid in all_chapters for cid in params.chapter_ids):
        raise PlanBuildError("selected chapter is not in this material")
    ordered = [all_chapters[chapter_id] for chapter_id in params.chapter_ids]
    results = []
    next_chapter = 0
    for offset in range(365):
        today = params.start_date + timedelta(days=offset)
        if today.weekday() not in params.weekdays:
            continue
        for _ in range(params.per_session):
            if next_chapter>=len(ordered):
                break
            uid,title,minutes=ordered[next_chapter]
            task_title = ("Study: " if locale=="en-US" else "学习：")+title
            results.append(PlannedTask(uid,task_title,today,minutes=minutes))
            next_chapter += 1
        if next_chapter==len(ordered):
            return results
    raise PlanBuildError(
        "This pace cannot finish within a year; choose more days or chapters per session."
        if locale=="en-US" else "这个节奏一年内学不完，多选几天，或者每次多学几章。"
    )


def summarize_schedule(
    tasks: Sequence[PlannedTask], deadline: date | None = None,
) -> dict[str, Any]:
    if not tasks:
        raise PlanBuildError("plan needs at least one chapter")
    session_dates=set(task.planned_date for task in tasks)
    finish=max(session_dates)
    has_minutes=all(task.minutes is not None for task in tasks)
    minutes_per_session=(
        round(sum(task.minutes or 0 for task in tasks)/len(session_dates))
        if has_minutes else None
    )
    result:dict[str,Any]={
        "tasks":[task.to_dict() for task in tasks],
        "sessions":len(session_dates), "finish_date":finish.isoformat(),
        "minutes_per_session": minutes_per_session,
        "warnings":[],
        "deadline":None,
    }
    if deadline is not None:
        late=max(0,(finish-deadline).days)
        result["deadline"]={"date":deadline.isoformat(),"on_time":late==0,"late_days":late}
        if late>0:
            result["warnings"].append(
                "Will finish "+str(late)+" days after the deadline."
            )
    return result


def default_options(
    chapters: Sequence[Any], today: date, deadline: date | None = None,
    *, locale: str = "zh-CN",
) -> list[PlanOption]:
    ids=[_chapter_details(ch)[0] for ch in chapters]
    if not ids:
        raise PlanBuildError("no chapters found")
    if len(ids)>60:
        raise PlanBuildError("too many chapters; select at most 60")
    base=[
        ("steady", "Steady" if locale=="en-US" else "稳步",
         "Weekdays; one chapter a session." if locale=="en-US" else "每个工作日学一章，适合持续积累。",
         (0,1,2,3,4),1),
        ("relaxed", "Relaxed" if locale=="en-US" else "轻松",
         "Three study days a week." if locale=="en-US" else "每周三天，适合空闲时间不多。",
         (0,2,4),1),
        ("intensive", "Intensive" if locale=="en-US" else "集中",
         "Learn every day, with more chapters per session." if locale=="en-US"
         else "每天学习，集中加速完成。",
         (0,1,2,3,4,5,6),2 if len(ids)>5 else 1),
    ]
    if deadline is not None:
        if deadline < today:
            raise PlanBuildError("deadline must not be earlier than study start")
        business_days=sum(1 for offset in range((deadline-today).days+1)
                          if (today+timedelta(days=offset)).weekday()<5)
        days=(0,1,2,3,4)
        per=min(3,max(1,math.ceil(len(ids)/max(1,business_days))))
        if business_days==0 or len(ids)>business_days*3:
            days=(0,1,2,3,4,5,6)
            all_days=(deadline-today).days+1
            per=min(3,max(1,math.ceil(len(ids)/max(1,all_days))))
        base.append((
            "deadline", "By deadline" if locale=="en-US" else "按截止日期",
            "Use available study days before the deadline." if locale=="en-US"
            else "根据截止日期自动分配每次章节数。",
            days,per,
        ))
    seen_dates:set[tuple[date,...]]=set()
    options:list[PlanOption]=[]
    for key,label,summary,days,per in base:
        params=PlanParams(days,per,today,ids,deadline)
        tasks=tuple(build_schedule(chapters,params,locale=locale))
        signature=tuple(task.planned_date for task in tasks)
        if signature in seen_dates:
            continue
        seen_dates.add(signature)
        late=bool(deadline and tasks[-1].planned_date>deadline)
        options.append(PlanOption(
            key,label,summary,params,tasks,
            recommended=deadline is None and key=="steady",
            deadline_warning=late,
        ))
    if deadline is not None and options:
        feasible=[o for o in options if not o.deadline_warning]
        # Prefer the lightest feasible schedule: relaxed -> steady -> intensive,
        # but choose the fastest deadline option if none can make it.
        rank={"relaxed":0,"steady":1,"intensive":2,"deadline":3}
        chosen=(min(feasible,key=lambda x:rank.get(x.key,9))
                if feasible else next((o for o in options if o.key=="deadline"),options[-1]))
        options=[PlanOption(o.key,o.label,o.summary,o.params,o.tasks,
                            recommended=o.key==chosen.key,deadline_warning=o.deadline_warning)
                 for o in options]
    return options
