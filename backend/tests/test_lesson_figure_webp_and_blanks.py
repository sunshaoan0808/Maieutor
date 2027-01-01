"""Lesson figures: WebP negotiation + blank-crop hiding regressions."""
import io
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from PIL import Image
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.material import Material
from app.models.user import User
from app.routers import materials
from app.routers import materials_assets
from app.services import pdf_figures


@pytest_asyncio.fixture
async def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMOX_DATA_DIR", str(tmp_path / "data"))
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    uploads = tmp_path / "data" / "uploads"
    pdf_dir = uploads / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf = pdf_dir / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    async with factory.begin() as db:
        db.add(User(id=1, username="owner1", username_key="owner1",
                    email="owner1@example.com", hashed_password="old-hash"))
        await db.flush()
        db.add(Material(id=10, user_id=1, title="m1", content="text", file_path=str(pdf)))
    yield factory, uploads, pdf
    await engine.dispose()


def patterned_jpeg(path, size=(320, 240)):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", size, "white")
    pixels = image.load()
    for x in range(size[0]):
        for y in range(size[1]):
            if (x // 8 + y // 8) % 2 == 0:
                pixels[x, y] = ((x * 7) % 256, (y * 11) % 256, (x + y) % 256)
    image.save(path, format="JPEG", quality=90)
    return path


def blank_jpeg(path, size=(320, 240)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, "white").save(path, format="JPEG", quality=90)
    return path


@pytest.mark.asyncio
async def test_lesson_figure_negotiates_webp(isolated, monkeypatch):
    factory, uploads, pdf = isolated
    folder = materials._material_assets_dir(10, create=True) / "lesson_figures"
    folder.mkdir(parents=True, exist_ok=True)
    rendered = patterned_jpeg(folder / "fig1_1_test.jpg")
    monkeypatch.setattr(materials_assets, "_WEBP_MIN_BYTES", 0)
    monkeypatch.setattr(pdf_figures, "ensure_figure_file", lambda *a, **k: rendered)

    async with factory() as db:
        plain_req = SimpleNamespace(headers={"accept": "image/jpeg"})
        plain = await materials.get_lesson_figure(10, "1-1", db, SimpleNamespace(id=1), plain_req)
        assert plain.media_type == "image/jpeg"
        assert "Vary" not in plain.headers

        req = SimpleNamespace(headers={"accept": "image/avif,image/webp,*/*"})
        negotiated = await materials.get_lesson_figure(10, "1-1", db, SimpleNamespace(id=1), req)
        assert negotiated.media_type == "image/webp"
        assert str(negotiated.path).endswith(".webp")
        assert negotiated.headers["Vary"] == "Accept"
        assert negotiated.headers["Cache-Control"] == "private, max-age=86400"
        assert negotiated.headers["X-Content-Type-Options"] == "nosniff"

        cached = await materials.get_lesson_figure(10, "1-1", db, SimpleNamespace(id=1), req)
        assert cached.path == negotiated.path


@pytest.mark.asyncio
async def test_lesson_figure_missing_still_404(isolated, monkeypatch):
    factory, uploads, pdf = isolated
    monkeypatch.setattr(pdf_figures, "ensure_figure_file", lambda *a, **k: None)
    async with factory() as db:
        with pytest.raises(HTTPException) as exc:
            await materials.get_lesson_figure(10, "9-9", db, SimpleNamespace(id=1), None)
        assert exc.value.status_code == 404


def test_blank_figure_hidden_and_recorded(isolated, monkeypatch):
    factory, uploads, pdf = isolated
    assets_dir = uploads / "material_assets" / "10"
    figures = {"1-1": {"label": "1-1", "page": 1, "caption": "图 1-1 白页", "box": [0, 0, 10, 10]}}
    monkeypatch.setattr(pdf_figures, "figure_index", lambda *a, **k: figures)
    monkeypatch.setattr(
        pdf_figures, "render_figure_png",
        lambda pdf_path, figure, out_path, scale=3.0: blank_jpeg(out_path),
    )
    content = "前言\n图 1-1 白页\n正文"

    listed = pdf_figures.chapter_figures(10, pdf, content, assets_dir)
    assert [f["label"] for f in listed] == ["1-1"]

    assert pdf_figures.ensure_figure_file(10, pdf, "1-1", assets_dir) is None
    out_path = assets_dir / "lesson_figures" / pdf_figures.figure_cache_name("1-1")
    assert not out_path.exists()
    assert "1-1" in pdf_figures.blank_labels(assets_dir, pdf)

    assert pdf_figures.chapter_figures(10, pdf, content, assets_dir) == []


def test_non_blank_figure_kept(isolated, monkeypatch):
    factory, uploads, pdf = isolated
    assets_dir = uploads / "material_assets" / "10"
    figures = {"2-3": {"label": "2-3", "page": 4, "caption": "图 2-3 有内容", "box": [0, 0, 10, 10]}}
    monkeypatch.setattr(pdf_figures, "figure_index", lambda *a, **k: figures)
    monkeypatch.setattr(
        pdf_figures, "render_figure_png",
        lambda pdf_path, figure, out_path, scale=3.0: patterned_jpeg(out_path),
    )
    content = "图 2-3 有内容\n正文"
    path = pdf_figures.ensure_figure_file(10, pdf, "2-3", assets_dir)
    assert path is not None and path.is_file()
    assert pdf_figures.blank_labels(assets_dir, pdf) == set()
    assert [f["label"] for f in pdf_figures.chapter_figures(10, pdf, content, assets_dir)] == ["2-3"]


def test_blank_labels_reset_when_pdf_changes(isolated, monkeypatch):
    factory, uploads, pdf = isolated
    assets_dir = uploads / "material_assets" / "10"
    pdf_figures.mark_blank_label(assets_dir, pdf, "1-1")
    assert pdf_figures.blank_labels(assets_dir, pdf) == {"1-1"}
    pdf.write_bytes(b"%PDF-1.4\n%changed\n")
    assert pdf_figures.blank_labels(assets_dir, pdf) == set()
