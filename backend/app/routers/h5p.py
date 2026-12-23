"""H5P 互动课件路由"""
import io
import json
import mimetypes
import os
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
题目必须来自本章正文，中文反馈。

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
      "params": {{
        "statement": "根据本章内容，...",
        "correct": true,
        "behaviour": {{"enableRetry": true, "enableSolutionsButton": true, "feedbackOnCorrect": "...", "feedbackOnWrong": "..."}},
        "l10n": {{"true": "正确", "false": "错误"}}
      }}
    }},
    {{
      "library": "H5P.TrueFalse 1.8",
      "params": {{
        "statement": "根据本章内容，...",
        "correct": false,
        "behaviour": {{"enableRetry": true, "enableSolutionsButton": true, "feedbackOnCorrect": "...", "feedbackOnWrong": "..."}},
        "l10n": {{"true": "正确", "false": "错误"}}
      }}
    }},
    {{
      "library": "H5P.MultiChoice 1.16",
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
    
    # 构建 prompt 并调用 AI
    prompt = _build_generation_prompt(chapter.title, body)
    provider, language = await _get_provider(db, uid)
    
    try:
        content_json = None
        last_error = None
        for attempt in range(2):
            try:
                text = await provider.chat([{"role": "user", "content": prompt}], system_prompt=language)
                content_json = parse_json(text)
                _validate_question_set(content_json)
                break
            except Exception as e:
                last_error = e
                content_json = None
                if attempt == 0:
                    prompt = f"{prompt}\n\n上一次输出不合规：{e}\n请严格按照格式输出有效 JSON。"
        if content_json is None:
            raise HTTPException(status_code=503, detail=f"互动课件生成失败，请重试：{last_error}")
        
        # 保存到数据库
        title = f"{chapter.title} · 互动课件"
        if len(title) > 200:
            title = title[:200]
        
        pkg = H5PPackage(
            user_id=uid,
            material_id=chapter.material_id,
            chapter_id=chapter_id,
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
