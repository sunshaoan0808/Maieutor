"""离线合成学习者评测：用三种虚拟学生批量作答同一份 H5P 题集。

只依赖注入的 `ask(system, user)` 回调，不绑定网络，便于单测；CLI 在
`backend/scripts/eval_h5p_virtual_learners.py` 里接 OpenAI-compatible 网关。
"""
from __future__ import annotations

import json
import re
from typing import Any, Awaitable, Callable

AskFn = Callable[[str, str], Awaitable[str]]

_BLANK_RE = re.compile(r"\*([^*]+)\*")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

PERSONAS: tuple[dict[str, str], ...] = (
    {
        "name": "zero",
        "label": "零基础",
        "instruction": "你没有学过本章，只凭题面的字面意思和日常常识作答；不会的就凭直觉选/填，不要展开推理。",
        "context_scope": "none",
    },
    {
        "name": "half",
        "label": "半懂",
        "instruction": "你刚读完本章开头，记得几个术语但没吃透细节和适用条件，容易把相近概念混在一起。",
        "context_scope": "skim",
    },
    {
        "name": "master",
        "label": "已掌握",
        "instruction": "你已系统学完本章，能准确区分概念、适用条件，并能完成应用判断。",
        "context_scope": "full",
    },
)

_SYSTEM_PROMPT = """你是一名正在做互动练习的学生。请独立回答下面所有题目，只输出一个 JSON 对象，不要 markdown 代码块，不要解释。
输出格式：
{"answers":[{"index":0,"answer":"..."}]}
答案格式：
- true_false：只能输出 "true" 或 "false"
- multi_choice：单选输出一个字母（如 "B"）；题目说明可多选时按字母序输出逗号分隔（如 "A,C"）
- fill_blank：按空格顺序填写，多个空用竖线分隔（如 "Paris|3"）
所有 index 都要作答，不要遗漏。"""


def _plain(value: Any) -> str:
    text = _HTML_TAG_RE.sub(" ", str(value or ""))
    return _WS_RE.sub(" ", text).strip()


def _lib_name(value: Any) -> str:
    return str(value or "").strip().split(" ")[0]


def _is_true(value: Any) -> bool:
    return value is True or str(value).strip().lower() in {"true", "1"}


def _normalize_text(value: Any) -> str:
    text = _plain(value).casefold()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", text)


def _public_question(question: dict, index: int) -> dict:
    library = _lib_name(question.get("library"))
    params = question.get("params") if isinstance(question.get("params"), dict) else {}
    if library == "H5P.TrueFalse":
        return {
            "index": index,
            "type": "true_false",
            "statement": _plain(params.get("statement")),
        }
    if library == "H5P.MultiChoice":
        answers = params.get("answers") if isinstance(params.get("answers"), list) else []
        options = [
            {"letter": chr(65 + i), "text": _plain(answer.get("text"))}
            for i, answer in enumerate(answers)
            if isinstance(answer, dict)
        ]
        multi_select = sum(1 for answer in answers if isinstance(answer, dict) and _is_true(answer.get("correct"))) > 1
        return {
            "index": index,
            "type": "multi_choice",
            "question": _plain(params.get("question")),
            "options": options,
            "multi_select": multi_select,
        }
    if library == "H5P.Blanks":
        text = _plain(params.get("text"))
        blanks = [match.group(1).strip() for match in _BLANK_RE.finditer(text)]
        counter = 0

        def _replace(_match: re.Match) -> str:
            nonlocal counter
            counter += 1
            return f"____({counter})"

        return {
            "index": index,
            "type": "fill_blank",
            "text_with_blanks": _BLANK_RE.sub(_replace, text),
            "blanks": len(blanks),
        }
    return {"index": index, "type": "unsupported", "library": library}


def _expected_answer(question: dict) -> Any:
    library = _lib_name(question.get("library"))
    params = question.get("params") if isinstance(question.get("params"), dict) else {}
    if library == "H5P.TrueFalse":
        return _is_true(params.get("correct"))
    if library == "H5P.MultiChoice":
        answers = params.get("answers") if isinstance(params.get("answers"), list) else []
        letters = [
            chr(65 + i)
            for i, answer in enumerate(answers)
            if isinstance(answer, dict) and _is_true(answer.get("correct"))
        ]
        return letters
    if library == "H5P.Blanks":
        text = _plain(params.get("text"))
        blanks: list[list[str]] = []
        for match in _BLANK_RE.finditer(text):
            token = match.group(1).strip()
            alternatives = [part.strip() for part in re.split(r"[/／]", token) if part.strip()]
            if alternatives:
                blanks.append(alternatives)
        questions = params.get("questions") if isinstance(params.get("questions"), list) else []
        if len(questions) == len(blanks):
            for i, shorthand in enumerate(questions):
                if not isinstance(shorthand, str):
                    continue
                token = shorthand.strip().strip("*")
                extras = [part.strip() for part in re.split(r"[/／]", token) if part.strip()]
                for extra in extras:
                    if extra and extra not in blanks[i]:
                        blanks[i].append(extra)
        return blanks
    return None


def _parse_bool_answer(answer: Any) -> bool | None:
    text = _plain(answer).casefold()
    if text in {"true", "t", "1", "yes", "y", "正确", "对", "是"}:
        return True
    if text in {"false", "f", "0", "no", "n", "错误", "错", "否"}:
        return False
    match = re.search(r"(true|false|正确|错误)", text)
    if not match:
        return None
    return match.group(1) in {"true", "正确"}


def _parse_letters_answer(answer: Any, question: dict) -> set[str] | None:
    params = question.get("params") if isinstance(question.get("params"), dict) else {}
    answers = params.get("answers") if isinstance(params.get("answers"), list) else []
    option_texts = {
        _normalize_text(answer.get("text")): chr(65 + i)
        for i, answer in enumerate(answers)
        if isinstance(answer, dict)
    }
    text = _plain(answer)
    key = _normalize_text(text)
    if key and key in option_texts:
        return {option_texts[key]}
    if re.fullmatch(r"[A-Fa-f\s,，、;；/]+", text):
        letters = {match.upper() for match in re.findall(r"[A-Fa-f]", text)}
        if letters:
            return letters
    letters = {
        match.upper()
        for match in re.findall(r"(?<![A-Za-z])[A-Fa-f](?![A-Za-z])", text)
    }
    return letters or None


def _parse_blank_answer(answer: Any, expected: list[list[str]]) -> list[str] | None:
    if isinstance(answer, list):
        parts = [str(part) for part in answer]
    else:
        text = _plain(answer)
        parts = [part.strip() for part in re.split(r"[|｜]", text)]
    if len(parts) == 1 and len(expected) > 1 and "," in parts[0]:
        parts = [part.strip() for part in parts[0].split(",")]
    return parts if parts else None


def grade_answer(question: dict, answer: Any) -> tuple[float, dict]:
    """返回 (0..1 得分, 期望答案与解析结果)，供报告与单测使用。"""
    library = _lib_name(question.get("library"))
    params = question.get("params") if isinstance(question.get("params"), dict) else {}
    expected = _expected_answer(question)

    if library == "H5P.TrueFalse":
        parsed = _parse_bool_answer(answer)
        correct = parsed is True if expected else parsed is False
        return (1.0 if correct else 0.0), {"expected": expected, "parsed": parsed, "correct": correct}

    if library == "H5P.MultiChoice":
        expected_set = set(expected or [])
        parsed = _parse_letters_answer(answer, question)
        correct = bool(parsed) and parsed == expected_set
        return (1.0 if correct else 0.0), {
            "expected": sorted(expected_set),
            "parsed": sorted(parsed) if parsed else None,
            "correct": correct,
        }

    if library == "H5P.Blanks":
        blanks = expected or []
        parsed_parts = _parse_blank_answer(answer, blanks)
        if not parsed_parts:
            return 0.0, {"expected": blanks, "correct": False, "score": 0.0}
        if len(blanks) == 1 and len(parsed_parts) > 1:
            parsed_parts = ["|".join(parsed_parts)]
        scores: list[float] = []
        matched: list[bool] = []
        for i, alternatives in enumerate(blanks):
            got = parsed_parts[i] if i < len(parsed_parts) else ""
            alternatives_keys = [_normalize_text(part) for part in alternatives]
            ok = _normalize_text(got) in alternatives_keys and _normalize_text(got) != ""
            matched.append(ok)
            scores.append(1.0 if ok else 0.0)
        score = sum(scores) / len(scores) if scores else 0.0
        return score, {
            "expected": blanks,
            "parsed": parsed_parts,
            "per_blank": matched,
            "correct": score >= 1.0,
            "score": score,
        }

    return 0.0, {"expected": None, "correct": False}


def _extract_json(text: str) -> Any:
    clean = str(text or "").lstrip("\ufeff").strip()
    clean = re.sub(r"<think>.*?</think>", "", clean, flags=re.I | re.S).strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", clean, flags=re.I | re.S)
    if fenced:
        clean = fenced.group(1).strip()
    try:
        return json.loads(clean)
    except json.JSONDecodeError:
        start, end = clean.find("{"), clean.rfind("}")
        if start != -1 and end > start:
            return json.loads(clean[start : end + 1])
        raise


def _parse_answers_payload(text: str) -> dict[int, Any]:
    data = _extract_json(text)
    if isinstance(data, dict):
        items = data.get("answers") or data.get("results") or []
    elif isinstance(data, list):
        items = data
    else:
        items = []
    parsed: dict[int, Any] = {}
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        raw_index = item.get("index", i)
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            continue
        parsed[index] = item.get("answer")
    return parsed


def _context_for(scope: str, chapter_title: str, chapter_text: str) -> str:
    text = _plain(chapter_text)
    if scope == "none":
        return ""
    if scope == "skim":
        preview = text[:900]
        return f"章节标题：{chapter_title}\n你只看过开头这几句：\n{preview}"
    return f"章节标题：{chapter_title}\n章节正文：\n{text[:9000]}"


async def run_eval(
    content: dict,
    chapter_text: str,
    ask: AskFn,
    *,
    model: str = "",
    chapter_title: str = "",
    personas: tuple[dict[str, str], ...] = PERSONAS,
) -> dict:
    questions = content.get("questions") if isinstance(content, dict) else None
    if not isinstance(questions, list) or not questions:
        raise ValueError("content.questions 为空，无法评测")
    if not callable(ask):
        raise TypeError("ask 必须是 async callable(system, user)")

    public_questions = [_public_question(question, i) for i, question in enumerate(questions)]
    persona_reports: list[dict] = []
    answers_by_persona: dict[str, dict[int, Any]] = {}

    for persona in personas:
        context = _context_for(persona["context_scope"], chapter_title, chapter_text)
        user_prompt = (
            f"你的身份设定（{persona['label']}）：{persona['instruction']}\n"
            + (f"\n{context}\n" if context else "\n（没有任何章节资料可看）\n")
            + "\n以下是题目：\n"
            + json.dumps(public_questions, ensure_ascii=False, indent=2)
            + "\n\n请按系统要求只输出 JSON 作答。"
        )
        raw_text = ""
        errors: list[str] = []
        answers: dict[int, Any] = {}
        try:
            raw_text = await ask(_SYSTEM_PROMPT, user_prompt)
            answers = _parse_answers_payload(raw_text)
        except Exception as exc:  # noqa: BLE001 - 评测报告记录失败原因而不是伪装成功
            errors.append(f"{type(exc).__name__}: {exc}")

        answers_by_persona[persona["name"]] = answers
        item_rows: list[dict] = []
        total_score = 0.0
        correct_count = 0
        for index, question in enumerate(questions):
            answer = answers.get(index)
            score, detail = grade_answer(question, answer)
            total_score += score
            if detail.get("correct"):
                correct_count += 1
            item_rows.append(
                {
                    "index": index,
                    "answer": answer,
                    "score": round(score, 4),
                    "correct": bool(detail.get("correct")),
                    "detail": detail,
                }
            )
        total = len(questions)
        persona_reports.append(
            {
                "name": persona["name"],
                "label": persona["label"],
                "correct": correct_count,
                "total": total,
                "accuracy": round(correct_count / total, 4) if total else 0.0,
                "average_score": round(total_score / total, 4) if total else 0.0,
                "items": item_rows,
                "errors": errors,
                "raw_preview": raw_text[:500] if errors else "",
            }
        )

    report_questions: list[dict] = []
    hard_indexes: list[int] = []
    easy_indexes: list[int] = []
    discriminating_indexes: list[int] = []
    suspicious_indexes: list[int] = []
    for index, question in enumerate(questions):
        results = {
            persona["name"]: bool(
                answers_by_persona.get(persona["name"], {}) and
                grade_answer(question, answers_by_persona[persona["name"]].get(index))[1].get("correct")
            )
            for persona in personas
        }
        hard = not results.get("master", False)
        easy = bool(results.get("zero"))
        discriminating = bool(results.get("master")) and not easy
        suspicious = easy and (
            not results.get("half", False) or not results.get("master", False)
        )
        if hard:
            hard_indexes.append(index)
        if easy:
            easy_indexes.append(index)
        if discriminating:
            discriminating_indexes.append(index)
        if suspicious:
            suspicious_indexes.append(index)
        public = public_questions[index]
        report_questions.append(
            {
                "index": index,
                "type": public.get("type"),
                "library": _lib_name(question.get("library")),
                "stem": public.get("statement")
                or public.get("question")
                or public.get("text_with_blanks")
                or "",
                "misconception": question.get("misconception"),
                "persona_correct": results,
                "correct_personas": sum(1 for value in results.values() if value),
                "hard": hard,
                "easy": easy,
                "discriminating": discriminating,
                "suspicious": suspicious,
                "expected": _expected_answer(question),
            }
        )

    by_name = {report["name"]: report for report in persona_reports}
    has_master = "master" in by_name
    has_half = "half" in by_name
    has_zero = "zero" in by_name
    master_acc = by_name.get("master", {}).get("accuracy", 0.0)
    half_acc = by_name.get("half", {}).get("accuracy", 0.0)
    zero_acc = by_name.get("zero", {}).get("accuracy", 0.0)
    master_ge_half = master_acc >= half_acc if has_master and has_half else None
    half_ge_zero = half_acc >= zero_acc if has_half and has_zero else None
    ladder_ok = (
        has_master
        and has_zero
        and master_acc > 0
        and master_acc >= zero_acc
        and (not has_half or (master_acc >= half_acc >= zero_acc))
    )
    ladder = {
        "master_ge_half": master_ge_half,
        "half_ge_zero": half_ge_zero,
        "ok": ladder_ok,
        "separation": round(master_acc - zero_acc, 4),
    }
    warnings: list[str] = []
    if ladder["separation"] < 0.3:
        warnings.append("low_discrimination")
    if easy_indexes and len(easy_indexes) * 2 > len(questions):
        warnings.append("many_too_easy")
    if hard_indexes:
        warnings.append("master_failed_questions")
    return {
        "model": model,
        "chapter_title": chapter_title,
        "question_count": len(questions),
        "personas": persona_reports,
        "questions": report_questions,
        "ladder": ladder,
        "hard_indexes": hard_indexes,
        "easy_indexes": easy_indexes,
        "discriminating_indexes": discriminating_indexes,
        "suspicious_indexes": suspicious_indexes,
        "warnings": warnings,
    }


def report_to_markdown(report: dict) -> str:
    lines = [
        f"# 合成学习者 H5P 评测报告",
        "",
        f"- 模型：{report.get('model') or '(未记录)'}",
        f"- 章节：{report.get('chapter_title') or '(未记录)'}",
        f"- 题数：{report.get('question_count')}",
        "",
        "## 学习者表现",
        "",
        "| 学习者 | 答对 | 正确率 | 平均分 | 错误 |",
        "|---|---|---|---|---|",
    ]
    for persona in report.get("personas", []):
        errors = "; ".join(persona.get("errors") or []) or "-"
        lines.append(
            f"| {persona['label']} ({persona['name']}) | {persona['correct']}/{persona['total']} | "
            f"{persona['accuracy'] * 100:.1f}% | {persona['average_score'] * 100:.1f}% | {errors} |"
        )
    ladder = report.get("ladder", {})
    lines.extend(
        [
            "",
            f"梯度校验（已掌握 ≥ 半懂 ≥ 零基础）：{'通过' if ladder.get('ok') else '未通过'}",
            "",
            "## 分题结果",
            "",
            "| # | 题型 | 零基础 | 半懂 | 已掌握 | 卡点 | 可疑泄露 | misconception |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for question in report.get("questions", []):
        results = question.get("persona_correct", {})
        marks = []
        for name in ("zero", "half", "master"):
            marks.append("✓" if results.get(name) else "✗")
        stem = str(question.get("stem") or "").replace("|", "／").replace("\n", " ")
        if len(stem) > 48:
            stem = stem[:47] + "…"
        misconception = str(question.get("misconception") or "-").replace("|", "／")
        lines.append(
            f"| {question['index'] + 1} | {question.get('type')} | {' | '.join(marks)} | "
            f"{'是' if question.get('hard') else '-'} | {'是' if question.get('suspicious') else '-'} | "
            f"{misconception} |"
        )
        lines.append(f"| ↳ 题干 | {stem} | | | | | |")
    if report.get("hard_indexes"):
        lines.append("")
        lines.append("卡点题号：" + ", ".join(str(i + 1) for i in report["hard_indexes"]))
    if report.get("easy_indexes"):
        lines.append("")
        lines.append("零基础也能答对（可能过易/靠常识）：" + ", ".join(str(i + 1) for i in report["easy_indexes"]))
    if report.get("discriminating_indexes"):
        lines.append("")
        lines.append("真正区分掌握程度：" + ", ".join(str(i + 1) for i in report["discriminating_indexes"]))
    if report.get("suspicious_indexes"):
        lines.append("")
        lines.append("可疑泄露（零基础对但半懂/已掌握错）：" + ", ".join(str(i + 1) for i in report["suspicious_indexes"]))
    if report.get("warnings"):
        lines.append("")
        lines.append("告警：" + ", ".join(report["warnings"]))
    return "\n".join(lines)
