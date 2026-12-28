"""Focused unit tests for MathType PUA / formula corruption detection and PDF visual OCR fallback."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import pytest_asyncio
from PIL import Image, ImageDraw
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.material import Chapter, Material
from app.models.user import User
from app.services.material_service import MaterialService
from app.services.pdf_ocr_service import (
    _detect_pua_or_formula_corruption,
    classify_pdf_page_extraction,
    detect_pua_or_formula_corruption,
    extract_pdf_pages_with_ocr_fallback,
    get_ocr_status,
    probe_pdf_text_quality,
    start_material_ocr,
)
from app.utils.paths import get_uploads_dir, to_repo_relative


def _make_sample_pua_math_text(count: int = 118) -> str:
    """Simulate real MathType/Symbol PUA corruption (e.g. 张宇1000题 \\uf000-\\uf8ff)."""
    glyphs = "\uf0f2\uf030\uf078\uf03d\uf061\uf028\uf029\uf02b\uf02d\uf0e5\uf0a3\uf0b3"
    repeated = (glyphs * ((count // len(glyphs)) + 1))[:count]
    return f"第 1 题 设函数 f(x) 满足积分方程 {repeated}，求极限值。"


def _create_image_pdf(target_path: Path, num_pages: int = 3) -> Path:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    pages: list[Image.Image] = []
    for i in range(num_pages):
        img = Image.new("RGB", (400, 600), color=(252, 252, 252))
        draw = ImageDraw.Draw(img)
        draw.rectangle([20, 20, 380, 580], outline=(30, 30, 30), width=2)
        draw.rectangle([50, 80 + i * 20, 340, 140 + i * 20], fill=(40, 80, 160))
        pages.append(img)
    pages[0].save(
        target_path,
        format="PDF",
        resolution=100.0,
        save_all=True,
        append_images=pages[1:],
    )
    return target_path


class _FakeVisionProvider:
    def __init__(self, responses: dict[int, str] | None = None, *, supports_images: bool = True) -> None:
        self.model = "fake-vision-ocr"
        self.supports_images = supports_images
        self.responses = responses or {}
        self.calls: list[int] = []

    async def chat(self, messages, system_prompt=None, temperature=0.1, reasoning_effort=None) -> str:
        text_prompt = messages[0]["content"][0]["text"]
        page_num = 1
        for token in text_prompt.split():
            if token.isdigit():
                page_num = int(token)
                break
        self.calls.append(page_num)
        return self.responses.get(page_num, f"## 第 {page_num} 页\n\n$$\\int_0^x f(t)\\,dt = \\alpha x^2$$")


@pytest_asyncio.fixture
async def pdf_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MNEMOX_DATA_DIR", str(tmp_path))
    uploads_dir = get_uploads_dir()
    uploads_dir.mkdir(parents=True, exist_ok=True)

    db_path = tmp_path / "pdf_pua.sqlite"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with session_factory() as db:
        user = User(username="math_learner", email="math@example.test", hashed_password="x")
        db.add(user)
        await db.commit()
        await db.refresh(user)
        yield {
            "db": db,
            "user": user,
            "uploads_dir": uploads_dir,
            "session_factory": session_factory,
        }

    await engine.dispose()


def test_detect_pua_or_formula_corruption_matrix():
    assert _detect_pua_or_formula_corruption is detect_pua_or_formula_corruption

    # Clean Chinese/English/LaTeX/Unicode math must NEVER false-positive
    clean = (
        "第一章 极限与连续。设函数 $f(x)=x^2-1$，对任意 x∈(0,1) 均有 f′(x)=2x≠0，"
        "当 0<x≤1 时极限存在且等于 0。"
    )
    res_clean = detect_pua_or_formula_corruption(clean)
    assert res_clean["corrupted"] is False
    assert res_clean["reason"] is None
    assert res_clean["pua_char_count"] == 0

    # Benign Word/Symbol bullet list glyphs must NOT false-positive
    bullets = "\n".join(f"\uf0b7 要点 {i}：函数连续性与可导性关系" for i in range(1, 21))
    res_bullets = detect_pua_or_formula_corruption(bullets)
    assert res_bullets["corrupted"] is False
    assert res_bullets["bullet_pua_count"] == 20
    assert res_bullets["pua_char_count"] == 0

    # Single stray PUA icon in long normal text must NOT false-positive
    stray = "这是一段正常的考研数学教材正文内容，包含清晰的中文叙述和基本符号。\ue001" + "正文内容" * 40
    assert detect_pua_or_formula_corruption(stray)["corrupted"] is False

    # Real 张宇1000题 scenario: 118 MathType PUA chars (\uf000-\uf8ff)
    pua_118 = _make_sample_pua_math_text(118)
    res_pua = detect_pua_or_formula_corruption(pua_118)
    assert res_pua["corrupted"] is True
    assert res_pua["reason"] == "pua_formula_corruption"
    assert res_pua["pua_char_count"] == 118
    assert res_pua["corrupted_char_count"] == 118
    assert any(cp.startswith("U+F0") for cp in res_pua["sample_codepoints"])

    # Founder/custom BMP PUA (\ue000-\uefff)
    founder_pua = "设矩阵 A 满足 \ue011\ue012\ue013\ue014 = 0，求特征值。"
    res_founder = detect_pua_or_formula_corruption(founder_pua)
    assert res_founder["corrupted"] is True
    assert res_founder["reason"] == "pua_formula_corruption"

    # Replacement char (\ufffd) corruption
    res_repl = detect_pua_or_formula_corruption("证明题：设函数 f(x) = \ufffd\ufffd\ufffd\ufffd\ufffd\ufffd 连续")
    assert res_repl["corrupted"] is True
    assert res_repl["reason"] == "replacement_char_corruption"

    # Missing ToUnicode (cid:N) corruption
    res_cid = detect_pua_or_formula_corruption("计算积分 (cid:12)(cid:45)(cid:88)(cid:91) dx")
    assert res_cid["corrupted"] is True
    assert res_cid["reason"] == "cid_font_corruption"

    # Empty scanned page is classified as scanned (not PUA corruption)
    cls_empty = classify_pdf_page_extraction("")
    assert cls_empty["status"] == "scanned"
    assert cls_empty["needs_visual_ocr"] is True
    assert cls_empty["reason"] == "scanned"

    cls_pua = classify_pdf_page_extraction(pua_118)
    assert cls_pua["status"] == "corrupted"
    assert cls_pua["needs_visual_ocr"] is True
    assert cls_pua["reason"] == "pua_formula_corruption"


def test_probe_pdf_text_quality_catches_body_scans_and_body_pua(tmp_path: Path):
    dummy_pdf = _create_image_pdf(tmp_path / "dummy.pdf", num_pages=1)

    class _FakePage:
        def __init__(self, text: str) -> None:
            self._text = text

        def extract_text(self) -> str:
            return self._text

    # 1. 12-page scanned book whose cover has a 40-char watermark, body pages are 0-char scans
    cover_only_pages = [_FakePage("考研数学三十讲 内部学习资料 严禁盗版翻印 版权所有 2026")] + [
        _FakePage("") for _ in range(11)
    ]
    with patch("app.services.pdf_ocr_service.PdfReader", return_value=SimpleNamespace(pages=cover_only_pages)):
        probe_scan = probe_pdf_text_quality(dummy_pdf)
    assert probe_scan["is_scanned"] is True
    assert probe_scan["needs_visual_ocr"] is True
    assert probe_scan["ocr_reason"] == "scanned"

    # 2. 20-page math workbook whose cover/TOC pages 1-4 are clean Chinese, body pages have MathType PUA
    body_pua_pages = [
        _FakePage("目录 第一章 函数极限与连续 第二章 一元函数微分学 第三章 一元函数积分学") for _ in range(4)
    ] + [_FakePage(_make_sample_pua_math_text(40)) for _ in range(16)]
    with patch("app.services.pdf_ocr_service.PdfReader", return_value=SimpleNamespace(pages=body_pua_pages)):
        probe_pua = probe_pdf_text_quality(dummy_pdf)
    assert probe_pua["has_formula_corruption"] is True
    assert probe_pua["needs_visual_ocr"] is True
    assert probe_pua["ocr_reason"] == "pua_formula_corruption"
    assert probe_pua["pua_char_count"] >= 40


@pytest.mark.asyncio
async def test_extract_pdf_pages_with_ocr_fallback_vision_and_non_vision(pdf_env):
    db: AsyncSession = pdf_env["db"]
    user: User = pdf_env["user"]
    pdf_path = _create_image_pdf(pdf_env["uploads_dir"] / "mixed_math.pdf", num_pages=3)

    mat = Material(
        user_id=user.id,
        title="张宇1000题节选.pdf",
        file_path=to_repo_relative(pdf_path),
        file_type="pdf",
        content="",
        content_status="pending",
        outline_status="scanned",
        page_count=3,
    )
    db.add(mat)
    await db.commit()
    await db.refresh(mat)

    class _FakePage:
        def __init__(self, text: str) -> None:
            self._text = text

        def extract_text(self) -> str:
            return self._text

    # Page 1: clean native text; Page 2: MathType PUA corrupted; Page 3: 0-char scanned page
    mixed_pages = [
        _FakePage("第一章 序言：本书适合考研数学强化阶段系统刷题与复盘总结，共包含基础与提高两部分。"),
        _FakePage(_make_sample_pua_math_text(118)),
        _FakePage(""),
    ]

    # Case A: Non-vision environment (no provider configured) -> graceful degradation + explicit warning
    with patch("app.services.pdf_ocr_service.PdfReader", return_value=SimpleNamespace(pages=mixed_pages)):
        degraded = await extract_pdf_pages_with_ocr_fallback(
            pdf_path,
            provider=None,
            db=db,
            user_id=user.id,
            material_id=mat.id,
        )
    assert degraded["used_visual_ocr"] is False
    assert degraded["needs_visual_ocr"] is True
    assert degraded["vision_provider_available"] is False
    assert degraded["ocr_reason"] == "mixed_scanned_and_pua_corruption"
    assert degraded["corrupted_pages"] == [2]
    assert degraded["scanned_pages"] == [3]
    assert degraded["pending_ocr_pages"] == [2, 3]
    assert degraded["corrupted_char_count"] == 118
    assert degraded["warning"] and "设置 → AI 模型" in degraded["warning"]
    # Clean page 1 is preserved; garbled page 2 is NOT saved as clean text
    assert "第一章 序言" in degraded["text"]
    assert "\uf0f2" not in degraded["text"]

    # Case B: Explicitly text-only provider -> also degrades gracefully without calling chat
    text_only_provider = _FakeVisionProvider(supports_images=False)
    with patch("app.services.pdf_ocr_service.PdfReader", return_value=SimpleNamespace(pages=mixed_pages)):
        degraded_text_only = await extract_pdf_pages_with_ocr_fallback(
            pdf_path,
            provider=text_only_provider,
            db=db,
            user_id=user.id,
            material_id=mat.id,
        )
    assert degraded_text_only["vision_provider_available"] is False
    assert degraded_text_only["pending_ocr_pages"] == [2, 3]
    assert text_only_provider.calls == []

    # Case C: Vision-capable provider -> OCRs ONLY affected pages [2, 3], keeps page 1 native
    vlm = _FakeVisionProvider({
        2: "1. 设函数 $f(x)$ 满足 $\\int_0^x f(t)\\,dt = \\alpha x^2$。",
        3: "2. 扫描页例题：证明 $\\lim_{x\\to 0} \\frac{\\sin x}{x} = 1$。",
    })
    with patch("app.services.pdf_ocr_service.PdfReader", return_value=SimpleNamespace(pages=mixed_pages)):
        recovered = await extract_pdf_pages_with_ocr_fallback(
            pdf_path,
            provider=vlm,
            db=db,
            user_id=user.id,
            material_id=mat.id,
        )
    assert recovered["used_visual_ocr"] is True
    assert recovered["needs_visual_ocr"] is False
    assert recovered["vision_provider_available"] is True
    assert recovered["ocr_pages"] == [2, 3]
    assert recovered["failed_ocr_pages"] == []
    assert recovered["warning"] is None
    assert sorted(vlm.calls) == [2, 3]  # Page 1 was NOT sent to VLM
    assert "第一章 序言" in recovered["text"]
    assert "\\int_0^x f(t)\\,dt = \\alpha x^2" in recovered["text"]
    assert "\\lim_{x\\to 0}" in recovered["text"]
    assert "\uf0f2" not in recovered["text"]

    # Case D: Second call hits permanent MaterialOcrPage cache with 0 VLM calls
    vlm_second = _FakeVisionProvider()
    with patch("app.services.pdf_ocr_service.PdfReader", return_value=SimpleNamespace(pages=mixed_pages)):
        cached = await extract_pdf_pages_with_ocr_fallback(
            pdf_path,
            provider=vlm_second,
            db=db,
            user_id=user.id,
            material_id=mat.id,
        )
    assert cached["cached_ocr_pages"] == [2, 3]
    assert cached["ocr_pages"] == []
    assert vlm_second.calls == []


@pytest.mark.asyncio
async def test_material_service_upload_chapter_and_ocr_heal_pua_corruption(pdf_env):
    db: AsyncSession = pdf_env["db"]
    user: User = pdf_env["user"]
    uid = int(user.id)
    pdf_path = _create_image_pdf(pdf_env["uploads_dir"] / "zhangyu_1000.pdf", num_pages=2)
    rel_path = to_repo_relative(pdf_path)
    pua_text = f"[第 1 页]\n{_make_sample_pua_math_text(118)}"

    # 1. Uploading a small PUA-corrupted PDF must NOT save garbled text as extracted
    svc = MaterialService(db)
    with (
        patch(
            "app.services.material_service.extract_pdf_toc_fast_isolated",
            return_value={
                "page_count": 2,
                "entries": [{"title": "第一章 极限", "level": 1, "page_start": 1, "page_end": 2}],
                "is_scanned": False,
                "sample_text": "## 目录骨架\n- 第一章 极限 (P.1-2)",
            },
        ),
        patch("app.services.material_service.extract_text_isolated", return_value=pua_text),
    ):
        created = await svc.create_material(
            title="张宇1000题.pdf",
            file_path=rel_path,
            file_type="pdf",
            sync_to_rag=False,
            user_id=uid,
        )
    assert created.pdf_text_layer is False
    assert created.outline_status == "scanned"
    assert created.content_status == "pending"
    assert "\uf0f2" not in (created.content or "")

    # 2. Lazy chapter extraction on a PUA-corrupted chapter routes to scanned/visual OCR
    chapter = Chapter(
        material_id=created.id,
        title="第二章 微分中值定理",
        content=None,
        page_start=1,
        page_end=2,
        content_status="pending",
        order_index=1,
    )
    db.add(chapter)
    await db.commit()
    await db.refresh(chapter)

    with patch("app.services.material_service.extract_pdf_page_range_isolated", return_value=pua_text):
        ensured = await svc.ensure_chapter_content(created.id, chapter.id, user_id=uid)
    assert ensured["is_scanned"] is True
    assert ensured["content_status"] == "scanned"
    assert ensured["content"] == ""
    assert ensured["needs_visual_ocr"] is True
    assert ensured["ocr_reason"] == "pua_formula_corruption"
    assert ensured["ocr_warning"] and "MathType" in ensured["ocr_warning"]

    # 3. Legacy material already stored with garbled PUA text is detected by get_ocr_status
    #    and cleanly replaced when start_material_ocr runs with a vision provider
    legacy = Material(
        user_id=uid,
        title="旧版导入的张宇1000题.pdf",
        file_path=rel_path,
        file_type="pdf",
        content=pua_text,
        content_status="extracted",
        outline_status="ready",
        pdf_text_layer=True,
        page_count=2,
    )
    db.add(legacy)
    await db.commit()
    await db.refresh(legacy)

    status_before = await get_ocr_status(db, uid, legacy.id)
    assert status_before["is_scanned"] is True
    assert status_before["needs_visual_ocr"] is True
    assert status_before["formula_corruption_detected"] is True
    assert status_before["ocr_reason"] == "pua_formula_corruption"
    assert status_before["corrupted_char_count"] == 118
    assert status_before["ocr_warning"] is not None

    vlm = _FakeVisionProvider({
        1: "1. 设函数 $f(x)$ 在 $[0,1]$ 连续，求 $\\int_0^1 f(x)\\,dx$。",
        2: "2. 证明罗尔定理的边界条件。",
    })
    job = await start_material_ocr(
        db,
        uid,
        legacy.id,
        scope="full",
        provider=vlm,
        run_inline=True,
        session_factory=pdf_env["session_factory"],
    )
    assert job["status"] == "completed"
    await db.refresh(legacy)
    assert "\\int_0^1 f(x)\\,dx" in (legacy.content or "")
    assert "\uf0f2" not in (legacy.content or "")
