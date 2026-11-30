"""Request boundary regressions; no lifespan, service or real data required."""
from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, File, Request, UploadFile
from PIL import Image
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import StreamingResponse

from app.config import settings
from app.middleware.security import RateLimitMiddleware, RequestSizeLimitMiddleware
from app.routers import images


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def boundary_settings(monkeypatch):
    monkeypatch.setattr(settings, "MAX_REQUEST_BODY_MB", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_PER_MINUTE", 1)
    monkeypatch.setattr(settings, "AUTH_RATE_LIMIT_PER_MINUTE", 1)
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["https://client.example"])


def application(*, production_stack=False):
    app = FastAPI()
    if production_stack:
        # Exercise main.py's actual registration order without its lifespan.
        from app.main import app as production
        # CORS options are captured at import time (other test modules import
        # main during collection). Change only the allowed test origin, never
        # the middleware classes, registration order or security options.
        app.user_middleware = [
            Middleware(entry.cls, *entry.args, **{
                **entry.kwargs, "allow_origins": ["https://client.example"],
            }) if entry.cls is CORSMiddleware else entry
            for entry in production.user_middleware
        ]
    else:
        app.add_middleware(RequestSizeLimitMiddleware)

    @app.post("/api/auth/login")
    async def login(request: Request):
        return {"size": len(await request.body())}

    @app.post("/api/materials/upload")
    @app.post("/api/materials/upload-archive")
    @app.post("/api/images/upload")
    @app.post("/api/images/upload-background")
    @app.post("/api/images/upload-batch")
    async def upload(request: Request):
        return {"size": len(await request.body())}

    @app.post("/form")
    async def form(file: UploadFile = File(...)):
        return {"size": len(await file.read())}

    @app.post("/json")
    async def json_body(body: dict):
        return body

    @app.post("/stream")
    async def stream(request: Request):
        await request.body()

        async def events():
            yield b"data: first\n\n"
            yield b"data: second\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    return app


async def chunks(*sizes):
    for size in sizes:
        yield b"x" * size


@pytest.mark.anyio
async def test_production_stack_cors_429_and_preflight_budgets(boundary_settings):
    app = application(production_stack=True)
    origin = {"Origin": "https://client.example"}
    preflight = {**origin, "Access-Control-Request-Method": "POST"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(3):
            response = await client.options("/api/auth/login", headers=preflight)
            assert response.status_code == 200
        assert (await client.post("/api/auth/login", headers=origin)).status_code == 200
        response = await client.post("/api/auth/login", headers=origin)
        assert response.status_code == 429
        assert response.headers["access-control-allow-origin"] == origin["Origin"]
        assert response.headers["access-control-allow-credentials"] == "true"
        assert response.headers["retry-after"] == "60"
        assert "origin" in response.headers["vary"].lower()
        assert (await client.options("/api/auth/login", headers=preflight)).status_code == 200


@pytest.mark.anyio
@pytest.mark.parametrize("chunked", [False, True])
async def test_production_stack_cors_413(boundary_settings, chunked):
    app = application(production_stack=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/auth/login", headers={"Origin": "https://client.example"},
            content=chunks(1024 * 1024, 1) if chunked else b"x" * (1024 * 1024 + 1),
        )
    assert response.status_code == 413
    assert response.headers["access-control-allow-origin"] == "https://client.example"
    assert response.headers["access-control-allow-credentials"] == "true"


@pytest.mark.anyio
@pytest.mark.parametrize("sizes,status", [
    ((512 * 1024, 512 * 1024), 200),
    ((512 * 1024, 512 * 1024, 1), 413),
])
@pytest.mark.parametrize("declared", [None, "1", "invalid"])
async def test_actual_bytes_enforced_without_trusting_length(boundary_settings, sizes, status, declared):
    headers = {} if declared is None else {"Content-Length": declared}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application()), base_url="http://test",
    ) as client:
        response = await client.post("/api/auth/login", content=chunks(*sizes), headers=headers)
    assert response.status_code == status
    if status == 200:
        assert response.json()["size"] == sum(sizes)


@pytest.mark.anyio
@pytest.mark.parametrize("path,limit_mb", [
    ("/api/materials/upload", 7), ("/api/materials/upload-archive", 7),
    ("/api/images/upload", 6), ("/api/images/upload-background", 6),
    ("/api/images/upload-batch", 6),
])
async def test_upload_specific_limits_include_multipart_overhead(boundary_settings, monkeypatch, path, limit_mb):
    monkeypatch.setattr(settings, "MATERIAL_UPLOAD_MAX_MB", 2)
    monkeypatch.setattr(settings, "IMAGE_UPLOAD_MAX_MB", 1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application()), base_url="http://test",
    ) as client:
        assert (await client.post(path, content=chunks(limit_mb * 1024 * 1024))).status_code == 200
        assert (await client.post(path, content=chunks(limit_mb * 1024 * 1024, 1))).status_code == 413


@pytest.mark.anyio
async def test_multipart_limit_exception_remains_413(boundary_settings):
    prefix = b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="x.png"\r\n\r\n'

    async def body():
        yield prefix
        yield b"x" * (1024 * 1024)
        yield b"\r\n--boundary--\r\n"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application(production_stack=True)), base_url="http://test",
    ) as client:
        response = await client.post(
            "/form", content=body(), headers={"Content-Type": "multipart/form-data; boundary=boundary"},
        )
    assert response.status_code == 413


@pytest.mark.anyio
async def test_fastapi_json_parser_preserves_limit_exception(boundary_settings):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application(production_stack=True)), base_url="http://test",
    ) as client:
        response = await client.post(
            "/json", content=chunks(1024 * 1024, 1),
            headers={"Content-Type": "application/json"},
        )
    assert response.status_code == 413


def scope():
    return {"type": "http", "method": "POST", "path": "/body", "headers": []}


@pytest.mark.anyio
async def test_lazy_receive_and_sse_do_not_prebuffer(boundary_settings):
    received = 0
    sent = []

    async def receive():
        nonlocal received
        received += 1
        return {"type": "http.request", "body": b"x", "more_body": True}

    async def inner(scope, receive, send):
        assert received == 0
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"data: first\n\n", "more_body": True})
        assert received == 0
        await send({"type": "http.response.body", "body": b"data: last\n\n", "more_body": False})

    async def send(message):
        sent.append(message)

    await RequestSizeLimitMiddleware(inner)(scope(), receive, send)
    assert received == 0
    assert len(sent) == 3
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application(production_stack=True)), base_url="http://test",
    ) as client:
        response = await client.post("/stream", content=chunks(1, 2))
    assert response.text == "data: first\n\ndata: second\n\n"


@pytest.mark.anyio
@pytest.mark.parametrize("started", [False, True])
async def test_limit_exception_before_and_after_response_start(boundary_settings, started):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"x" * (1024 * 1024 + 1)}

    async def send(message):
        sent.append(message)

    async def inner(scope, receive, send):
        if started:
            await send({"type": "http.response.start", "status": 200, "headers": []})
        await receive()

    app = RequestSizeLimitMiddleware(inner)
    if started:
        with pytest.raises(HTTPException) as error:
            await app(scope(), receive, send)
        assert getattr(error.value, "status_code") == 413
        assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [200]
    else:
        await app(scope(), receive, send)
        assert sent[0]["status"] == 413


@pytest.mark.anyio
async def test_unrelated_receive_exception_propagates(boundary_settings):
    async def receive():
        raise OSError("transport failed")

    async def inner(scope, receive, send):
        await receive()

    async def send(message):
        pytest.fail("must not turn transport errors into a 413")

    with pytest.raises(OSError, match="transport failed"):
        await RequestSizeLimitMiddleware(inner)(scope(), receive, send)


@pytest.mark.anyio
async def test_fastapi_late_stream_limit_does_not_send_second_response(boundary_settings):
    app = FastAPI()
    app.add_middleware(RequestSizeLimitMiddleware)
    sent = []

    @app.post("/body")
    async def endpoint(request: Request):
        async def events():
            yield b"data: started\n\n"
            await request.body()
        return StreamingResponse(events(), media_type="text/event-stream")

    async def receive():
        return {"type": "http.request", "body": b"x" * (1024 * 1024 + 1)}

    async def send(message):
        sent.append(message)

    request_scope = {
        **scope(), "asgi": {"version": "3.0", "spec_version": "2.4"},
        "query_string": b"", "server": ("test", 80),
    }
    with pytest.raises(RuntimeError, match="response already started"):
        await app(request_scope, receive, send)
    assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [200]
    assert sent[1]["body"] == b"data: started\n\n"


@pytest.mark.anyio
async def test_preflight_bypass_without_cors_wrapper(boundary_settings):
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware)

    @app.api_route("/api/auth/login", methods=["OPTIONS", "POST"])
    async def endpoint():
        return {}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(2):
            assert (await client.options("/api/auth/login", headers={
                "Origin": "https://client.example", "Access-Control-Request-Method": "POST",
            })).status_code == 200
        assert (await client.post("/api/auth/login")).status_code == 200
        # Ordinary OPTIONS (not a CORS preflight) still uses the budget.
        assert (await client.options("/api/auth/login")).status_code == 429


@pytest.fixture
def image_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(images, "ensure_data_dirs", lambda: None)
    monkeypatch.setattr(images, "get_user_images_dir", lambda user_id: tmp_path)
    return tmp_path


def png():
    output = BytesIO()
    Image.new("RGB", (1, 1)).save(output, "PNG")
    return output.getvalue()


def image_file(data=None, name="safe.png"):
    return UploadFile(filename=name, file=BytesIO(png() if data is None else data))


@pytest.mark.anyio
async def test_batch_count_rejected_before_saving(image_dir, monkeypatch):
    monkeypatch.setattr(images, "MAX_BATCH_IMAGES", 2)
    with pytest.raises(HTTPException) as error:
        await images.upload_images_batch([image_file()] * 3, SimpleNamespace(id=1))
    assert error.value.status_code == 400
    assert not list(image_dir.iterdir())
    assert len(await images.upload_images_batch([image_file(), image_file()], SimpleNamespace(id=1))) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("overflow", [False, True])
async def test_batch_total_bytes_at_boundary_and_over(image_dir, monkeypatch, overflow):
    data = png()
    monkeypatch.setattr(images, "MAX_SIZE", len(data) * 2 - int(overflow))
    files = [image_file(data), image_file(data)]
    if overflow:
        with pytest.raises(HTTPException) as error:
            await images.upload_images_batch(files, SimpleNamespace(id=1))
        assert error.value.status_code == 400
        assert "总大小" in error.value.detail
        assert not list(image_dir.iterdir())
    else:
        result = await images.upload_images_batch(files, SimpleNamespace(id=1))
        assert len(result) == len(list(image_dir.iterdir())) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["validation", "write", "cancel"])
async def test_batch_failure_removes_only_current_request_files(image_dir, monkeypatch, failure):
    previous = image_dir / "previous.png"
    previous.write_bytes(b"keep")
    files = [image_file(), image_file()]
    if failure == "validation":
        files[1] = image_file(b"bad image")
    else:
        replace = images.os.replace
        calls = 0

        def failing_replace(source, dest):
            nonlocal calls
            calls += 1
            if calls == 2:
                if failure == "cancel":
                    raise asyncio.CancelledError()
                raise OSError("disk failed")
            return replace(source, dest)

        monkeypatch.setattr(images.os, "replace", failing_replace)
    expected = {"validation": HTTPException, "write": OSError, "cancel": asyncio.CancelledError}[failure]
    with pytest.raises(expected):
        await images.upload_images_batch(files, SimpleNamespace(id=1))
    assert list(image_dir.iterdir()) == [previous]
    assert previous.read_bytes() == b"keep"


@pytest.mark.anyio
async def test_batch_cleanup_failure_is_traceable_and_other_files_still_removed(image_dir, monkeypatch, caplog):
    unlink = Path.unlink
    refused = []

    def sometimes_refuse(path, *args, **kwargs):
        if not refused:
            refused.append(path)
            raise PermissionError("filesystem denied cleanup")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", sometimes_refuse)
    with pytest.raises(HTTPException):
        await images.upload_images_batch(
            [image_file(), image_file(), image_file(name="invalid.txt")],
            SimpleNamespace(id=1),
        )
    assert list(image_dir.iterdir()) == refused
    assert str(refused[0]) in caplog.text
    assert "Failed to compensate image batch file" in caplog.text
