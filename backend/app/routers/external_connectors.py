"""First-party REST interface for external connectors and intake receipts."""
from __future__ import annotations

import logging
from collections.abc import Awaitable
from contextlib import suppress
from typing import Annotated, TypeVar
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models.user import User
from app.schemas.external_connector import (
    ConnectionCreate, ConnectionPage, ConnectionPatch, ConnectionView, ConnectorErrorResponse,
    EventCreate, EventReceipt, EventSubmission,
)
from app.services import external_connector_service as connectors
from app.utils.demo_guard import is_locked_demo_account

logger = logging.getLogger(__name__)
MAX_CONNECTOR_BODY_BYTES = 8 * 1024
_NO_STORE = {"Cache-Control": "no-store"}
_BODY_METHODS = {"POST", "PATCH"}
_WRITE_METHODS = {"POST", "PATCH", "DELETE"}
T = TypeVar("T")


def _bounded_request(request: Request) -> Request:
    try:
        declared_length = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared_length = 0
    if declared_length > MAX_CONNECTOR_BODY_BYTES:
        raise connectors.error(413, "PAYLOAD_TOO_LARGE", "请求体超过 8 KiB")

    received_bytes = 0

    async def receive():
        nonlocal received_bytes
        message = await request.receive()
        if message["type"] == "http.request":
            received_bytes += len(message.get("body", b""))
            if received_bytes > MAX_CONNECTOR_BODY_BYTES:
                raise connectors.error(413, "PAYLOAD_TOO_LARGE", "请求体超过 8 KiB")
        return message

    return Request(request.scope, receive=receive)


class _ConnectorRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        is_intake = self.path.endswith("/events") and "POST" in self.methods
        invalid_code = "EVENT_INVALID" if is_intake else "CONNECTOR_INVALID"
        unavailable_code = "EVENT_PROCESSING_UNAVAILABLE" if is_intake else "CONNECTOR_UNAVAILABLE"

        async def handle(request: Request):
            try:
                if request.method in _BODY_METHODS:
                    request = _bounded_request(request)
                    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    if media_type != "application/json":
                        raise connectors.error(422, invalid_code, "请求须使用 JSON 格式")
                response = await handler(request)
            except RequestValidationError:
                # Unknown keys and invalid values may contain private content.
                raise connectors.error(422, invalid_code, "请求参数校验失败", headers=_NO_STORE) from None
            except SQLAlchemyError as exc:
                logger.warning("Connector database operation failed: %s", type(exc).__name__)
                raise connectors.error(503, unavailable_code, "服务暂不可用，请重试", headers=_NO_STORE) from None
            except HTTPException as exc:
                headers = {**(exc.headers or {}), **_NO_STORE}
                if exc.status_code == 401:
                    raise connectors.error(401, "UNAUTHENTICATED", "需要站内登录", headers=headers) from None
                if exc.status_code == 400 and request.method in _BODY_METHODS:
                    raise connectors.error(422, invalid_code, "请求体解析失败", headers=headers) from None
                exc.headers = headers
                raise
            response.headers.update(_NO_STORE)
            return response

        return handle


async def _first_party_user(
    request: Request, user: Annotated[User, Depends(get_current_user)],
) -> User:
    if request.method in _WRITE_METHODS and is_locked_demo_account(user):
        raise connectors.error(
            403,
            "DEMO_ACCOUNT_LOCKED",
            "演示账号已锁定外部连接写入操作；如需自定义配置或管理账号，请注册个人账号使用。",
        )
    origin = request.headers.get("origin")
    if request.method in _WRITE_METHODS and origin is not None:
        request_origin = f"{request.url.scheme}://{request.url.netloc}"
        public = urlsplit(settings.PUBLIC_BASE_URL)
        public_origin = f"{public.scheme}://{public.netloc}" if public.netloc else None
        if origin in {"", "null"} or origin not in (request_origin, public_origin, *settings.CORS_ORIGINS):
            raise connectors.error(403, "ORIGIN_NOT_ALLOWED", "请求来源不受信任")
    return user


async def _write(db: AsyncSession, operation: Awaitable[T]) -> T:
    # Commit before FastAPI can send a success response. In particular, a
    # rejected reservation (quota or validation) must never survive as a receipt.
    try:
        result = await operation
        await db.commit()
    except Exception:
        with suppress(SQLAlchemyError):
            await db.rollback()
        raise
    return result


def _error_responses(*codes: int) -> dict:
    return {code: {"model": ConnectorErrorResponse} for code in codes}


router = APIRouter(
    prefix="/connections", route_class=_ConnectorRoute, responses=_error_responses(401, 409, 422, 503),
)
Session = Annotated[AsyncSession, Depends(get_db)]
Account = Annotated[User, Depends(_first_party_user)]


@router.post("", status_code=201, responses=_error_responses(403, 413))
async def create_connection(payload: ConnectionCreate, db: Session, user: Account) -> ConnectionView:
    return await _write(db, connectors.create_connection(db, user.id, payload))


@router.get("")
async def list_connections(
    db: Session, user: Account, limit: Annotated[int, Query(ge=1, le=100)] = 20, after: UUID | None = None,
) -> ConnectionPage:
    return await connectors.list_connections(db, user.id, limit=limit, after=str(after) if after else None)


@router.get("/{connection_id}", responses=_error_responses(404))
async def get_connection(connection_id: UUID, db: Session, user: Account) -> ConnectionView:
    return ConnectionView.model_validate(await connectors.get_connection(db, user.id, str(connection_id)))


@router.patch("/{connection_id}", responses=_error_responses(403, 404, 413))
async def patch_connection(
    connection_id: UUID, payload: ConnectionPatch, db: Session, user: Account,
) -> ConnectionView:
    return await _write(db, connectors.patch_connection(db, user.id, str(connection_id), payload))


@router.delete("/{connection_id}", status_code=204, response_class=Response, responses=_error_responses(403, 404))
async def revoke_connection(connection_id: UUID, db: Session, user: Account) -> Response:
    await _write(db, connectors.revoke_connection(db, user.id, str(connection_id)))
    return Response(status_code=204)


@router.post(
    "/{connection_id}/events", status_code=202,
    responses={
        **_error_responses(403, 404, 413, 429),
        200: {"model": EventSubmission, "description": "Existing receipt for the same event"},
    },
)
async def submit_event(
    connection_id: UUID, payload: EventCreate, request: Request, response: Response, db: Session, user: Account,
) -> EventSubmission:
    if not settings.EXTERNAL_CONNECTOR_INGEST_ENABLED:
        raise connectors.error(503, "CONNECTOR_INGEST_DISABLED", "外部事件接收暂未启用")
    result = await _write(db, connectors.submit_event(db, user.id, str(connection_id), payload))
    if result.code == "EVENT_DUPLICATE":
        response.status_code = 200
    worker = getattr(request.app.state, "external_connector_worker", None)
    if worker is not None and result.status == "accepted":
        worker.wake()
    return result


@router.get("/{connection_id}/events/{receipt_id}", responses=_error_responses(404))
async def get_receipt(connection_id: UUID, receipt_id: UUID, db: Session, user: Account) -> EventReceipt:
    return await connectors.get_receipt(db, user.id, str(connection_id), str(receipt_id))
