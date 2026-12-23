"""确定性校验 AI 生成的 H5P QuestionSet 出题质量。

结构校验（字段/类型）留在 routers/h5p.py；这里只做不依赖 LLM 的语义质量
检查，避免把有答案泄露、重复题或错误算式/日期的题卡发给学习者。
"""
from __future__ import annotations

import html
import re
from collections import Counter
from datetime import date
from difflib import SequenceMatcher
from typing import Any

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_KEY_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff]+", re.I)
_BLANK_RE = re.compile(r"\*([^*]+)\*")
_NEGATIVE_FRAME_RE = re.compile(
    r"错误|不正确|不成立|不对|哪[个项].{0,4}错|不属于|不包括|错误的是|说法错误的|不正确的是",
    re.I,
)
_TRUE_FALSE_LEAK_RE = re.compile(
    r"(?:答案|answer)\s*[：:为是]\s*(?:正确|错误|对|错|true|false)"
    r"|[（(]\s*(?:正确|错误|对|错|true|false)\s*[）)]\s*[。.!！]?$",
    re.I,
)
_DATE_CN_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_DATE_DIFF_RE = re.compile(
    r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(?:到|至|—|-|~|～)\s*"
    r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
    r"[^。；;！!\n]{0,16}?(?:共|一共|总共|相差|间隔)?\s*(\d+)\s*天"
)
_EQUATION_RE = re.compile(
    r"(?<![\d.])(-?\d+(?:\.\d+)?)\s*([+\-*/])\s*(?<![\d.])(\d+(?:\.\d+)?)\s*"
    r"[=＝]\s*(-?\d+(?:\.\d+)?)"
)
_PERCENT_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*%\s*(?:of|的)\s*(\d+(?:\.\d+)?)\s*"
    r"[=＝]\s*(-?\d+(?:\.\d+)?)",
    re.I,
)


class H5PQualityError(ValueError):
    """AI 生成题卡未通过确定性质量校验。"""


def _plain(value: Any) -> str:
    text = _HTML_TAG_RE.sub(" ", html.unescape(str(value or "")))
    return _WS_RE.sub(" ", text).strip()


def _key(value: Any) -> str:
    return _KEY_RE.sub("", _plain(value).casefold())


def _lib_name(library: Any) -> str:
    return str(library or "").strip().split(" ")[0]


def _is_true(value: Any) -> bool:
    return value is True or str(value).strip().lower() in {"true", "1"}


def _is_negative_frame(text: str) -> bool:
    return bool(_NEGATIVE_FRAME_RE.search(text or ""))


def _normalize_math_text(text: str) -> str:
    text = _plain(text).replace("−", "-").replace("×", "*").replace("·", "*")
    text = text.replace("x", "*").replace("X", "*").replace("÷", "/")
    return re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)


def _equation_truth(text: str) -> bool | None:
    """复算文本中出现的简单等式；没有等式返回 None。"""
    normalized = _normalize_math_text(text)
    checks: list[bool] = []

    for match in _PERCENT_RE.finditer(normalized):
        percent, whole, claimed = (float(match.group(i)) for i in (1, 2, 3))
        expected = percent / 100.0 * whole
        checks.append(abs(expected - claimed) <= 1e-6 * max(1.0, abs(claimed)))

    for match in _EQUATION_RE.finditer(normalized):
        left_a, operator, right_b, claimed = (
            match.group(1),
            match.group(2),
            match.group(3),
            match.group(4),
        )
        a, b, c = float(left_a), float(right_b), float(claimed)
        if operator == "+":
            expected = a + b
        elif operator == "-":
            expected = a - b
        elif operator == "*":
            expected = a * b
        else:
            if b == 0:
                checks.append(False)
                continue
            expected = a / b
        checks.append(abs(expected - c) <= 1e-6 * max(1.0, abs(c)))

    if not checks:
        return None
    return all(checks)


def _parse_cn_date(year: str, month: str, day: str) -> date | None:
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def _date_truth(text: str) -> bool | None:
    """校验正确内容里的日期：日历日期存在，天数差断言正确。"""
    normalized = _plain(text)
    if not _DATE_CN_RE.search(normalized):
        return None

    for match in _DATE_DIFF_RE.finditer(normalized):
        start = _parse_cn_date(match.group(1), match.group(2), match.group(3))
        end = _parse_cn_date(match.group(4), match.group(5), match.group(6))
        claimed_days = int(match.group(7))
        if start is None or end is None or abs((end - start).days) != claimed_days:
            return False

    for match in _DATE_CN_RE.finditer(normalized):
        if _parse_cn_date(match.group(1), match.group(2), match.group(3)) is None:
            return False
    return True


def _assert_true_claim(text: str, label: str) -> None:
    """正确内容的断言必须经得起确定性复算。"""
    plain = _plain(text)
    if not plain or _is_negative_frame(plain):
        return
    if _equation_truth(plain) is False:
        raise H5PQualityError(f"{label} 的算式经确定性复算不成立")
    if _date_truth(plain) is False:
        raise H5PQualityError(f"{label} 的日期/天数断言经确定性复算不成立")


def _check_duplicate_question(stems: list[tuple[int, str]], label: str) -> None:
    keys: list[str] = []
    for index, stem in stems:
        key = _key(stem)
        if key and len(key) >= 8:
            for previous_index, previous_key in enumerate(keys):
                if not previous_key:
                    continue
                if previous_key == key:
                    raise H5PQualityError(
                        f"{label} 第 {index + 1} 题与第 {previous_index + 1} 题重复"
                    )
                if len(key) >= 12 and len(previous_key) >= 12:
                    ratio = SequenceMatcher(None, previous_key, key).ratio()
                    if ratio >= 0.92:
                        raise H5PQualityError(
                            f"{label} 第 {index + 1} 题与第 {previous_index + 1} 题过于相似"
                        )
        keys.append(key)


def _check_true_false(params: dict, label: str) -> tuple[str, None]:
    statement = _plain(params.get("statement"))
    if _TRUE_FALSE_LEAK_RE.search(statement):
        raise H5PQualityError(f"{label} TrueFalse 题干泄露了正误答案标记")
    if _is_true(params.get("correct")):
        _assert_true_claim(statement, label)
    return statement, None


def _check_multi_choice(params: dict, label: str) -> tuple[str, None]:
    question = _plain(params.get("question"))
    answers = params.get("answers") or []
    negative_frame = _is_negative_frame(question)
    option_keys: list[str] = []
    correct_count = 0
    for answer in answers:
        if not isinstance(answer, dict):
            continue
        text = _plain(answer.get("text"))
        option_keys.append(_key(text))
        if _is_true(answer.get("correct")):
            correct_count += 1
            key = _key(text)
            if len(key) >= 2 and key in _key(question):
                raise H5PQualityError(f"{label} MultiChoice 题干直接包含正确选项文本")
            if not negative_frame:
                _assert_true_claim(text, label)
    if len(option_keys) != len(set(option_keys)):
        raise H5PQualityError(f"{label} MultiChoice 选项文本重复")
    if correct_count < 1:
        raise H5PQualityError(f"{label} MultiChoice 缺少正确选项")
    if not negative_frame:
        _assert_true_claim(question, label)
    return question, None


def _check_blanks(params: dict, label: str) -> tuple[str, None]:
    text = _plain(params.get("text"))
    blanks = [match.group(1).strip() for match in _BLANK_RE.finditer(text)]
    if not blanks or any(not blank for blank in blanks):
        raise H5PQualityError(f"{label} Blanks 缺少有效填空标记")
    stem_without_answers = _BLANK_RE.sub(" ", text)
    stem_key = _key(stem_without_answers)
    for blank in blanks:
        for alternative in re.split(r"[/／]", blank):
            key = _key(alternative)
            if len(key) >= 2 and key in stem_key:
                raise H5PQualityError(f"{label} Blanks 答案已出现在非填空题干中")
    return stem_without_answers, None


def _validate_question_quality(question: dict, index: int) -> str:
    label = f"第 {index + 1} 题"
    library = _lib_name(question.get("library"))
    params = question.get("params")
    if not isinstance(params, dict):
        raise H5PQualityError(f"{label} 缺少 params")

    if library == "H5P.TrueFalse":
        stem, _ = _check_true_false(params, label)
    elif library == "H5P.MultiChoice":
        stem, _ = _check_multi_choice(params, label)
    elif library == "H5P.Blanks":
        stem, _ = _check_blanks(params, label)
    else:
        raise H5PQualityError(f"{label} 不支持的质量校验题型: {library}")

    misconception = question.get("misconception")
    if not isinstance(misconception, str) or len(_plain(misconception)) < 4:
        raise H5PQualityError(f"{label} 缺少 misconception 错误概念说明")
    if len(_plain(misconception)) > 240:
        raise H5PQualityError(f"{label} misconception 说明过长")
    return stem


def validate_generated_question_set(content_json: dict) -> None:
    """对 AI 生成的 5 题 QuestionSet 做结构之外的质量校验。"""
    if not isinstance(content_json, dict):
        raise H5PQualityError("content_json 必须是对象")
    questions = content_json.get("questions")
    if not isinstance(questions, list):
        raise H5PQualityError("questions 必须是数组")
    if len(questions) != 5:
        raise H5PQualityError(f"必须恰好生成 5 道题，当前 {len(questions)} 道")

    libraries = [_lib_name(q.get("library")) if isinstance(q, dict) else "" for q in questions]
    counts = Counter(libraries)
    if counts != Counter({"H5P.TrueFalse": 2, "H5P.MultiChoice": 2, "H5P.Blanks": 1}):
        raise H5PQualityError(
            "题型数量必须是 2 道 TrueFalse、2 道 MultiChoice、1 道 Blanks"
        )

    stems: list[tuple[int, str]] = []
    misconceptions: list[str] = []
    for index, question in enumerate(questions):
        if not isinstance(question, dict):
            raise H5PQualityError(f"第 {index + 1} 题必须是对象")
        stems.append((index, _validate_question_quality(question, index)))
        misconceptions.append(_key(question.get("misconception")))

    _check_duplicate_question(stems, "H5P QuestionSet")
    if len(set(misconceptions)) < 2:
        raise H5PQualityError("5 道题的 misconception 不能全部相同")
