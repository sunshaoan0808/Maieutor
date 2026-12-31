"""H5P AI 生成质量校验的确定性测试。"""
import copy

import pytest

from app.services.h5p_quality import H5PQualityError, validate_generated_question_set


def _valid_content() -> dict:
    return {
        "intro": "本章互动练习",
        "questions": [
            {
                "library": "H5P.TrueFalse 1.8",
                "misconception": "误以为光反应和暗反应都在类囊体上进行",
                "params": {
                    "statement": "在光合作用中，光反应发生在类囊体薄膜上。",
                    "correct": True,
                    "behaviour": {"enableRetry": True},
                },
            },
            {
                "library": "H5P.TrueFalse 1.8",
                "misconception": "把暗反应当成必须有光直接参与的过程",
                "params": {
                    "statement": "暗反应（碳反应）必须在光照直射下才能进行。",
                    "correct": False,
                    "behaviour": {"enableRetry": True},
                },
            },
            {
                "library": "H5P.MultiChoice 1.16",
                "misconception": "把有氧呼吸全部过程都归到细胞质基质",
                "params": {
                    "question": "下列关于细胞呼吸的叙述，正确的是？",
                    "answers": [
                        {"text": "有氧呼吸的主要过程在线粒体内完成", "correct": True},
                        {"text": "无氧呼吸只在细胞核中进行", "correct": False},
                        {"text": "细胞呼吸不需要酶的参与", "correct": False},
                        {"text": "有氧呼吸的产物只有二氧化碳", "correct": False},
                    ],
                },
            },
            {
                "library": "H5P.MultiChoice 1.16",
                "misconception": "混淆酶的专一性和高效性",
                "params": {
                    "question": "关于酶的作用特点，下列说法正确的是？",
                    "answers": [
                        {"text": "酶能在任意温度下保持最高活性", "correct": False},
                        {"text": "酶能为反应提供额外能量", "correct": False},
                        {"text": "酶具有专一性并降低反应活化能", "correct": True},
                        {"text": "酶在反应中被大量消耗", "correct": False},
                    ],
                },
            },
            {
                "library": "H5P.Blanks 1.14",
                "misconception": "混淆光合作用吸收和释放的气体",
                "params": {
                    "text": "光合作用释放的气体是 *氧气*，吸收的气体主要是 *二氧化碳*。",
                    "questions": ["*氧气*", "*二氧化碳*"],
                },
            },
        ],
    }


def test_valid_generated_question_set_passes():
    validate_generated_question_set(_valid_content())


def test_missing_misconception_rejected():
    content = copy.deepcopy(_valid_content())
    content["questions"][0].pop("misconception")
    with pytest.raises(H5PQualityError, match="misconception"):
        validate_generated_question_set(content)


def test_all_identical_misconceptions_rejected():
    content = copy.deepcopy(_valid_content())
    for question in content["questions"]:
        question["misconception"] = "同一个错误概念说明"
    with pytest.raises(H5PQualityError, match="misconception"):
        validate_generated_question_set(content)


def test_question_type_counts_enforced():
    content = copy.deepcopy(_valid_content())
    content["questions"] = content["questions"][:4]
    with pytest.raises(H5PQualityError, match="5 道题"):
        validate_generated_question_set(content)

    content = copy.deepcopy(_valid_content())
    content["questions"][4]["library"] = "H5P.TrueFalse 1.8"
    with pytest.raises(H5PQualityError, match="题型数量"):
        validate_generated_question_set(content)


def test_duplicate_question_rejected():
    content = copy.deepcopy(_valid_content())
    content["questions"][1]["params"]["statement"] = content["questions"][0]["params"]["statement"]
    with pytest.raises(H5PQualityError, match="重复|相似"):
        validate_generated_question_set(content)


def test_multi_choice_correct_answer_leak_rejected():
    content = copy.deepcopy(_valid_content())
    question = content["questions"][2]
    question["params"]["question"] = "有氧呼吸的主要过程在线粒体内完成吗？"
    with pytest.raises(H5PQualityError, match="直接包含正确选项"):
        validate_generated_question_set(content)


def test_true_false_answer_marker_leak_rejected():
    content = copy.deepcopy(_valid_content())
    content["questions"][0]["params"]["statement"] = "光反应发生在类囊体薄膜上（正确）"
    with pytest.raises(H5PQualityError, match="泄露"):
        validate_generated_question_set(content)


def test_blanks_answer_leak_in_stem_rejected():
    content = copy.deepcopy(_valid_content())
    content["questions"][4]["params"]["text"] = "氧气是气体，光合作用释放 *氧气*。"
    with pytest.raises(H5PQualityError, match="Blanks"):
        validate_generated_question_set(content)


def test_multi_choice_duplicate_options_rejected():
    content = copy.deepcopy(_valid_content())
    answers = content["questions"][2]["params"]["answers"]
    answers[1]["text"] = answers[0]["text"]
    with pytest.raises(H5PQualityError, match="选项文本重复"):
        validate_generated_question_set(content)


def test_arithmetic_false_claim_rejected():
    content = copy.deepcopy(_valid_content())
    content["questions"][0]["params"]["statement"] = "实验测得 12 × 3 = 37，因此可推出该反应吸热。"
    with pytest.raises(H5PQualityError, match="算式"):
        validate_generated_question_set(content)


def test_arithmetic_true_claim_passes():
    content = copy.deepcopy(_valid_content())
    content["questions"][0]["params"]["statement"] = "实验测得 12 × 3 = 36，因此该样本共有 36 个单位。"
    validate_generated_question_set(content)


def test_date_diff_claim_rejected():
    content = copy.deepcopy(_valid_content())
    content["questions"][0]["params"]["statement"] = "从2024年1月1日到2024年1月10日共10天，这是实验周期。"
    with pytest.raises(H5PQualityError, match="日期"):
        validate_generated_question_set(content)


def test_date_diff_claim_passes():
    content = copy.deepcopy(_valid_content())
    content["questions"][0]["params"]["statement"] = "从2024年1月1日到2024年1月10日共9天，这是实验周期。"
    validate_generated_question_set(content)


def test_invalid_calendar_date_in_true_claim_rejected():
    content = copy.deepcopy(_valid_content())
    content["questions"][0]["params"]["statement"] = "2025年2月30日完成了该实验并记录结果。"
    with pytest.raises(H5PQualityError, match="日期"):
        validate_generated_question_set(content)


def test_negative_question_allows_false_equation_as_correct_option():
    content = copy.deepcopy(_valid_content())
    question = content["questions"][3]
    question["params"]["question"] = "下列哪个等式是错误的？"
    for answer in question["params"]["answers"]:
        answer["correct"] = False
    question["params"]["answers"][1]["text"] = "6 × 7 = 41"
    question["params"]["answers"][1]["correct"] = True
    validate_generated_question_set(content)


def test_percent_equation_checked():
    content = copy.deepcopy(_valid_content())
    content["questions"][0]["params"]["statement"] = "15% of 200 = 30，因此符合题目给出的比例。"
    validate_generated_question_set(content)
    content["questions"][0]["params"]["statement"] = "15% of 200 = 35，因此符合题目给出的比例。"
    with pytest.raises(H5PQualityError, match="算式"):
        validate_generated_question_set(content)
