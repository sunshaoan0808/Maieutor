"""Response schemas for the course-first aggregation API."""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel


class CourseProgress(BaseModel):
    done: int
    total: int
    percent: int


class CourseChapter(BaseModel):
    id: int
    title: str
    page_start: Optional[int] = None


class CourseNextChapter(CourseChapter):
    est_minutes: int


class CourseItem(BaseModel):
    goal_id: int
    title: str
    material_id: Optional[int] = None
    material_title: Optional[str] = None
    status: str
    progress: CourseProgress
    current_chapter: Optional[CourseChapter] = None
    next_chapter: Optional[CourseNextChapter] = None
    today_task_count: int
    deadline: Optional[date] = None


class CoursesResponse(BaseModel):
    courses: list[CourseItem]
    primary_goal_id: Optional[int] = None


class NextActionResponse(BaseModel):
    kind: Literal["lesson", "task", "review", "done", "create_course"]
    title: str
    subtitle: str
    target: str
    reason: str
