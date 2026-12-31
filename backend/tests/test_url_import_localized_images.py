"""Tests for Track A: URL import full-text + localized offline images to Markdown."""
from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
import httpx
from PIL import Image
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
import app.main  # noqa: F401
from app.models.material import Material
from app.models.retrieval import RetrievalProjection, RetrievalProjectionChunk
from app.models.user import User
from app.routers.materials import router as materials_router
from app.services import material_image_service, safe_web_fetch, web_material_importer
from app.utils.paths import from_repo_relative


_EXTERNAL_MD_IMG_RE = re.compile(r"!\[[^\]]*\]\(\s*<?(?:https?:)?//", re.IGNORECASE)
_EXTERNAL_HTML_IMG_RE = re.compile(r"<img\b[^>]*?(?:https?:)?//", re.IGNORECASE)


def _make_image_bytes(fmt: str = "PNG", size: tuple[int, int] = (32, 24), color: str = "steelblue") -> bytes:
    buf = io.BytesIO()
    mode = "RGB" if fmt.upper() in {"JPEG", "JPG"} else "RGBA"
    Image.new(mode, size, color).save(buf, format="JPEG" if fmt.upper() == "JPG" else fmt.upper())
    return buf.getvalue()


def _safe_svg_bytes() -> bytes:
    return (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="80" height="40" viewBox="0 0 80 40">'
        b'<rect x="2" y="2" width="76" height="36" rx="6" fill="#2563eb" />'
        b'<text x="12" y="24" fill="#ffffff">Flow</text>'
        b"</svg>"
    )


def _install_mock_web_client(monkeypatch, module, handler):
    requests: list[httpx.Request] = []

    def dispatch(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    def factory(*, timeout=15.0):
        return httpx.AsyncClient(
            transport=httpx.MockTransport(dispatch),
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        )

    monkeypatch.setattr(module, "create_public_web_client", factory)
    return requests


def test_markdown_clipper_extracts_images_resolves_relative_and_skips_trackers():
    html = """
    <html>
      <head><title>Deep Attention Guide</title></head>
      <body>
        <nav><img src="/logo.png" alt="nav-logo" /></nav>
        <article>
          <h1>Deep Attention</h1>
          <p>Intro text.</p>
          <img src="/assets/arch.png" alt="System [Arch]" />
          <img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" data-src="images/lazy.webp" title="Lazy Diagram" />
          <img data-original="//cdn.example.com/media/orig.jpg" />
          <img data-actualsrc="https://img.example.com/actual.png" alt="Actual" />
          <img data-lazy-src="sub/pic 1.png" alt="Space Path" />
          <img srcset="https://cdn.example.com/s1.png 1x, https://cdn.example.com/s2.png 2x" alt="Srcset" />
          <img src="https://tracker.example.com/pixel.gif" width="1" height="1" alt="tracker" />
          <img src="https://tracker.example.com/pixel2.gif" height="1px" />
          <img src="data:image/png;base64,AAAA" alt="inline-data" />
          <img src="javascript:alert(1)" alt="xss" />
        </article>
        <footer><img src="/footer-badge.png" alt="footer" /></footer>
      </body>
    </html>
    """
    clipper = safe_web_fetch._MarkdownClipper(base_url="https://blog.example.com/posts/guide.html")
    clipper.feed(html)
    rendered = clipper.render()

    assert clipper.title == "Deep Attention Guide"
    assert "![System (Arch)](https://blog.example.com/assets/arch.png)" in rendered
    assert "![Lazy Diagram](https://blog.example.com/posts/images/lazy.webp)" in rendered
    assert "![图片](https://cdn.example.com/media/orig.jpg)" in rendered
    assert "![Actual](https://img.example.com/actual.png)" in rendered
    assert "![Space Path](https://blog.example.com/posts/sub/pic%201.png)" in rendered
    assert "![Srcset](https://cdn.example.com/s1.png)" in rendered

    assert "nav-logo" not in rendered
    assert "footer-badge" not in rendered
    assert "tracker.example.com" not in rendered
    assert "inline-data" not in rendered
    assert "javascript:" not in rendered


@pytest.mark.asyncio
async def test_fetch_public_url_markdown_passes_final_redirected_base_url(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://example.com/old":
            return httpx.Response(302, headers={"location": "https://docs.example.com/v2/article.html"})
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=(
                "<html><head><title>Redirected Post</title></head><body>"
                "<p>This article explains memory systems in sufficient detail for direct extraction "
                "without triggering SPA shell fallback heuristics at all.</p>"
                "<p>More explanation about attention, caching, and retrieval pipelines in modern systems.</p>"
                '<img src="figs/diagram.png" alt="Memory Diagram" />'
                "</body></html>"
            ),
        )

    _install_mock_web_client(monkeypatch, safe_web_fetch, handler)
    clipped = await safe_web_fetch.fetch_public_url_markdown("https://example.com/old")
    assert clipped["url"] == "https://docs.example.com/v2/article.html"
    assert "![Memory Diagram](https://docs.example.com/v2/figs/diagram.png)" in clipped["markdown"]


@pytest.mark.asyncio
async def test_localize_markdown_images_dedups_validates_and_degrades_failures():
    png_bytes = _make_image_bytes("PNG")
    jpg_bytes = _make_image_bytes("JPEG")
    webp_bytes = _make_image_bytes("WEBP")
    svg_bytes = _safe_svg_bytes()

    saved: dict[str, bytes] = {}
    fetched_urls: list[str] = []

    def fake_save(material_id: int, rel_path: PurePosixPath, data: bytes) -> Path:
        assert material_id == 42
        saved[rel_path.as_posix()] = data
        return Path("/tmp") / rel_path.as_posix()

    async def fake_fetch(url: str) -> tuple[bytes, str]:
        fetched_urls.append(url)
        if url == "https://cdn.example.com/a.png":
            return png_bytes, "image/png"
        if url == "https://cdn.example.com/b.jpg":
            return jpg_bytes, "image/jpeg"
        if url == "https://cdn.example.com/c.webp":
            return webp_bytes, "image/webp"
        if url == "https://cdn.example.com/safe.svg":
            return svg_bytes, "image/svg+xml"
        if url == "https://cdn.example.com/xss.svg":
            return b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "image/svg+xml"
        if url == "https://cdn.example.com/onclick.svg":
            return b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><rect width="10" height="10"/></svg>', "image/svg+xml"
        if url == "https://cdn.example.com/html.png":
            return b"<html><body>403 forbidden</body></html>", "text/html"
        if url == "https://cdn.example.com/huge.png":
            return b"\x89PNG\r\n\x1a\n" + b"0" * (web_material_importer.MAX_WEB_IMAGE_BYTES + 10), "image/png"
        raise httpx.HTTPStatusError(
            "404",
            request=httpx.Request("GET", url),
            response=httpx.Response(404),
        )

    markdown = "\n\n".join([
        "# Article",
        '![Diagram A](https://cdn.example.com/a.png "Figure 1")',
        "![Diagram A Repeat](https://cdn.example.com/a.png)",
        "![Photo B](//cdn.example.com/b.jpg)",
        '<img data-src="https://cdn.example.com/c.webp" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" alt="Raw Lazy" />',
        '<img src="https://tracker.example.com/p.gif" width="1" height="1" />',
        "![Safe Vector](https://cdn.example.com/safe.svg)",
        "![XSS Vector](https://cdn.example.com/xss.svg)",
        "![Onload Vector](https://cdn.example.com/onclick.svg)",
        "![Fake HTML](https://cdn.example.com/html.png)",
        "![Too Large](https://cdn.example.com/huge.png)",
        "![Missing](https://cdn.example.com/404.png)",
        "![Local Loopback](http://127.0.0.1/secret.png)",
        "![Metadata SSRF](http://169.254.169.254/latest/meta-data/)",
        "![Existing Local](/api/materials/42/assets/existing.png)",
        "![Relative Local](images/keep_me.png)",
    ])

    rewritten, localized, failed = await web_material_importer.localize_markdown_images(
        markdown,
        material_id=42,
        base_url="https://blog.example.com/post",
        save_asset_fn=fake_save,
        fetch_image_fn=fake_fetch,
    )

    assert localized == 4
    assert failed == 7
    # Deduplicated: a.png fetched only once; SSRF URLs never passed to fake_fetch
    assert fetched_urls.count("https://cdn.example.com/a.png") == 1
    assert all("127.0.0.1" not in u and "169.254.169.254" not in u for u in fetched_urls)

    assert list(saved.keys()) == [
        "web_images/img_001.png",
        "web_images/img_002.jpg",
        "web_images/img_003.webp",
        "web_images/img_004.svg",
    ]
    assert "![Diagram A](/api/materials/42/assets/web_images/img_001.png)" in rewritten
    assert "![Diagram A Repeat](/api/materials/42/assets/web_images/img_001.png)" in rewritten
    assert "![Photo B](/api/materials/42/assets/web_images/img_002.jpg)" in rewritten
    assert "![Raw Lazy](/api/materials/42/assets/web_images/img_003.webp)" in rewritten
    assert "![Safe Vector](/api/materials/42/assets/web_images/img_004.svg)" in rewritten

    # Failed / blocked images cleanly degraded
    assert "> [图片未能离线保存：XSS Vector]" in rewritten
    assert "> [图片未能离线保存：Onload Vector]" in rewritten
    assert "> [图片未能离线保存：Fake HTML]" in rewritten
    assert "> [图片未能离线保存：Too Large]" in rewritten
    assert "> [图片未能离线保存：Missing]" in rewritten
    assert "> [图片未能离线保存：Local Loopback]" in rewritten
    assert "> [图片未能离线保存：Metadata SSRF]" in rewritten

    # Existing local / relative paths untouched
    assert "![Existing Local](/api/materials/42/assets/existing.png)" in rewritten
    assert "![Relative Local](images/keep_me.png)" in rewritten
    assert "tracker.example.com" not in rewritten

    # HARD RULE: zero public/external image links remain
    assert _EXTERNAL_MD_IMG_RE.search(rewritten) is None
    assert _EXTERNAL_HTML_IMG_RE.search(rewritten) is None


@pytest.mark.asyncio
async def test_localize_markdown_images_enforces_40_image_cap_and_referer_headers(monkeypatch):
    png_bytes = _make_image_bytes("PNG", size=(16, 16))
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path == "/redirect-ok":
            return httpx.Response(302, headers={"location": "https://cdn.example.com/img-1.png"})
        if request.url.path == "/redirect-ssrf":
            return httpx.Response(302, headers={"location": "http://127.0.0.1/internal.png"})
        return httpx.Response(200, headers={"content-type": "image/png"}, content=png_bytes)

    _install_mock_web_client(monkeypatch, web_material_importer, handler)

    saved: list[str] = []

    def fake_save(mid: int, rel_path: PurePosixPath, data: bytes) -> Path:
        saved.append(rel_path.as_posix())
        return Path("/tmp") / rel_path.as_posix()

    lines = [
        "![Redirect OK](https://cdn.example.com/redirect-ok)",
        "![Redirect SSRF](https://cdn.example.com/redirect-ssrf)",
    ]
    for i in range(1, 43):
        lines.append(f"![Img {i}](https://cdn.example.com/item-{i}.png)")
    markdown = "\n\n".join(lines)

    rewritten, localized, failed = await web_material_importer.localize_markdown_images(
        markdown,
        material_id=7,
        base_url="https://blog.example.com/article",
        save_asset_fn=fake_save,
    )

    # 44 unique URLs total; first 40 attempted (redirect-ok succeeds, redirect-ssrf fails, 38 item-* succeed) -> 39 localized, 5 failed
    assert localized == 39
    assert failed == 5
    assert len(saved) == 39
    assert any(h.get("referer") == "https://blog.example.com/article" for h in seen_headers)
    assert any("Mozilla/5.0" in h.get("user-agent", "") for h in seen_headers)
    assert "> [图片未能离线保存：Redirect SSRF]" in rewritten
    assert "> [图片未能离线保存：Img 42]" in rewritten
    assert _EXTERNAL_MD_IMG_RE.search(rewritten) is None


@pytest.mark.asyncio
async def test_end_to_end_import_url_and_markdown_localize_on_disk_db_and_routes(monkeypatch):
    png_bytes = _make_image_bytes("PNG", size=(64, 48), color="navy")
    gif_bytes = _make_image_bytes("GIF", size=(40, 30), color="green")

    article_html = """
    <html>
      <head><title>Context Engineering Handbook</title></head>
      <body>
        <article>
          <h1>Context Engineering Handbook</h1>
          <p>Context engineering organizes prompts, tools, memory, and retrieved knowledge into a cohesive working state for LLMs.</p>
          <p>Below are the core pipeline diagrams that illustrate offline archival and structured retrieval.</p>
          <img src="/static/pipeline.png" alt="Pipeline Diagram" />
          <img data-src="https://cdn.example.com/loop.gif" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" alt="Feedback Loop" />
          <img src="https://cdn.example.com/missing.png" alt="Broken Diagram" />
          <img src="http://127.0.0.1/private.png" alt="Blocked Private" />
          <img src="https://cdn.example.com/pixel.gif" width="1" height="1" />
        </article>
      </body>
    </html>
    """

    def page_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://handbook.example.com/guide":
            return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=article_html)
        return httpx.Response(404)

    def image_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://handbook.example.com/static/pipeline.png":
            return httpx.Response(200, headers={"content-type": "image/png"}, content=png_bytes)
        if url == "https://cdn.example.com/loop.gif":
            return httpx.Response(200, headers={"content-type": "image/gif"}, content=gif_bytes)
        return httpx.Response(404, headers={"content-type": "text/html"}, text="not found")

    _install_mock_web_client(monkeypatch, safe_web_fetch, page_handler)
    _install_mock_web_client(monkeypatch, web_material_importer, image_handler)

    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp) / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        with patch.dict(os.environ, {"MNEMOX_DATA_DIR": str(data_dir)}):
            engine = create_async_engine(f"sqlite+aiosqlite:///{Path(tmp) / 'track_a.db'}")
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            factory = async_sessionmaker(engine, expire_on_commit=False)

            async with factory.begin() as db:
                db.add(User(username="learner1", email="l1@example.com", hashed_password="x"))

            user = SimpleNamespace(id=1)

            # 1. Direct service call: import_url_as_material with folder_path
            async with factory() as db:
                result = await web_material_importer.import_url_as_material(
                    db,
                    user,
                    url="https://handbook.example.com/guide",
                    folder_path="AI / 上下文工程",
                    sync_to_rag=False,
                )

            mat_id = result["id"]
            assert result["title"] == "AI / 上下文工程 / Context Engineering Handbook.md"
            assert result["folder_path"] == "AI / 上下文工程"
            assert result["localized_image_count"] == 2
            assert result["failed_image_count"] == 2
            assert result["url"] == "https://handbook.example.com/guide"

            resp_content = result["response"].content or ""
            assert f"![Pipeline Diagram](/api/materials/{mat_id}/assets/web_images/img_001.png)" in resp_content
            assert f"![Feedback Loop](/api/materials/{mat_id}/assets/web_images/img_002.gif)" in resp_content
            assert "> [图片未能离线保存：Broken Diagram]" in resp_content
            assert "> [图片未能离线保存：Blocked Private]" in resp_content
            assert _EXTERNAL_MD_IMG_RE.search(resp_content) is None
            assert _EXTERNAL_HTML_IMG_RE.search(resp_content) is None

            # Verify DB row, file on disk, SHA-256 file_hash, saved asset bytes, and list_material_images
            async with factory() as db:
                row = await db.scalar(select(Material).where(Material.id == mat_id))
                assert row is not None
                assert row.folder_source == "manual"
                assert row.content == resp_content

                disk_md = from_repo_relative(row.file_path)
                assert disk_md.is_file()
                disk_bytes = disk_md.read_bytes()
                assert disk_bytes.decode("utf-8") == resp_content
                assert row.file_hash == hashlib.sha256(disk_bytes).hexdigest()

                asset1 = data_dir / "uploads" / "material_assets" / str(mat_id) / "web_images" / "img_001.png"
                asset2 = data_dir / "uploads" / "material_assets" / str(mat_id) / "web_images" / "img_002.gif"
                assert asset1.is_file() and asset1.read_bytes() == png_bytes
                assert asset2.is_file() and asset2.read_bytes() == gif_bytes

                listed = await material_image_service.list_material_images(db, user_id=1, material_id=mat_id)
                assert [item["asset_path"] for item in listed] == [
                    "web_images/img_001.png",
                    "web_images/img_002.gif",
                ]
                assert listed[0]["alt"] == "Pipeline Diagram"
                assert (listed[0]["width"], listed[0]["height"]) == (64, 48)

                proj = await db.scalar(
                    select(RetrievalProjection).where(RetrievalProjection.source_id == mat_id)
                )
                assert proj is not None
                chunks = (
                    await db.execute(
                        select(RetrievalProjectionChunk).where(RetrievalProjectionChunk.projection_id == proj.id)
                    )
                ).scalars().all()
                chunk_text = "\n".join(c.text or "" for c in chunks)
                assert f"/api/materials/{mat_id}/assets/web_images/img_001.png" in chunk_text
                assert _EXTERNAL_MD_IMG_RE.search(chunk_text) is None

            # 2. Direct service call: import_markdown_as_material with source_url & external images
            async with factory() as db:
                md_result = await web_material_importer.import_markdown_as_material(
                    db,
                    user,
                    title="Agent 讲义",
                    content=(
                        "# Agent 讲义\n\n"
                        "核心图解：\n\n"
                        "![Loop](https://cdn.example.com/loop.gif)\n\n"
                        "![Dead](https://cdn.example.com/missing.png)\n"
                    ),
                    folder_path="学习讲义",
                    source_url="https://handbook.example.com/notes",
                    sync_to_rag=False,
                )

            md_id = md_result["id"]
            assert md_result["title"] == "学习讲义 / Agent 讲义.md"
            assert md_result["folder_path"] == "学习讲义"
            assert md_result["localized_image_count"] == 1
            assert md_result["failed_image_count"] == 1
            md_content = md_result["response"].content or ""
            assert "> 来源网址：https://handbook.example.com/notes" in md_content
            assert f"![Loop](/api/materials/{md_id}/assets/web_images/img_001.gif)" in md_content
            assert "> [图片未能离线保存：Dead]" in md_content
            assert _EXTERNAL_MD_IMG_RE.search(md_content) is None

            # 3. HTTP route POST /api/materials/import-url + GET asset route
            app = FastAPI()
            app.include_router(materials_router, prefix="/api/materials")

            async def db_dep():
                async with factory() as session:
                    yield session

            app.dependency_overrides[get_db] = db_dep
            app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                import_resp = await client.post(
                    "/api/materials/import-url",
                    json={
                        "url": "https://handbook.example.com/guide",
                        "title": "Route Import Copy",
                        "sync_to_rag": False,
                    },
                )
                assert import_resp.status_code == 200, import_resp.text
                payload = import_resp.json()
                route_mid = payload["id"]
                assert payload["title"] == "Route Import Copy.md"
                assert f"/api/materials/{route_mid}/assets/web_images/img_001.png" in payload["content"]
                assert _EXTERNAL_MD_IMG_RE.search(payload["content"]) is None

                img_resp = await client.get(f"/api/materials/{route_mid}/assets/web_images/img_001.png")
                assert img_resp.status_code == 200
                assert img_resp.headers["content-type"].startswith("image/png")
                assert img_resp.content == png_bytes

            # 4. Fallback keyless markdown result preserves & localizes Markdown images too
            async def fake_keyless(url: str) -> dict:
                return {
                    "url": url,
                    "title": "SPA Fallback Article",
                    "markdown": "Fallback body text.\n\n![Fallback Pic](https://handbook.example.com/static/pipeline.png)\n",
                    "extractor": "jina",
                }

            def spa_handler(request: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    200,
                    headers={"content-type": "text/html"},
                    text='<html><body><div id="__next"></div><script>enable javascript</script></body></html>',
                )

            _install_mock_web_client(monkeypatch, safe_web_fetch, spa_handler)
            monkeypatch.setattr(safe_web_fetch, "_fallback_keyless_extract", fake_keyless)

            async with factory() as db:
                fb_result = await web_material_importer.import_url_as_material(
                    db,
                    user,
                    url="https://spa.example.com/post",
                    sync_to_rag=False,
                )
            fb_id = fb_result["id"]
            assert fb_result["localized_image_count"] == 1
            assert fb_result["failed_image_count"] == 0
            fb_content = fb_result["response"].content or ""
            assert f"![Fallback Pic](/api/materials/{fb_id}/assets/web_images/img_001.png)" in fb_content
            assert _EXTERNAL_MD_IMG_RE.search(fb_content) is None

            await engine.dispose()
