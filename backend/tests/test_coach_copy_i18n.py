"""Presentation-only Coach localization cannot silently rewrite learner data."""
from __future__ import annotations

import pytest

from app.i18n import t
from app.i18n.coach_copy import localize_coach_draft, localize_coach_result
from app.services.coach_skills.base import CoachSkillResult


def test_chat_receipts_localize_system_labels_but_keep_note_titles_verbatim():
    title = "递归 {id}"
    for locale, label, receipt in [
        ("zh-CN", "正在准备题卡…", "已保存笔记 #31：递归 {id}"),
        ("en-US", "Preparing your quiz card…", "Saved note #31: 递归 {id}"),
    ]:
        assert t("正在准备{label}…", locale, label=t("题卡", locale)) == label
        assert t("已保存笔记 #{id}：{title}", locale, id=31, title=title) == receipt


@pytest.mark.parametrize("skill_id,original_body,route,expected", [
    (
        "minimum_next_step",
        "先不要补全部过期任务。只把「用户自己的任务」缩成10分钟，完成一个开头。",
        "/pomodoro",
        "用户自己的任务",
    ),
    (
        "low_motivation",
        "现在先不规划，给「写完英文摘要」做10分钟启动，目标只是坐下来。",
        "/pomodoro",
        "写完英文摘要",
    ),
    (
        "restart_after_interruption",
        "刚才中断了也没关系。把「学习任务X」降到12分钟，只恢复节奏。",
        "/pomodoro",
        "学习任务X",
    ),
    (
        "reflection_prompt",
        "刚完成「读过的中文笔记」。用1句话写下：这个任务里最卡的一点是什么？",
        "/plans",
        "读过的中文笔记",
    ),
    (
        "frustration_support",
        "你现在不是不行，是任务需要变小。先把「关键概念练习」切成5分钟。",
        "/pomodoro",
        "关键概念练习",
    ),
])
def test_generated_english_body_keeps_user_authored_task(skill_id, original_body, route, expected):
    generated = CoachSkillResult(
        title="原本中文标题", body=original_body, suggested_action={
            "type": "start_focus", "label": "10分钟启动", "route": route,
            "minutes": 5 if skill_id == "frustration_support" else 10,
        },
        route=route,
    )
    title, body, action = localize_coach_result(skill_id, generated, "en-US")
    assert expected in body
    assert body != original_body
    assert "分钟" not in body
    assert action["route"] == route
    assert action["type"] == "start_focus"
    assert title != "原本中文标题"
    # Localization may not mutate the raw source result.
    assert generated.body == original_body
    assert generated.suggested_action["label"] == "10分钟启动"


def test_english_concept_name_is_not_mistaken_for_chinese_system_copy():
    text = "Review “递归” is due; estimated forgetting risk is 70%. Explain “递归” from memory for 3 minutes."
    generated = CoachSkillResult(
        title="该复习「递归」了", body=text,
        suggested_action={"type": "open_route", "label": "开始复习", "route": "/review"},
        explainability={"learning_recommendation": {
            "concept_name": "递归", "task_type": "review_due",
            "evidence_ids": [1, 8],
        }},
    )
    title, body, _ = localize_coach_result("learning_priority", generated, "en-US")
    assert title == "Time to review 递归"
    assert body == text
    assert generated.explainability["learning_recommendation"]["evidence_ids"] == [1, 8]


def test_generated_draft_labels_localize_but_user_tasks_and_confirmation_data_survive():
    draft = {
        "intent": "add_daily_plan_items", "date": "2026-10-13",
        "items": [
            {"title": "清理最旧的3条到期复习", "task_type": "review"},
            {"title": "今天自己写的任务", "task_type": "learn"},
        ],
    }
    localized = localize_coach_draft("planning_rescue", draft, "en-US")
    assert localized["intent"] == draft["intent"]
    assert localized["date"] == draft["date"]
    assert localized["items"][0]["title"] == "Review the three oldest due items"
    assert localized["items"][1] == draft["items"][1]
    assert draft["items"][0]["title"] == "清理最旧的3条到期复习"
    assert localize_coach_draft("planning_rescue", draft, "zh-CN") is draft
    assert localize_coach_draft("minimum_next_step", draft, "en-US") is draft

    default = {
        "items": [{"title": "10分钟启动：写下今天要学的一个知识点", "task_type": "learn"}],
    }
    assert "10 min" in localize_coach_draft("planning_rescue", default, "en-US")["items"][0]["title"]
