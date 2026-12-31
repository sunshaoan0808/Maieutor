"""H5P 互动课件路由"""
import io
import json
import mimetypes
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.auth import get_current_user
from app.database import get_db
from app.i18n import language_instruction, user_locale
from app.models.h5p import H5PPackage
from app.models.material import Material
from app.models.user import User
from app.services.chapter_challenge_ai import is_outline_only_content
from app.services.chapter_quiz_ai import parse_json
from app.services.chapter_quiz_service import owned_chapter
from app.services.chapter_text import resolve_chapter_text
from app.services.h5p_quality import validate_generated_question_set
from app.services.h5p_virtual_learner_eval import PERSONAS, run_eval
from app.utils.ownership import get_owned_row
from app.utils.paths import get_uploads_dir
from app.utils.utc import to_utc_iso, utc_now_db

router = APIRouter()

# 支持的 H5P 库
SUPPORTED_LIBRARIES = {
    "H5P.TrueFalse",
    "H5P.MultiChoice",
    "H5P.Blanks",
    "H5P.QuestionSet",
}

# 最大上传文件大小 (20MB)
MAX_UPLOAD_SIZE = 20 * 1024 * 1024


async def _get_provider(db: AsyncSession, user_id: int):
    """获取 AI provider，参考 chapter_challenge_service 的写法"""
    provider = await AIProviderFactory.create_provider(db=db, scenario="review", user_id=user_id)
    language = language_instruction(await user_locale(db, user_id))
    await db.commit()
    return provider, language


def _provider_usage_total(provider) -> int:
    """Read the provider's last reported token usage (0 when unavailable)."""
    getter = getattr(provider, "get_last_usage", None)
    if not callable(getter):
        return 0
    try:
        usage = getter() or {}
    except Exception:
        return 0
    if not isinstance(usage, dict):
        return 0
    total = usage.get("total_tokens")
    if total is None:
        total = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
    try:
        return max(0, int(total or 0))
    except (TypeError, ValueError):
        return 0


async def _evaluate_discrimination(
    provider,
    content_json: dict,
    chapter_text: str,
    chapter_title: str,
    *,
    max_tokens: int | None = None,
    usage: dict | None = None,
):
    """用轻量合成学习者评测生成题集的区分度（仅零基础 + 已掌握）。"""
    async def ask(system_prompt: str, user_prompt: str) -> str:
        response = await provider.chat(
            [{"role": "user", "content": user_prompt}],
            system_prompt=system_prompt,
            max_tokens=max_tokens,
        )
        if usage is not None:
            usage["tokens"] = usage.get("tokens", 0) + _provider_usage_total(provider)
        return response

    # 只跑两档人设，控制生成延迟；区分度 = 已掌握 - 零基础
    return await run_eval(
        content_json,
        chapter_text,
        ask,
        model=str(getattr(provider, "model", "") or ""),
        chapter_title=chapter_title,
        personas=(PERSONAS[0], PERSONAS[2]),
    )


def _eval_usable(report: dict | None) -> bool:
    """两个虚拟学习者都真的返回了作答才算有效评测；否则视为评测不可用。"""
    if not isinstance(report, dict):
        return False
    personas = report.get("personas") or []
    if len(personas) != 2:
        return False
    return all(any(item.get("answer") is not None for item in p.get("items", [])) for p in personas)


def _needs_discrimination_retry(report: dict, question_count: int) -> bool:
    if not question_count:
        return False
    separation = (report.get("ladder") or {}).get("separation", 0) or 0
    easy_indexes = report.get("easy_indexes") or []
    return separation < 0.3 or len(easy_indexes) * 2 > question_count


_JSON_ESCAPE_CHARS = set('"\\/bfnrtu')


def _repair_json_common_slips(text: str) -> str:
    """Repair common LLM JSON slips without touching valid JSON.

    Handles unescaped control chars/newlines inside strings, LaTeX-style
    invalid backslash escapes (e.g. ``\\alpha``), and trailing commas.
    """
    out: list[str] = []
    in_string = False
    escaping = False
    for ch in text:
        if in_string:
            if escaping:
                if ch in _JSON_ESCAPE_CHARS:
                    out.append(ch)
                else:
                    out.append("\\" + ch)
                escaping = False
                continue
            if ch == "\\":
                out.append(ch)
                escaping = True
                continue
            if ch == '"':
                in_string = False
                out.append(ch)
                continue
            if ch == "\n":
                out.append("\\n")
                continue
            if ch == "\r":
                out.append("\\r")
                continue
            if ch == "\t":
                out.append("\\t")
                continue
            if ord(ch) < 0x20:
                out.append("\\u%04x" % ord(ch))
                continue
            out.append(ch)
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            continue
        if ch in "}]":
            while out and out[-1] in " \t\r\n":
                out.pop()
            if out and out[-1] == ",":
                out.pop()
        out.append(ch)
    return "".join(out)


def _parse_h5p_json(text: str) -> dict:
    """Parse model JSON, retrying once after repairing common syntax slips."""
    try:
        return parse_json(text)
    except Exception as first_error:
        repaired = _repair_json_common_slips(str(text or ""))
        if repaired and repaired != text:
            try:
                return parse_json(repaired)
            except Exception:
                pass
        raise first_error


async def _generate_h5p_content_with_quality(
    provider,
    language: str,
    chapter_title: str,
    body: str,
    *,
    generation_max_tokens: int,
    eval_max_tokens: int,
    usage_sink: dict | None = None,
) -> tuple[dict, dict | None, bool, int]:
    """Generate + validate + quick learner evaluation; shared by HTTP and daily pregen.

    ``usage_sink`` (optional) is updated in place with cumulative token usage so
    callers such as the daily worker can still charge failed attempts.
    """
    prompt = _build_generation_prompt(chapter_title, body)
    content_json = None
    last_error = None
    discrimination_retry_used = False
    learner_eval = None
    usage = usage_sink if usage_sink is not None else {"tokens": 0}
    usage.setdefault("tokens", 0)
    for attempt in range(3):
        try:
            text = await provider.chat(
                [{"role": "user", "content": prompt}],
                system_prompt=language,
                max_tokens=generation_max_tokens,
            )
            usage["tokens"] += _provider_usage_total(provider)
            if bool(getattr(provider, "last_response_truncated", False)):
                raise ValueError(
                    f"模型输出达到 max_tokens={generation_max_tokens} 上限被截断，"
                    "请精简各题反馈文字后输出完整 JSON"
                )
            candidate = _parse_h5p_json(text)
            _validate_question_set(candidate)
            validate_generated_question_set(candidate)
        except Exception as e:
            last_error = e
            content_json = None
            if attempt < 2:
                prompt = f"{prompt}\n\n上一次输出不合规：{e}\n请严格按照格式输出有效 JSON，并修正上述质量问题。"
            continue

        # 结构+语义校验通过后，用合成学习者快速测区分度；过易则加严 prompt 重出一次
        try:
            eval_report = await _evaluate_discrimination(
                provider,
                candidate,
                body,
                chapter_title,
                max_tokens=eval_max_tokens,
                usage=usage,
            )
        except Exception:
            eval_report = None
        usable_eval = _eval_usable(eval_report)
        if (
            eval_report is not None
            and usable_eval
            and not discrimination_retry_used
            and attempt < 2
            and _needs_discrimination_retry(eval_report, len(candidate.get("questions") or []))
        ):
            discrimination_retry_used = True
            separation = (eval_report.get("ladder") or {}).get("separation", 0)
            easy_count = len(eval_report.get("easy_indexes") or [])
            last_error = RuntimeError(
                f"合成学习者评测区分度不足（已掌握-零基础正确率差 {separation}，零基础答对 {easy_count} 题）"
            )
            prompt = (
                f"{prompt}\n\n上一次题集虽然格式合规，但合成学习者评测显示区分度不足："
                f"零基础正确率与已掌握正确率差距仅 {separation}，有 {easy_count} 道题零基础也能答对。"
                "请重新出题：提高干扰项的迷惑性，判断题设置需要理解本章适用条件才能判断的对错边界，"
                "填空题避免直接抄题干关键词，减少只靠常识即可答对的题。"
            )
            continue

        content_json = candidate
        learner_eval = eval_report if usable_eval else None
        break
    if content_json is None:
        raise HTTPException(status_code=503, detail=f"互动课件生成失败，请重试：{last_error}")
    return content_json, learner_eval, discrimination_retry_used, int(usage.get("tokens") or 0)


async def _save_generated_h5p_package(db, uid: int, chapter, content_json: dict):
    title = f"{chapter.title} · 互动课件"
    if len(title) > 200:
        title = title[:200]
    existing = (
        await db.execute(
            select(H5PPackage)
            .where(
                H5PPackage.user_id == uid,
                H5PPackage.chapter_id == chapter.id,
                H5PPackage.source == "ai",
            )
            .order_by(H5PPackage.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.title = title
        existing.h5p_json = {**(existing.h5p_json or {}), "title": title}
        existing.content_json = content_json
        await db.flush()
        await db.commit()
        await db.refresh(existing)
        return existing
    pkg = H5PPackage(
        user_id=uid,
        material_id=chapter.material_id,
        chapter_id=chapter.id,
        title=title,
        main_library="H5P.QuestionSet",
        h5p_json={
            "title": title,
            "mainLibrary": "H5P.QuestionSet",
            "license": "U",
            "embedTypes": ["div"],
            "preloadedDependencies": [],
        },
        content_json=content_json,
        source="ai",
    )
    db.add(pkg)
    await db.flush()
    await db.commit()
    await db.refresh(pkg)
    return pkg


async def _close_provider(provider):
    """安全关闭 provider"""
    try:
        await close_provider_safely(provider)
    except Exception:
        pass


def _validate_single_question(lib_name: str, params: dict, label: str) -> None:
    """按题型校验单个题的 params。"""
    if not isinstance(params, dict):
        raise ValueError(f"{label} 缺少 params")

    if lib_name == "H5P.TrueFalse":
        statement = params.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            raise ValueError(f"{label} TrueFalse statement 不能为空")
        if params.get("correct") not in (True, False, "true", "false"):
            raise ValueError(f"{label} TrueFalse correct 必须为 true/false")

    elif lib_name == "H5P.MultiChoice":
        answers = params.get("answers")
        if not isinstance(answers, list) or len(answers) == 0:
            raise ValueError(f"{label} MultiChoice answers 不能为空")
        has_correct = False
        for a in answers:
            if not isinstance(a, dict) or not isinstance(a.get("text"), str):
                raise ValueError(f"{label} MultiChoice answer 格式错误")
            if a.get("correct") is True:
                has_correct = True
        if not has_correct:
            raise ValueError(f"{label} MultiChoice 必须至少有一个正确答案")

    elif lib_name == "H5P.Blanks":
        text = params.get("text")
        if not isinstance(text, str) or "*" not in text:
            raise ValueError(f"{label} Blanks text 必须用 *答案* 标空")
        blanks_questions = params.get("questions")
        if blanks_questions is not None and not isinstance(blanks_questions, list):
            raise ValueError(f"{label} Blanks questions 必须是数组")

    elif lib_name == "H5P.QuestionSet":
        _validate_question_set(params)

    else:
        raise ValueError(f"{label} 不支持的 library: {lib_name}")


def _validate_question_set(content_json: dict) -> None:
    """校验 QuestionSet 结构"""
    if not isinstance(content_json, dict):
        raise ValueError("content_json 必须是对象")

    if content_json.get("library") or content_json.get("params"):
        # 某些导出格式把单题包在 library/params 里
        inner_params = content_json.get("params")
        inner_lib = str(content_json.get("library") or "").split(" ")[0]
        if not inner_lib:
            raise ValueError("content_json 缺少 library")
        _validate_single_question(inner_lib, inner_params, "content")
        return

    questions = content_json.get("questions")
    if not isinstance(questions, list) or len(questions) == 0:
        raise ValueError("questions 不能为空")

    for idx, q in enumerate(questions):
        if not isinstance(q, dict):
            raise ValueError(f"questions[{idx}] 必须是对象")
        library = q.get("library")
        if not library:
            raise ValueError(f"questions[{idx}] 缺少 library")
        lib_name = str(library).split(" ")[0]
        if lib_name not in SUPPORTED_LIBRARIES:
            raise ValueError(f"questions[{idx}] 不支持的 library: {lib_name}")
        if lib_name == "H5P.QuestionSet":
            raise ValueError(f"questions[{idx}] 不支持嵌套 QuestionSet")
        _validate_single_question(lib_name, q.get("params"), f"questions[{idx}]")


def _build_generation_prompt(chapter_title: str, chapter_content: str) -> str:
    """构建生成 H5P QuestionSet 的 prompt"""
    return f"""生成一个 H5P QuestionSet 互动课件，包含 5 道题：2 道 TrueFalse、2 道 MultiChoice、1 道 Blanks。
题目必须来自本章正文，中文反馈。硬性要求：
1. 每道题必须带 misconception 字段，用一句中文说明该题针对的常见错误概念或错误做法（不能全部相同、不能写成正确答案）。
2. 题干不得直接出现正确选项原文；TrueFalse 题干不得出现“（正确）/（错误）/答案：正确”等答案标记。
3. 五道题不得重复或只做同义改写，相邻题要考察不同知识点/角度。
4. 题干或正确项中若含算式或日期，必须确定性成立（例如 12×3=36；2024年1月1日到1月10日共9天）。

章节标题：{chapter_title}
章节正文：
{chapter_content[:15000]}

只输出 JSON，格式如下（不要 markdown 代码块，不要额外文本）：
{{
  "intro": "本章互动练习，共 5 题",
  "progressText": "第 @current 题 / 共 @total 题",
  "passPercent": 60,
  "overallFeedback": [
    {{"from": 0, "to": 49, "feedback": "继续努力，再复习一遍本章内容"}},
    {{"from": 50, "to": 100, "feedback": "做得好！掌握了本章核心知识"}}
  ],
  "questions": [
    {{
      "library": "H5P.TrueFalse 1.8",
      "misconception": "把必要条件误当成充分条件",
      "params": {{
        "statement": "根据本章内容，...",
        "correct": true,
        "behaviour": {{"enableRetry": true, "enableSolutionsButton": true, "feedbackOnCorrect": "...", "feedbackOnWrong": "..."}},
        "l10n": {{"true": "正确", "false": "错误"}}
      }}
    }},
    {{
      "library": "H5P.TrueFalse 1.8",
      "misconception": "把必要条件误当成充分条件",
      "params": {{
        "statement": "根据本章内容，...",
        "correct": false,
        "behaviour": {{"enableRetry": true, "enableSolutionsButton": true, "feedbackOnCorrect": "...", "feedbackOnWrong": "..."}},
        "l10n": {{"true": "正确", "false": "错误"}}
      }}
    }},
    {{
      "library": "H5P.MultiChoice 1.16",
      "misconception": "只看局部条件忽略适用范围",
      "params": {{
        "question": "根据本章内容，...？",
        "answers": [
          {{"text": "选项A", "correct": true, "tipsAndFeedback": {{"chosenFeedback": "...", "notChosenFeedback": "..."}}}},
          {{"text": "选项B", "correct": false, "tipsAndFeedback": {{"chosenFeedback": "...", "notChosenFeedback": "..."}}}},
          {{"text": "选项C", "correct": false, "tipsAndFeedback": {{"chosenFeedback": "...", "notChosenFeedback": "..."}}}},
          {{"text": "选项D", "correct": false, "tipsAndFeedback": {{"chosenFeedback": "...", "notChosenFeedback": "..."}}}}
        ],
        "UI": {{"checkAnswerButton": "检查", "showSolutionButton": "查看答案", "tryAgainButton": "重试"}},
        "l10n": {{"correct": "正确", "incorrect": "错误", "shouldSelect": "选择一个答案", "shouldSelectOne": "只能选一个"}}
      }}
    }},
    {{
      "library": "H5P.MultiChoice 1.16",
      "misconception": "只看局部条件忽略适用范围",
      "params": {{
        "question": "根据本章内容，...？",
        "answers": [
          {{"text": "选项A", "correct": false, "tipsAndFeedback": {{"chosenFeedback": "...", "notChosenFeedback": "..."}}}},
          {{"text": "选项B", "correct": true, "tipsAndFeedback": {{"chosenFeedback": "...", "notChosenFeedback": "..."}}}},
          {{"text": "选项C", "correct": false, "tipsAndFeedback": {{"chosenFeedback": "...", "notChosenFeedback": "..."}}}},
          {{"text": "选项D", "correct": false, "tipsAndFeedback": {{"chosenFeedback": "...", "notChosenFeedback": "..."}}}}
        ],
        "UI": {{"checkAnswerButton": "检查", "showSolutionButton": "查看答案", "tryAgainButton": "重试"}},
        "l10n": {{"correct": "正确", "incorrect": "错误", "shouldSelect": "选择一个答案", "shouldSelectOne": "只能选一个"}}
      }}
    }},
    {{
      "library": "H5P.Blanks 1.14",
      "misconception": "混淆相邻的两个核心术语",
      "params": {{
        "text": "句子中用 *答案* 标空，可多个空",
        "questions": ["*答案1*", "*答案2*"],
        "behaviour": {{"enableRetry": true, "enableSolutionsButton": true}},
        "l10n": {{"checkAnswer": "检查", "showSolution": "查看答案", "tryAgain": "重试", "correctText": "正确", "incorrectText": "错误"}}
      }}
    }}
  ]
}}"""


def _validate_upload_h5p(h5p_json: dict, content_json: dict) -> str:
    """校验上传的 H5P 包，返回 main_library"""
    main_library = h5p_json.get("mainLibrary")
    if not main_library:
        raise ValueError("h5p.json 缺少 mainLibrary")

    lib_name = str(main_library).split(" ")[0]
    if lib_name not in SUPPORTED_LIBRARIES:
        raise ValueError(f"暂不支持该 H5P 内容类型: {lib_name}")

    if lib_name == "H5P.QuestionSet":
        _validate_question_set(content_json)
    else:
        _validate_single_question(lib_name, content_json, "content.json")

    return lib_name


@router.get("/chapters/{chapter_id}")
async def list_packages(
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """列出章节下的互动课件"""
    uid = current_user.id
    
    chapter = await owned_chapter(db, uid, chapter_id)
    
    result = await db.execute(
        select(H5PPackage)
        .where(H5PPackage.chapter_id == chapter_id)
        .order_by(H5PPackage.created_at.desc(), H5PPackage.id.desc())
    )
    packages = result.scalars().all()
    
    return {
        "items": [
            {
                "id": p.id,
                "title": p.title,
                "main_library": p.main_library,
                "source": p.source,
                "created_at": to_utc_iso(p.created_at),
            }
            for p in packages
        ]
    }


@router.get("/{package_id}")
async def get_package(
    package_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取互动课件详情"""
    uid = current_user.id
    
    pkg = await get_owned_row(db, H5PPackage, package_id, uid, not_found_detail="互动课件不存在")
    
    return {
        "id": pkg.id,
        "chapter_id": pkg.chapter_id,
        "title": pkg.title,
        "main_library": pkg.main_library,
        "source": pkg.source,
        "h5p": pkg.h5p_json,
        "content": pkg.content_json,
        "asset_base": f"/api/h5p/{pkg.id}/assets",
    }


@router.post("/chapters/{chapter_id}/generate")
async def generate_package(
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """AI 生成互动课件"""
    uid = current_user.id
    
    chapter = await owned_chapter(db, uid, chapter_id)
    
    # 获取章节正文
    material = await db.get(Material, chapter.material_id)
    body, _ = resolve_chapter_text(material.content, chapter, force_material=True)
    
    if not body.strip() or len(body) < 200 or is_outline_only_content(body):
        raise HTTPException(status_code=422, detail="本章内容太少，无法生成互动课件")
    
    provider, language = await _get_provider(db, uid)
    try:
        from app.config import settings

        content_json, learner_eval, discrimination_retry_used, _tokens = (
            await _generate_h5p_content_with_quality(
                provider,
                language,
                chapter.title,
                body,
                generation_max_tokens=int(settings.H5P_GENERATION_MAX_TOKENS),
                eval_max_tokens=int(settings.H5P_EVAL_MAX_TOKENS),
            )
        )
        pkg = await _save_generated_h5p_package(db, uid, chapter, content_json)
        
        response = {
            "id": pkg.id,
            "chapter_id": pkg.chapter_id,
            "title": pkg.title,
            "main_library": pkg.main_library,
            "source": pkg.source,
            "h5p": pkg.h5p_json,
            "content": pkg.content_json,
            "asset_base": f"/api/h5p/{pkg.id}/assets",
        }
        if learner_eval:
            response["quality"] = {
                "learner_eval": {
                    "discrimination_retried": discrimination_retry_used,
                    "ladder": learner_eval.get("ladder"),
                    "warnings": learner_eval.get("warnings") or [],
                    "easy_indexes": learner_eval.get("easy_indexes") or [],
                    "discriminating_indexes": learner_eval.get("discriminating_indexes") or [],
                    "personas": [
                        {
                            "name": p.get("name"),
                            "label": p.get("label"),
                            "correct": p.get("correct"),
                            "total": p.get("total"),
                            "accuracy": p.get("accuracy"),
                        }
                        for p in learner_eval.get("personas") or []
                    ],
                }
            }
        return response
    finally:
        await _close_provider(provider)


@router.post("/chapters/{chapter_id}/upload")
async def upload_package(
    chapter_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """上传 .h5p 包"""
    uid = current_user.id
    
    chapter = await owned_chapter(db, uid, chapter_id)
    
    # 读取文件内容（分段读取，限制大小）
    content = b""
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)  # 1MB chunks
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_UPLOAD_SIZE:
            raise HTTPException(status_code=413, detail="文件过大，最大 20 MB")
        content += chunk
    
    # 解析 zip
    try:
        zip_file = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=422, detail="不是有效的 H5P 包")
    
    # 检查必要文件
    if "h5p.json" not in zip_file.namelist():
        raise HTTPException(status_code=422, detail="缺少 h5p.json")
    if "content/content.json" not in zip_file.namelist():
        raise HTTPException(status_code=422, detail="缺少 content/content.json")
    
    # 读取 h5p.json 和 content.json
    try:
        h5p_json = json.loads(zip_file.read("h5p.json").decode("utf-8"))
        content_json = json.loads(zip_file.read("content/content.json").decode("utf-8"))
    except json.JSONDecodeError:
        raise HTTPException(status_code=422, detail="JSON 解析失败")
    
    # 校验
    try:
        main_library = _validate_upload_h5p(h5p_json, content_json)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    
    # 提取标题
    title = h5p_json.get("title") or content_json.get("title") or Path(file.filename or "package").stem
    if len(title) > 200:
        title = title[:200]
    
    # 创建数据库记录
    pkg = H5PPackage(
        user_id=uid,
        material_id=chapter.material_id,
        chapter_id=chapter_id,
        title=title,
        main_library=main_library,
        h5p_json=h5p_json,
        content_json=content_json,
        source="upload",
    )
    db.add(pkg)
    await db.flush()
    pkg_id = pkg.id
    await db.commit()
    
    # 解压 content/ 目录到上传目录（防路径穿越）
    uploads_dir = get_uploads_dir() / "h5p" / str(pkg_id) / "content"
    temp_dir = get_uploads_dir() / "h5p" / f".tmp_{pkg_id}"
    
    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
        
        for name in zip_file.namelist():
            if not name.startswith("content/"):
                continue
            if name == "content/":
                continue
            
            # 防路径穿越
            rel = name[8:]  # 去掉 "content/"
            try:
                pure = PurePosixPath(rel)
                if pure.is_absolute() or ".." in pure.parts:
                    raise ValueError("路径穿越")
            except ValueError:
                raise HTTPException(status_code=422, detail=f"包含非法路径: {name}")
            
            target = temp_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with zip_file.open(name) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
        
        # 原子移动
        if uploads_dir.exists():
            shutil.rmtree(uploads_dir)
        uploads_dir.parent.mkdir(parents=True, exist_ok=True)
        temp_dir.rename(uploads_dir)
        
    except HTTPException:
        # 清理临时目录
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
        # 删除数据库记录
        await db.delete(pkg)
        await db.commit()
        raise
    except Exception as e:
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
        await db.delete(pkg)
        await db.commit()
        raise HTTPException(status_code=500, detail="解压失败")
    
    return {
        "id": pkg.id,
        "chapter_id": pkg.chapter_id,
        "title": pkg.title,
        "main_library": pkg.main_library,
        "source": pkg.source,
        "h5p": pkg.h5p_json,
        "content": pkg.content_json,
        "asset_base": f"/api/h5p/{pkg.id}/assets",
    }


@router.get("/{package_id}/assets/{path:path}")
async def get_asset(
    package_id: int,
    path: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取 H5P 资源文件"""
    uid = current_user.id
    
    pkg = await get_owned_row(db, H5PPackage, package_id, uid, not_found_detail="互动课件不存在")
    
    # 防路径穿越
    try:
        pure = PurePosixPath(path)
        if pure.is_absolute() or ".." in pure.parts:
            raise HTTPException(status_code=404, detail="文件不存在")
    except ValueError:
        raise HTTPException(status_code=404, detail="文件不存在")
    
    file_path = get_uploads_dir() / "h5p" / str(package_id) / "content" / path
    file_path = file_path.resolve()
    
    base = (get_uploads_dir() / "h5p" / str(package_id) / "content").resolve()
    try:
        file_path.relative_to(base)
    except ValueError:
        raise HTTPException(status_code=404, detail="文件不存在")
    
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    
    media_type, _ = mimetypes.guess_type(str(file_path))
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=86400",
    }
    return FileResponse(file_path, media_type=media_type, headers=headers)


@router.delete("/{package_id}")
async def delete_package(
    package_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除互动课件"""
    uid = current_user.id
    
    pkg = await get_owned_row(db, H5PPackage, package_id, uid, not_found_detail="互动课件不存在")
    
    # 删除文件
    pkg_dir = get_uploads_dir() / "h5p" / str(package_id)
    if pkg_dir.exists():
        shutil.rmtree(pkg_dir, ignore_errors=True)
    
    # 删除数据库记录
    await db.delete(pkg)
    await db.commit()
    
    return {"ok": True}
