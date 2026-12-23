"""合成学习者 H5P 离线评测的纯逻辑测试（不联网）。"""
import json

import pytest

from app.services.h5p_virtual_learner_eval import grade_answer, report_to_markdown, run_eval


def _content() -> dict:
    return {
        "questions": [
            {
                "library": "H5P.TrueFalse 1.8",
                "misconception": "误以为光反应发生在细胞质基质",
                "params": {"statement": "光反应发生在类囊体薄膜上。", "correct": True},
            },
            {
                "library": "H5P.TrueFalse 1.8",
                "misconception": "误以为暗反应必须有光",
                "params": {"statement": "暗反应必须在光照直射下才能进行。", "correct": False},
            },
            {
                "library": "H5P.MultiChoice 1.16",
                "misconception": "混淆有氧呼吸场所",
                "params": {
                    "question": "有氧呼吸的主要场所在哪里？",
                    "answers": [
                        {"text": "细胞质基质", "correct": False},
                        {"text": "线粒体", "correct": True},
                        {"text": "细胞核", "correct": False},
                        {"text": "高尔基体", "correct": False},
                    ],
                },
            },
            {
                "library": "H5P.MultiChoice 1.16",
                "misconception": "混淆酶的专一性",
                "params": {
                    "question": "酶的作用特点是什么？",
                    "answers": [
                        {"text": "任意温度下活性最高", "correct": False},
                        {"text": "为反应提供能量", "correct": False},
                        {"text": "具有专一性并降低活化能", "correct": True},
                        {"text": "反应后被大量消耗", "correct": False},
                    ],
                },
            },
            {
                "library": "H5P.Blanks 1.14",
                "misconception": "混淆光合作用的气体",
                "params": {
                    "text": "光合作用释放 *氧气*，吸收 *二氧化碳*。",
                    "questions": ["*氧气*", "*二氧化碳*"],
                },
            },
        ]
    }


def test_grade_true_false_multi_choice_and_blanks():
    content = _content()
    qs = content["questions"]
    assert grade_answer(qs[0], "true")[1]["correct"] is True
    assert grade_answer(qs[0], "false")[1]["correct"] is False
    score, detail = grade_answer(qs[2], "B")
    assert detail["correct"] is True and score == 1.0
    score, detail = grade_answer(qs[2], "A,C")
    assert detail["correct"] is False and score == 0.0
    score, detail = grade_answer(qs[4], "氧气|二氧化碳")
    assert detail["correct"] is True and score == 1.0
    score, detail = grade_answer(qs[4], "氧气|氮气")
    assert detail["correct"] is False and score == 0.5


def test_grade_multi_choice_accepts_full_option_text_when_unique():
    content = _content()
    score, detail = grade_answer(content["questions"][2], "线粒体")
    assert score == 1.0 and detail["correct"] is True


@pytest.mark.asyncio
async def test_run_eval_builds_ladder_and_flags_question():
    async def fake_ask(system, user):
        if "零基础" in user:
            answers = [
                {"index": 0, "answer": "true"},   # 这题零基础也“猜”对了 -> suspicious
                {"index": 1, "answer": "true"},
                {"index": 2, "answer": "A"},
                {"index": 3, "answer": "A"},
                {"index": 4, "answer": "氮气|氧气"},
            ]
        elif "半懂" in user:
            answers = [
                {"index": 0, "answer": "false"},
                {"index": 1, "answer": "false"},
                {"index": 2, "answer": "B"},
                {"index": 3, "answer": "A"},
                {"index": 4, "answer": "氧气|二氧化碳"},
            ]
        else:
            answers = [
                {"index": 0, "answer": "true"},
                {"index": 1, "answer": "false"},
                {"index": 2, "answer": "B"},
                {"index": 3, "answer": "C"},
                {"index": 4, "answer": "氧气|二氧化碳"},
            ]
        return json.dumps({"answers": answers})

    report = await run_eval(
        _content(),
        "本章讲光合作用与呼吸作用。",
        fake_ask,
        model="fake-model",
        chapter_title="测试章节",
    )
    by_name = {p["name"]: p for p in report["personas"]}
    assert by_name["zero"]["correct"] == 1
    assert by_name["half"]["correct"] == 3
    assert by_name["master"]["correct"] == 5
    assert report["ladder"]["ok"] is True
    assert report["hard_indexes"] == []
    assert report["suspicious_indexes"] == [0]
    markdown = report_to_markdown(report)
    assert "梯度校验" in markdown and "通过了" not in markdown  # 通过 wording is 通过
    assert "可疑泄露" in markdown


@pytest.mark.asyncio
async def test_run_eval_records_parse_failure_without_faking_success():
    async def broken_ask(system, user):
        return "not json at all"

    report = await run_eval(_content(), "", broken_ask, model="broken")
    for persona in report["personas"]:
        assert persona["correct"] == 0
        assert persona["errors"]
        assert report["ladder"]["ok"] is False
    assert len(report["hard_indexes"]) == 5
