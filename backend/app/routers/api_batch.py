"""Authenticated batch GET transport for the web client.

The first paint of several pages issues 15-25 independent JSON GET requests.
Over a single HTTP connection that serializes across the browser's connection
pool.  This endpoint executes those GETs inside the ASGI app and returns the
results in one response, so the browser needs one network round-trip while the
existing per-resource routes remain the single source of truth.
"""
from __future__ import annotations

import asyncio
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth import get_current_user

router = APIRouter()

MAX_BATCH_REQUESTS = 30
_SUBREQUEST_TIMEOUT = 30.0
_FORWARDED_HEADERS = (
    "cookie",
    "authorization",
    "accept-language",
    "x-mnemox-locale",
    "x-mnemox-time-zone",
    "x-mnemox-user-id",
)


class BatchGetBody(BaseModel):
    requests: list[str] = Field(min_length=1, max_length=MAX_BATCH_REQUESTS)


def _validate_batch_path(raw: str) -> str:
    if not isinstance(raw, str) or len(raw) > 2048:
        raise HTTPException(status_code=400, detail="批量请求路径无效")
    parsed = urlsplit(raw)
    path = parsed.path
    if parsed.scheme or parsed.netloc or parsed.fragment:
        raise HTTPException(status_code=400, detail="批量请求只允许站内路径")
    if not path.startswith("/api/") or path.startswith("/api/_batch") or path.startswith("/api/mcp"):
        raise HTTPException(status_code=400, detail="批量请求路径不在允许范围")
    if any(token in path for token in ("/events", "/stream", "/download")):
        raise HTTPException(status_code=400, detail="流式或下载接口不支持批量")
    return raw


async def _run_subrequest(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> dict:
    try:
        response = await client.get(url, headers=headers)
    except httpx.TimeoutException:
        return {"status": 504, "text": "批量子请求超时", "content_type": "text/plain"}
    except httpx.HTTPError as exc:
        return {"status": 502, "text": f"批量子请求失败: {exc}", "content_type": "text/plain"}

    content_type = response.headers.get("content-type", "")
    result: dict = {"status": response.status_code, "content_type": content_type}
    if response.status_code == 204:
        return result
    if "json" in content_type.lower():
        try:
            result["json"] = response.json()
            return result
        except ValueError:
            pass
    result["text"] = response.text
    return result


@router.post("/api/_batch")
async def batch_get(
    payload: BatchGetBody,
    request: Request,
    _user=Depends(get_current_user),
):
    urls = [_validate_batch_path(raw) for raw in payload.requests]
    headers: dict[str, str] = {"accept": "application/json"}
    for name in _FORWARDED_HEADERS:
        value = request.headers.get(name)
        if value:
            headers[name] = value

    transport = httpx.ASGITransport(app=request.app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://batch.local",
        timeout=_SUBREQUEST_TIMEOUT,
        follow_redirects=True,
    ) as client:
        results = await asyncio.gather(
            *(_run_subrequest(client, url, headers) for url in urls),
            return_exceptions=True,
        )

    normalized: list[dict] = []
    for item in results:
        if isinstance(item, dict):
            normalized.append(item)
        else:
            normalized.append({"status": 500, "text": "批量子请求异常", "content_type": "text/plain"})
    return {"results": normalized}
