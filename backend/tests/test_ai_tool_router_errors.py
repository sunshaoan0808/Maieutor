"""The JEV connectivity probe returns classified errors, never upstream text."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.routers.ai_settings import (
    ToolRouterTestRequest,
    test_tool_router as probe_tool_router,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "upstream_code", "expected_code", "expected_upstream_code", "retryable", "message"),
    [
        (401, "invalid_api_key", "invalid_api_key", "invalid_api_key", False,
         "API Key 不正确或没有权限。请检查当前供应商的 API Key。"),
        (429, "rate_limit_error", "rate_limit", "rate_limit_error", True,
         "AI 供应商请求过于频繁，暂时限流。"),
        (400, "synthetic-private-code", "provider_request_failed", None, False,
         "AI 服务请求失败。请检查供应商配置后重试。"),
    ],
)
async def test_tool_router_probe_returns_safe_classified_failures(
    status, upstream_code, expected_code, expected_upstream_code, retryable, message,
):
    request = httpx.Request("POST", "https://jev.example/v1/decisions")
    response = httpx.Response(
        status,
        request=request,
        json={"error": {
            "type": upstream_code,
            "message": "synthetic-private-input; credential=not-a-real-key",
        }},
    )
    error = httpx.HTTPStatusError("synthetic-private-upstream-error", request=request, response=response)
    db = AsyncMock()
    db.scalar.return_value = None

    with patch(
        "app.routers.ai_settings.validate_ai_provider_url",
        new=AsyncMock(return_value="https://jev.example/v1"),
    ), patch(
        "app.services.ai_tool_router.test_jev_connection",
        new=AsyncMock(side_effect=error),
    ) as connect:
        result = await probe_tool_router(
            ToolRouterTestRequest(
                base_url="https://jev.example/v1", api_key="test-only-key", model="jev-test",
            ),
            db=db,
            current_user=SimpleNamespace(id=1),
        )

    connect.assert_awaited_once_with(
        base_url="https://jev.example/v1", api_key="test-only-key", model="jev-test",
    )
    db.commit.assert_not_awaited()
    assert result.success is False
    assert result.model == "jev-test"
    assert result.code == expected_code
    assert result.message == message
    assert result.action
    assert result.retryable is retryable
    assert result.upstream_status == status
    assert result.upstream_code == expected_upstream_code
    payload = result.model_dump_json()
    for private_text in (
        "synthetic-private-input", "not-a-real-key", "synthetic-private-upstream-error",
        "synthetic-private-code", "test-only-key",
    ):
        assert private_text not in payload
