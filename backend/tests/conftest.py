"""Cross-route HTTP response contract: wire timestamps must always carry an offset."""
from __future__ import annotations

import json
import re

import httpx
import pytest

_DATE_TIME_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_TIMEZONE_SUFFIX = re.compile(r"(?:Z|[+-]\d{2}:\d{2})$", re.IGNORECASE)


def assert_response_datetime_zones(data: object, url: str) -> None:
    """Reject ambiguous time-of-day strings, without touching YYYY-MM-DD dates."""
    errors: list[str] = []

    def walk(value: object, path: str) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                walk(child, f"{path}.{key}")
        elif isinstance(value, list):
            for i, child in enumerate(value):
                walk(child, f"{path}[{i}]")
        elif isinstance(value, str):
            if _DATE_TIME_PREFIX.match(value) and not _TIMEZONE_SUFFIX.search(value):
                errors.append(f"{path}: {value[:90]!r}")

    walk(data, "$")
    if errors:
        pytest.fail(f"Naive datetime in JSON API response {url}:\n" + "\n".join(errors[:20]), pytrace=False)


@pytest.fixture(autouse=True)
def enforce_utc_api_response_datetimes(monkeypatch: pytest.MonkeyPatch):
    """Check JSON responses of all real HTTPX ASGI clients used by the test suite.

    Restrict the hook to ASGI transport so direct service tests, external HTTP
    stubs, SSE events and non-JSON download formats remain untouched.
    """
    original = httpx.ASGITransport.handle_async_request

    async def checked(self, request: httpx.Request) -> httpx.Response:
        response = await original(self, request)
        if "application/json" not in response.headers.get("content-type", "").lower():
            return response
        try:
            payload = json.loads(await response.aread())
        except (ValueError, UnicodeDecodeError):
            return response
        assert_response_datetime_zones(payload, str(request.url))
        return response

    monkeypatch.setattr(httpx.ASGITransport, "handle_async_request", checked)
