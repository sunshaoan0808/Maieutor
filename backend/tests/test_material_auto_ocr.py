"""Upload-time automatic OCR queueing for scanned PDFs."""
from __future__ import annotations

import io
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.material import MaterialOcrJob
from app.models.user import User
from app.routers.materials import router as materials_router
from app.services import material_service, pdf_ocr_service
from app.utils.utc import utc_now_db


def _pdf_bytes(num_pages: int = 2) -> bytes:
    pages = [Image.new("RGB", (300, 400), color=(255, 255, 255)) for _ in range(num_pages)]
    buf = io.BytesIO()
    pages[0].save(buf, format="PDF", save_all=True, append_images=pages[1:])
    return buf.getvalue()


def _patch_extraction(
    monkeypatch: pytest.MonkeyPatch,
    *,
    text: str,
    page_count: int,
    is_scanned: bool,
) -> None:
    monkeypatch.setattr(
        material_service,
        "extract_pdf_toc_fast_isolated",
        lambda *_args, **_kwargs: {
            "page_count": page_count,
            "entries": [],
            "is_scanned": is_scanned,
            "sample_text": "",
        },
    )
    monkeypatch.setattr(
        material_service,
        "extract_text_isolated",
        lambda *_args, **_kwargs: text,
    )


@pytest_asyncio.fixture
async def auto_ocr_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MNEMOX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MATERIAL_AUTO_OCR_ON_UPLOAD", "true")

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'auto_ocr.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with factory.begin() as db:
        db.add(User(username="auto_alice", email="auto_alice@example.test", hashed_password="h"))

    app = FastAPI()
    app.include_router(materials_router, prefix="/api/materials")

    async def db_dep():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = db_dep
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )
    try:
        yield SimpleNamespace(client=client, factory=factory)
    finally:
        await client.aclose()
        await engine.dispose()


def _upload(client: httpx.AsyncClient, pdf_bytes: bytes, title: str):
    return client.post(
        "/api/materials/upload",
        files={"file": ("scan.pdf", pdf_bytes, "application/pdf")},
        data={"title": title, "sync_to_rag": "false"},
    )


@pytest.mark.asyncio
async def test_scanned_pdf_upload_auto_starts_ocr(auto_ocr_env, monkeypatch):
    started: list[tuple[int, int, str]] = []

    async def fake_start(db, user_id, material_id, **kwargs):
        started.append((int(user_id), int(material_id), str(kwargs.get("scope"))))
        return {"id": "ocr_fake", "status": "running"}

    monkeypatch.setattr(pdf_ocr_service, "start_material_ocr", fake_start)
    _patch_extraction(monkeypatch, text="", page_count=3, is_scanned=True)

    response = await _upload(auto_ocr_env.client, _pdf_bytes(3), "scanned.pdf")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["content_status"] in {"pending", "extracting"}
    assert started == [(1, body["id"], "full")]


@pytest.mark.asyncio
async def test_text_pdf_upload_does_not_start_ocr(auto_ocr_env, monkeypatch):
    started: list[int] = []

    async def fake_start(db, user_id, material_id, **kwargs):
        started.append(int(material_id))
        return {"id": "ocr_fake", "status": "running"}

    monkeypatch.setattr(pdf_ocr_service, "start_material_ocr", fake_start)
    _patch_extraction(monkeypatch, text="文字层正文。" * 100, page_count=2, is_scanned=False)

    response = await _upload(auto_ocr_env.client, _pdf_bytes(2), "text.pdf")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["content_status"] == "extracted"
    assert started == []


@pytest.mark.asyncio
async def test_auto_ocr_switch_off_keeps_upload_behavior(auto_ocr_env, monkeypatch):
    started: list[int] = []

    async def fake_start(db, user_id, material_id, **kwargs):
        started.append(int(material_id))
        return {"id": "ocr_fake", "status": "running"}

    monkeypatch.setattr(pdf_ocr_service, "start_material_ocr", fake_start)
    monkeypatch.setenv("MATERIAL_AUTO_OCR_ON_UPLOAD", "false")
    _patch_extraction(monkeypatch, text="", page_count=3, is_scanned=True)

    response = await _upload(auto_ocr_env.client, _pdf_bytes(3), "disabled.pdf")

    assert response.status_code == 200, response.text
    assert started == []


@pytest.mark.asyncio
async def test_auto_ocr_failure_does_not_break_upload(auto_ocr_env, monkeypatch):
    async def failing_start(db, user_id, material_id, **kwargs):
        raise RuntimeError("rendering dependency missing")

    monkeypatch.setattr(pdf_ocr_service, "start_material_ocr", failing_start)
    _patch_extraction(monkeypatch, text="", page_count=3, is_scanned=True)

    response = await _upload(auto_ocr_env.client, _pdf_bytes(3), "broken_ocr.pdf")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["content_status"] == "pending"

    fetched = await auto_ocr_env.client.get(f"/api/materials/{body['id']}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["id"] == body["id"]
    assert fetched.json()["content_status"] == "pending"


@pytest.mark.asyncio
async def test_reupload_with_running_job_does_not_start_another(auto_ocr_env, monkeypatch):
    started: list[int] = []

    async def fake_start(db, user_id, material_id, **kwargs):
        started.append(int(material_id))
        now = utc_now_db()
        db.add(
            MaterialOcrJob(
                id=f"ocr_fake_{len(started)}",
                user_id=int(user_id),
                material_id=int(material_id),
                scope="full",
                start_page=1,
                end_page=3,
                total_pages=3,
                completed_pages=0,
                cached_pages=0,
                failed_pages=0,
                status="running",
                created_at=now,
                updated_at=now,
            )
        )
        await db.commit()
        return {"id": f"ocr_fake_{len(started)}", "status": "running"}

    monkeypatch.setattr(pdf_ocr_service, "start_material_ocr", fake_start)
    _patch_extraction(monkeypatch, text="", page_count=3, is_scanned=True)

    pdf_bytes = _pdf_bytes(3)
    first = await _upload(auto_ocr_env.client, pdf_bytes, "repeat.pdf")
    assert first.status_code == 200, first.text
    assert len(started) == 1

    second = await _upload(auto_ocr_env.client, pdf_bytes, "repeat.pdf")
    assert second.status_code == 200, second.text
    assert second.json()["duplicate"] is True
    assert second.json()["id"] == first.json()["id"]
    assert len(started) == 1
