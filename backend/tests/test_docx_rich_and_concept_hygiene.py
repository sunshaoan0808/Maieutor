"""Tests for rich Word (.docx) OMML/MathType LaTeX extraction, embedded images, and concept hygiene + batch review."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.concept import Concept
from app.models.user import User
from app.services.concept_graph_service import (
    _extract_candidates,
    batch_review_concepts,
    is_valid_concept_candidate,
)
from app.utils.docx_rich_extract import extract_docx_rich


def _build_sample_docx_with_omml_and_image(path: Path) -> None:
    """Create a valid minimal .docx containing OMML math (a^2 + b^2 >= 2ab, frac, sqrt) and a PNG drawing."""
    img_buf = io.BytesIO()
    Image.new("RGB", (120, 80), color=(40, 120, 200)).save(img_buf, format="PNG")
    png_bytes = img_buf.getvalue()

    doc_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"
            xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
            xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
  <w:body>
    <w:p>
      <w:pPr><w:pStyle w:val="Heading1"/></w:pPr>
      <w:r><w:t>不等式的性质</w:t></w:r>
    </w:p>
    <w:p>
      <w:r><w:t>基本不等式：</w:t></w:r>
      <m:oMath>
        <m:sSup><m:e><m:r><m:t>a</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup>
        <m:r><m:t>+</m:t></m:r>
        <m:sSup><m:e><m:r><m:t>b</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup>
        <m:r><m:t>\u22652ab</m:t></m:r>
      </m:oMath>
    </w:p>
    <w:p>
      <w:r>
        <w:drawing>
          <a:blip r:embed="rId1"/>
        </w:drawing>
      </w:r>
    </w:p>
    <w:tbl>
      <w:tr>
        <w:tc><w:p><w:r><w:t>性质</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>公式</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:r><w:t>分式与开方</w:t></w:r></w:p></w:tc>
        <w:tc><w:p>
          <m:oMath>
            <m:f><m:num><m:r><m:t>a+b</m:t></m:r></m:num><m:den><m:r><m:t>2</m:t></m:r></m:den></m:f>
            <m:r><m:t>\u2265</m:t></m:r>
            <m:rad><m:e><m:r><m:t>ab</m:t></m:r></m:e></m:rad>
          </m:oMath>
        </w:p></w:tc>
      </w:tr>
    </w:tbl>
  </w:body>
</w:document>
"""
    rels_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image1.png"/>
</Relationships>
"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
        zf.writestr("word/_rels/document.xml.rels", rels_xml)
        zf.writestr("word/media/image1.png", png_bytes)


def test_docx_rich_extract_recovers_omml_formulas_tables_and_images(tmp_path: Path):
    docx_path = tmp_path / "inequality.docx"
    assets_dir = tmp_path / "assets"
    _build_sample_docx_with_omml_and_image(docx_path)

    text, images = extract_docx_rich(docx_path, assets_dir=assets_dir, material_id=42)
    assert text is not None
    assert "# 不等式的性质" in text
    assert r"$a^{2}+b^{2}\ge 2ab$" in text
    assert r"$\frac{a+b}{2}\ge \sqrt{ab}$" in text
    assert len(images) == 1
    assert images[0]["rel_path"] == "docx_images/img_001.png"
    assert (assets_dir / "docx_images" / "img_001.png").is_file()
    assert "![文档配图](/api/materials/42/assets/docx_images/img_001.png)" in text


def test_concept_hygiene_filters_worksheet_junk_and_keeps_real_concepts():
    junk_samples = [
        "单选题", "多选题", "填空题", "解答题", "故选", "故答案为",
        "一定成立的是", "下列不等式正确的是", "那么下列选项中错误的是",
        "对于C", "对于A", "则的最大值是______", "则的最小值为", "的最小值为",
        "高二对外经济贸易大学附属中学", "知识点二", "知识点四", "性质2",
        "B能力提升", "C综合素养", "甲有一半的时间以速度", "使用管理费",
        "cdot", "b-a", "a+", "le 3", "不等式两边加", "同一个数", "刘老师沿着某公园的环形道",
    ]
    for item in junk_samples:
        assert not is_valid_concept_candidate(item), f"Should reject junk concept: {item!r}"

    good_samples = [
        "不等式的性质", "基本不等式", "作差法", "反向传播", "上下文工程", "滑动窗口", "C++",
    ]
    for item in good_samples:
        assert is_valid_concept_candidate(item), f"Should keep valid concept: {item!r}"

    worksheet_md = """
# 基本不等式
知识点一：不等式的概念
知识点四：不等式的性质
单选题（共8小题）
1. 下列不等式正确的是（  ）
【典例1】（2023春·北京·高二对外经济贸易大学附属中学（北京市第九十四中学）校考期中）
性质1：不等式两边加（或减）同一个数（或式子），不等号的方向不变
若 $ac(a-c)>0$ 且 $c\\cdot(b-a)<0$ 且 $a+(b-1)\\le 3(x+1)$
**作差法**：比较两个实数大小的基本方法
对于C：不成立，故选（A）
对称性（等价于）：$a>b \\Leftrightarrow b<a$
"""
    candidates, aliases, _ = _extract_candidates(worksheet_md)
    names = {c[0] for c in candidates}
    assert "基本不等式" in names
    assert "不等式的概念" in names
    assert "不等式的性质" in names
    assert "作差法" in names
    for banned in (
        "单选题", "下列不等式正确的是", "对于C", "故选", "高二对外经济贸易大学附属中学",
        "ac", "cdot", "b-a", "a+", "le 3", "不等式两边加", "同一个数",
    ):
        assert banned not in names, f"Junk leaked into candidates: {banned}"


@pytest_asyncio.fixture
async def concept_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(User(id=1, username="u1", email="u1@example.com", hashed_password="x"))
        db.add(User(id=2, username="u2", email="u2@example.com", hashed_password="x"))
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_batch_review_concepts_selected_and_all_pending_owner_scoped(concept_db):
    async with concept_db() as db:
        c1 = Concept(user_id=1, name="单选题", name_normalized="单选题", review_status="pending")
        c2 = Concept(user_id=1, name="故选", name_normalized="故选", review_status="pending")
        c3 = Concept(user_id=1, name="基本不等式", name_normalized="基本不等式", review_status="confirmed")
        c_other = Concept(user_id=2, name="其他用户待审", name_normalized="其他用户待审", review_status="pending")
        db.add_all([c1, c2, c3, c_other])
        await db.commit()
        ids = (c1.id, c2.id, c3.id, c_other.id)

    async with concept_db() as db:
        res = await batch_review_concepts(db, 1, action="reject", scope="all_pending")
        assert res["affected_count"] == 2
        assert set(res["concept_ids"]) == {ids[0], ids[1]}

        r1 = await db.get(Concept, ids[0])
        r2 = await db.get(Concept, ids[1])
        r3 = await db.get(Concept, ids[2])
        r_other = await db.get(Concept, ids[3])
        assert r1.review_status == "rejected"
        assert r2.review_status == "rejected"
        assert r3.review_status == "confirmed"  # confirmed concepts untouched!
        assert r_other.review_status == "pending"  # other user's concepts untouched!
