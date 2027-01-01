"""Upload error localization preserves validation and cancellation cleanup."""
import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI, HTTPException, UploadFile

from app.auth import get_current_user
from app.database import get_db
from app.routers.materials import (
    MAX_IMAGE_ASSET_BYTES,
    _format_size_limit,
    _validate_material_file_signature,
    router,
    upload_material,
)


@pytest.mark.parametrize("locale", ["zh-CN", "en-US"])
def test_empty_image_file_error_is_localized(tmp_path, locale):
    image = tmp_path / "empty.png"
    image.write_bytes(b"")
    with pytest.raises(HTTPException) as error:
        _validate_material_file_signature(image, ".png", locale=locale)
    limit = _format_size_limit(MAX_IMAGE_ASSET_BYTES)
    expected = (
        f"The image is empty or exceeds the {limit} limit."
        if locale == "en-US" else f"图片为空或超过 {limit} 限制"
    )
    assert error.value.status_code == 400
    assert error.value.detail == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["zh-CN", "en-US"])
async def test_empty_image_asset_error_uses_request_locale_and_never_writes(locale):
    app = FastAPI()
    app.include_router(router, prefix="/api/materials")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)
    app.dependency_overrides[get_db] = lambda: AsyncMock()
    with patch("app.routers.materials_assets.get_owned_row", new=AsyncMock()) as owned, patch(
        "app.routers.materials_assets._save_material_asset_bytes",
    ) as save:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver",
        ) as client:
            response = await client.post(
                "/api/materials/1/assets", headers={"X-Mnemox-Locale": locale},
                data={"relative_path": "images/empty.png"},
                files={"file": ("empty.png", b"", "image/png")},
            )
    limit = _format_size_limit(MAX_IMAGE_ASSET_BYTES)
    expected = (
        f"The image is empty or exceeds the {limit} limit."
        if locale == "en-US" else f"图片为空或超过 {limit} 限制"
    )
    assert response.status_code == 400
    assert response.json() == {"detail": expected}
    owned.assert_awaited_once()
    save.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["zh-CN", "en-US"])
async def test_canceled_upload_is_localized_and_removes_saved_file(tmp_path, locale):
    request = SimpleNamespace(
        headers={"X-Mnemox-Locale": locale}, is_disconnected=AsyncMock(return_value=True),
    )
    file = UploadFile(filename="notes.md", file=io.BytesIO(b"# Synthetic test notes"))
    with patch("app.routers.materials.ensure_data_dirs"), patch(
        "app.routers.materials.get_uploads_dir", return_value=tmp_path,
    ), patch("app.routers.materials._ingest_saved_material", new=AsyncMock()) as ingest:
        with pytest.raises(HTTPException) as error:
            await upload_material(
                request=request, title="notes", file=file, sync_to_rag=False,
                db=AsyncMock(), current_user=SimpleNamespace(id=1),
            )
    assert error.value.status_code == 499
    assert error.value.detail == (
        "The client canceled the upload." if locale == "en-US" else "客户端已取消上传"
    )
    assert not list(tmp_path.iterdir())
    ingest.assert_not_awaited()
