"""REST endpoints for managing user-configured external MCP client servers."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services import mcp_client_service as mcp_client
from app.utils.demo_guard import ensure_not_locked_demo_account

router = APIRouter(prefix="/mcp-servers", tags=["外部 MCP"])
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class ExternalMcpServerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    slug: Optional[str] = Field(default=None, max_length=48)
    transport: Literal["streamable_http", "sse"] = "streamable_http"
    url: str = Field(min_length=1, max_length=500)
    auth_header_name: Optional[str] = Field(default="Authorization", max_length=64)
    auth_token: Optional[str] = Field(default=None, max_length=2000)
    enabled: bool = True
    tool_policy: Literal["read_only", "allow_all"] = "read_only"
    test_on_create: bool = True


class ExternalMcpServerUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    slug: Optional[str] = Field(default=None, max_length=48)
    transport: Optional[Literal["streamable_http", "sse"]] = None
    url: Optional[str] = Field(default=None, min_length=1, max_length=500)
    auth_header_name: Optional[str] = Field(default=None, max_length=64)
    auth_token: Optional[str] = Field(default=None, max_length=2000)
    clear_auth_token: bool = False
    enabled: Optional[bool] = None
    tool_policy: Optional[Literal["read_only", "allow_all"]] = None


def _raise_http_for_service_error(exc: Exception) -> None:
    if isinstance(exc, mcp_client.ExternalMcpConflictError):
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if isinstance(exc, mcp_client.ExternalMcpNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from None
    if isinstance(exc, mcp_client.ExternalMcpPolicyError):
        raise HTTPException(status_code=403, detail=str(exc)) from None
    if isinstance(exc, mcp_client.ExternalMcpValidationError):
        raise HTTPException(status_code=400, detail=str(exc)) from None
    raise exc


@router.get("")
async def list_mcp_servers(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = await mcp_client.list_servers(db, int(current_user.id))
    items = [mcp_client.serialize_server(row) for row in rows]
    return JSONResponse({"items": items, "total": len(items)}, headers=_NO_STORE)


@router.post("", status_code=201)
async def create_mcp_server(
    body: ExternalMcpServerCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "新增外部 MCP 服务")
    try:
        row = await mcp_client.create_server(
            db,
            int(current_user.id),
            name=body.name,
            slug=body.slug,
            transport=body.transport,
            url=body.url,
            auth_header_name=body.auth_header_name,
            auth_token=body.auth_token,
            enabled=body.enabled,
            tool_policy=body.tool_policy,
            test_on_create=body.test_on_create,
        )
    except mcp_client.ExternalMcpError as exc:
        _raise_http_for_service_error(exc)
    return JSONResponse(mcp_client.serialize_server(row), status_code=201, headers=_NO_STORE)


@router.patch("/{server_id}")
async def update_mcp_server(
    server_id: int,
    body: ExternalMcpServerUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "修改外部 MCP 服务")
    try:
        row = await mcp_client.update_server(
            db,
            int(current_user.id),
            server_id,
            name=body.name,
            slug=body.slug,
            transport=body.transport,
            url=body.url,
            auth_header_name=body.auth_header_name,
            auth_token=body.auth_token,
            clear_auth_token=body.clear_auth_token,
            enabled=body.enabled,
            tool_policy=body.tool_policy,
        )
    except mcp_client.ExternalMcpError as exc:
        _raise_http_for_service_error(exc)
    return JSONResponse(mcp_client.serialize_server(row), headers=_NO_STORE)


@router.delete("/{server_id}")
async def delete_mcp_server(
    server_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "删除外部 MCP 服务")
    deleted = await mcp_client.delete_server(db, int(current_user.id), server_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="外部 MCP 服务不存在")
    return JSONResponse({"ok": True, "id": server_id}, headers=_NO_STORE)


@router.post("/{server_id}/sync")
async def sync_mcp_server(
    server_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "同步外部 MCP 工具")
    try:
        row = await mcp_client.sync_server_tools(db, int(current_user.id), server_id)
    except mcp_client.ExternalMcpError as exc:
        _raise_http_for_service_error(exc)
    return JSONResponse(mcp_client.serialize_server(row), headers=_NO_STORE)
