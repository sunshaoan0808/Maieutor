"""English phrases must select the same domain actions as Chinese phrases."""
from datetime import date

from app.routers.chat import _looks_like_read_materials_intent
from app.services.agent_service import (
    _extract_plan_items, _heuristic_write_intent, _parse_agent_date, _task_type_for_title,
)


def test_english_relative_calendar_days():
    today = date(2026, 10, 13)
    assert _parse_agent_date("TODAY", today) == today
    assert _parse_agent_date("tomorrow", today) == date(2026, 10, 14)
    assert _parse_agent_date("day after tomorrow", today) == date(2026, 10, 15)
    assert _extract_plan_items("Plan for tomorrow: practice Python", today)[0]["planned_date"] == "2026-10-14"
    assert _extract_plan_items("Plan for day after tomorrow: review notes", today)[0]["planned_date"] == "2026-10-15"


def test_explicit_english_writes_remain_drafts_not_actions():
    today = date(2026, 10, 13)
    assert _heuristic_write_intent("Create a note: gradients measure rates of change", today)["intent"] == "create_note"
    result = _heuristic_write_intent("Tomorrow's plan: Review chapter one", today)
    assert result["intent"] == "add_daily_plan_items"
    assert result["draft"]["date"] == "2026-10-14"
    assert _heuristic_write_intent("My goal is learn Python", today)["intent"] == "create_goal_tasks"
    assert _heuristic_write_intent("What is a note?", today)["intent"] == "none"


def test_english_material_read_and_task_types():
    assert _looks_like_read_materials_intent("Summarize the document I uploaded")
    assert _looks_like_read_materials_intent("Explain my notes about Python")
    assert not _looks_like_read_materials_intent("What is retrieval practice?")
    assert _task_type_for_title("Review chapter 2") == "review"
    assert _task_type_for_title("Practice Python functions") == "practice"
    assert _task_type_for_title("Reflect on today's work") == "summarize"
