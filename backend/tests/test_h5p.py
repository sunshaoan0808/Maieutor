"""H5P 互动课件测试"""
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.database import Base
from app.models.h5p import H5PPackage
from app.models.material import Chapter, Material
from app.models.user import User
from app.routers import h5p
from app.utils.paths import get_uploads_dir


@pytest_asyncio.fixture
async def isolated(tmp_path, monkeypatch):
    """创建隔离的测试环境"""
    monkeypatch.setenv("MNEMOX_DATA_DIR", str(tmp_path / "data"))
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    
    async with factory.begin() as db:
        # 创建两个用户
        db.add_all([
            User(id=1, username="owner1", username_key="owner1", email="owner1@example.com", hashed_password="hash"),
            User(id=2, username="owner2", username_key="owner2", email="owner2@example.com", hashed_password="hash"),
        ])
        await db.flush()
        
        # 创建材料和章节
        db.add_all([
            Material(id=10, user_id=1, title="Material 1", content="第1章 Test Chapter\n\n" + "Chapter content with real substance. This chapter explains important concepts that learners must understand. It contains definitions, mechanisms, and parameters that can be tested. " * 3),
            Material(id=20, user_id=2, title="Material 2", content="Other material"),
            Chapter(id=100, material_id=10, title="Test Chapter", content="", order_index=1),
            Chapter(id=200, material_id=20, title="Other Chapter", content="", order_index=1),
        ])
    
    yield factory, tmp_path / "data" / "uploads"
    await engine.dispose()


def _make_upload_file(content: bytes, filename: str = "test.h5p") -> UploadFile:
    """创建 UploadFile 模拟对象"""
    return UploadFile(io.BytesIO(content), filename=filename)


def _make_minimal_h5p(library: str = "H5P.TrueFalse") -> bytes:
    """创建最小有效的 .h5p 包"""
    h5p_json = {
        "title": "Test Package",
        "mainLibrary": library,
        "license": "U",
        "embedTypes": ["div"],
        "preloadedDependencies": [],
    }
    
    if library == "H5P.TrueFalse":
        content_json = {
            "statement": "Test statement",
            "correct": True,
            "behaviour": {"enableRetry": True, "enableSolutionsButton": True},
            "l10n": {"true": "正确", "false": "错误"},
        }
    elif library == "H5P.MultiChoice":
        content_json = {
            "question": "Test question?",
            "answers": [
                {"text": "A", "correct": True, "tipsAndFeedback": {"chosenFeedback": "", "notChosenFeedback": ""}},
                {"text": "B", "correct": False, "tipsAndFeedback": {"chosenFeedback": "", "notChosenFeedback": ""}},
            ],
            "UI": {"checkAnswerButton": "检查", "showSolutionButton": "查看答案", "tryAgainButton": "重试"},
            "l10n": {"correct": "正确", "incorrect": "错误"},
        }
    elif library == "H5P.Blanks":
        content_json = {
            "text": "Fill *blank* here",
            "questions": ["*blank*"],
            "behaviour": {"enableRetry": True, "enableSolutionsButton": True},
            "l10n": {"checkAnswer": "检查", "showSolution": "查看答案", "tryAgain": "重试"},
        }
    elif library == "H5P.QuestionSet":
        content_json = {
            "intro": "Test",
            "progressText": "第 @current 题 / 共 @total 题",
            "passPercent": 60,
            "overallFeedback": [{"from": 0, "to": 49, "feedback": "bad"}, {"from": 50, "to": 100, "feedback": "good"}],
            "questions": [
                {
                    "library": "H5P.TrueFalse 1.8",
                    "params": {
                        "statement": "Statement 1",
                        "correct": True,
                        "behaviour": {"enableRetry": True, "enableSolutionsButton": True},
                        "l10n": {"true": "正确", "false": "错误"},
                    }
                },
                {
                    "library": "H5P.TrueFalse 1.8",
                    "params": {
                        "statement": "Statement 2",
                        "correct": False,
                        "behaviour": {"enableRetry": True, "enableSolutionsButton": True},
                        "l10n": {"true": "正确", "false": "错误"},
                    }
                },
                {
                    "library": "H5P.MultiChoice 1.16",
                    "params": {
                        "question": "MCQ 1?",
                        "answers": [
                            {"text": "A", "correct": True, "tipsAndFeedback": {"chosenFeedback": "", "notChosenFeedback": ""}},
                            {"text": "B", "correct": False, "tipsAndFeedback": {"chosenFeedback": "", "notChosenFeedback": ""}},
                        ],
                        "UI": {"checkAnswerButton": "检查", "showSolutionButton": "查看答案", "tryAgainButton": "重试"},
                        "l10n": {"correct": "正确", "incorrect": "错误"},
                    }
                },
                {
                    "library": "H5P.MultiChoice 1.16",
                    "params": {
                        "question": "MCQ 2?",
                        "answers": [
                            {"text": "A", "correct": False, "tipsAndFeedback": {"chosenFeedback": "", "notChosenFeedback": ""}},
                            {"text": "B", "correct": True, "tipsAndFeedback": {"chosenFeedback": "", "notChosenFeedback": ""}},
                        ],
                        "UI": {"checkAnswerButton": "检查", "showSolutionButton": "查看答案", "tryAgainButton": "重试"},
                        "l10n": {"correct": "正确", "incorrect": "错误"},
                    }
                },
                {
                    "library": "H5P.Blanks 1.14",
                    "params": {
                        "text": "Fill *blank1* and *blank2*",
                        "questions": ["*blank1*", "*blank2*"],
                        "behaviour": {"enableRetry": True, "enableSolutionsButton": True},
                        "l10n": {"checkAnswer": "检查", "showSolution": "查看答案", "tryAgain": "重试"},
                    }
                },
            ],
        }
    else:
        content_json = {}
    
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("h5p.json", json.dumps(h5p_json))
        z.writestr("content/content.json", json.dumps(content_json))
    return buf.getvalue()


class MockProvider:
    """模拟 AI Provider"""
    def __init__(self, responses):
        self.responses = responses
        self.call_count = 0
        self.model = "mock-model"
    
    async def chat(self, messages, system_prompt=None):
        if self.call_count >= len(self.responses):
            return "{}"
        resp = self.responses[self.call_count]
        self.call_count += 1
        return resp
    
    async def close(self):
        pass


@pytest.mark.asyncio
async def test_generate_success(isolated, monkeypatch):
    """测试生成成功"""
    factory, uploads = isolated
    
    # Mock AI provider 返回合法的 QuestionSet
    valid_questionset = {
        "intro": "Test",
        "progressText": "第 @current 题 / 共 @total 题",
        "passPercent": 60,
        "overallFeedback": [{"from": 0, "to": 49, "feedback": "bad"}, {"from": 50, "to": 100, "feedback": "good"}],
        "questions": [
            {"library": "H5P.TrueFalse 1.8", "params": {"statement": "Stmt 1", "correct": True, "behaviour": {"enableRetry": True, "enableSolutionsButton": True}, "l10n": {"true": "正确", "false": "错误"}}},
            {"library": "H5P.TrueFalse 1.8", "params": {"statement": "Stmt 2", "correct": False, "behaviour": {"enableRetry": True, "enableSolutionsButton": True}, "l10n": {"true": "正确", "false": "错误"}}},
            {"library": "H5P.MultiChoice 1.16", "params": {"question": "Q1?", "answers": [{"text": "A", "correct": True, "tipsAndFeedback": {"chosenFeedback": "", "notChosenFeedback": ""}}, {"text": "B", "correct": False, "tipsAndFeedback": {"chosenFeedback": "", "notChosenFeedback": ""}}], "UI": {"checkAnswerButton": "检查", "showSolutionButton": "查看答案", "tryAgainButton": "重试"}, "l10n": {"correct": "正确", "incorrect": "错误"}}},
            {"library": "H5P.MultiChoice 1.16", "params": {"question": "Q2?", "answers": [{"text": "A", "correct": False, "tipsAndFeedback": {"chosenFeedback": "", "notChosenFeedback": ""}}, {"text": "B", "correct": True, "tipsAndFeedback": {"chosenFeedback": "", "notChosenFeedback": ""}}], "UI": {"checkAnswerButton": "检查", "showSolutionButton": "查看答案", "tryAgainButton": "重试"}, "l10n": {"correct": "正确", "incorrect": "错误"}}},
            {"library": "H5P.Blanks 1.14", "params": {"text": "Fill *blank*", "questions": ["*blank*"], "behaviour": {"enableRetry": True, "enableSolutionsButton": True}, "l10n": {"checkAnswer": "检查", "showSolution": "查看答案", "tryAgain": "重试"}}},
        ],
    }
    
    mock_provider = MockProvider([json.dumps(valid_questionset)])
    
    async def mock_create_provider(db, scenario, user_id):
        return mock_provider
    
    monkeypatch.setattr("app.routers.h5p.AIProviderFactory.create_provider", mock_create_provider)
    
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        
        # 调用生成端点
        result = await h5p.generate_package(100, db=db, current_user=current_user)
        
        assert result["id"] == 1
        assert result["chapter_id"] == 100
        assert result["title"] == "Test Chapter · 互动课件"
        assert result["main_library"] == "H5P.QuestionSet"
        assert result["source"] == "ai"
        assert "h5p" in result
        assert "content" in result
        assert len(result["content"]["questions"]) == 5
        
        # 验证数据库里有记录
        pkg = await db.get(H5PPackage, 1)
        assert pkg is not None
        assert pkg.user_id == 1
        assert pkg.chapter_id == 100
        assert pkg.source == "ai"
        
        # 测试列表端点
        list_result = await h5p.list_packages(100, db=db, current_user=current_user)
        assert len(list_result["items"]) == 1
        assert list_result["items"][0]["id"] == 1
        
        # 测试详情端点
        detail = await h5p.get_package(1, db=db, current_user=current_user)
        assert detail["id"] == 1
        assert len(detail["content"]["questions"]) == 5


@pytest.mark.asyncio
async def test_generate_failure_both_attempts(isolated, monkeypatch):
    """测试生成失败：两次都返回非 JSON"""
    factory, uploads = isolated
    
    mock_provider = MockProvider(["not json", "still not json"])
    
    async def mock_create_provider(db, scenario, user_id):
        return mock_provider
    
    monkeypatch.setattr("app.routers.h5p.AIProviderFactory.create_provider", mock_create_provider)
    
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        
        with pytest.raises(HTTPException) as exc:
            await h5p.generate_package(100, db=db, current_user=current_user)
        
        assert exc.value.status_code == 503
        assert "生成失败" in exc.value.detail
        
        # 数据库里不应有记录
        count = await db.scalar(select(func.count()).select_from(H5PPackage))
        assert count == 0


@pytest.mark.asyncio
async def test_ownership_denied(isolated, monkeypatch):
    """测试归属校验：另一用户的 chapter 调用 list/generate -> 404"""
    factory, uploads = isolated
    
    async with factory() as db:
        current_user = SimpleNamespace(id=2)  # 用户 2
        
        # 尝试访问用户 1 的章节
        with pytest.raises(HTTPException) as exc:
            await h5p.list_packages(100, db=db, current_user=current_user)
        assert exc.value.status_code == 404
        
        with pytest.raises(HTTPException) as exc:
            await h5p.generate_package(100, db=db, current_user=current_user)
        assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_upload_valid(isolated, monkeypatch):
    """测试上传合法 .h5p 包"""
    factory, uploads = isolated
    
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        
        file = _make_upload_file(_make_minimal_h5p("H5P.TrueFalse"))
        result = await h5p.upload_package(100, file=file, db=db, current_user=current_user)
        
        assert result["id"] == 1
        assert result["source"] == "upload"
        assert result["main_library"] == "H5P.TrueFalse"
        assert "content" in result
        
        # 验证文件已解压
        pkg_dir = get_uploads_dir() / "h5p" / "1" / "content"
        assert pkg_dir.exists()
        assert (pkg_dir / "content.json").exists()


@pytest.mark.asyncio
async def test_upload_missing_content_json(isolated):
    """测试上传缺少 content/content.json"""
    factory, uploads = isolated
    
    # 创建缺少 content.json 的 zip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("h5p.json", json.dumps({"title": "Test", "mainLibrary": "H5P.TrueFalse"}))
    content = buf.getvalue()
    
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        file = _make_upload_file(content)
        
        with pytest.raises(HTTPException) as exc:
            await h5p.upload_package(100, file=file, db=db, current_user=current_user)
        assert exc.value.status_code == 422
        assert "缺少 content/content.json" in exc.value.detail


@pytest.mark.asyncio
async def test_upload_unsupported_library(isolated):
    """测试上传不支持的 mainLibrary"""
    factory, uploads = isolated
    
    content = _make_minimal_h5p("H5P.UnsupportedLib")
    
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        file = _make_upload_file(content)
        
        with pytest.raises(HTTPException) as exc:
            await h5p.upload_package(100, file=file, db=db, current_user=current_user)
        assert exc.value.status_code == 422
        assert "暂不支持" in exc.value.detail


@pytest.mark.asyncio
async def test_upload_path_traversal(isolated):
    """测试上传包含路径穿越的 zip"""
    factory, uploads = isolated
    
    # 创建包含 ../evil.txt 的 zip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("h5p.json", json.dumps({"title": "Test", "mainLibrary": "H5P.TrueFalse"}))
        z.writestr("content/content.json", json.dumps({"statement": "test", "correct": True}))
        z.writestr("content/../evil.txt", "evil")
    content = buf.getvalue()
    
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        file = _make_upload_file(content)
        
        with pytest.raises(HTTPException) as exc:
            await h5p.upload_package(100, file=file, db=db, current_user=current_user)
        assert exc.value.status_code == 422
        assert "非法路径" in exc.value.detail
        
        # 验证没有越界文件
        pkg_dir = get_uploads_dir() / "h5p" / "1"
        assert not pkg_dir.exists()


@pytest.mark.asyncio
async def test_asset_access(isolated):
    """测试资源文件访问"""
    factory, uploads = isolated
    
    # 先上传一个包含图片的包
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        
        # 创建带图片的 h5p
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("h5p.json", json.dumps({"title": "Test", "mainLibrary": "H5P.TrueFalse"}))
            z.writestr("content/content.json", json.dumps({"statement": "test", "correct": True}))
            z.writestr("content/images/test.png", b"PNGDATA")
        content = buf.getvalue()
        
        file = _make_upload_file(content)
        result = await h5p.upload_package(100, file=file, db=db, current_user=current_user)
        pkg_id = result["id"]
    
    # 访问资源
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        response = await h5p.get_asset(pkg_id, "images/test.png", db=db, current_user=current_user)
        assert response.status_code == 200
        assert response.media_type == "image/png"
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "max-age=86400" in response.headers["Cache-Control"]
    
    # 路径穿越尝试
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        with pytest.raises(HTTPException) as exc:
            await h5p.get_asset(pkg_id, "../etc/passwd", db=db, current_user=current_user)
        assert exc.value.status_code == 404
    
    # 另一用户访问
    async with factory() as db:
        current_user = SimpleNamespace(id=2)
        with pytest.raises(HTTPException) as exc:
            await h5p.get_asset(pkg_id, "images/test.png", db=db, current_user=current_user)
        assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_delete_package(isolated):
    """测试删除包"""
    factory, uploads = isolated
    
    # 先上传
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        file = _make_upload_file(_make_minimal_h5p("H5P.TrueFalse"))
        result = await h5p.upload_package(100, file=file, db=db, current_user=current_user)
        pkg_id = result["id"]
        
        # 验证文件存在
        pkg_dir = get_uploads_dir() / "h5p" / str(pkg_id)
        assert pkg_dir.exists()
    
    # 删除
    async with factory() as db:
        current_user = SimpleNamespace(id=1)
        result = await h5p.delete_package(pkg_id, db=db, current_user=current_user)
        assert result == {"ok": True}
    
    # 验证文件和数据库记录都删除了
    async with factory() as db:
        pkg = await db.get(H5PPackage, pkg_id)
        assert pkg is None
    
    pkg_dir = get_uploads_dir() / "h5p" / str(pkg_id)
    assert not pkg_dir.exists()
