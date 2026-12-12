"""Cross-route HTTP response contract: wire timestamps must always carry an offset."""
from __future__ import annotations

import json
import re

import httpx
import pytest

_DATE_TIME_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_TIMEZONE_SUFFIX = re.compile(r"(?:Z|[+-]\d{2}:\d{2})$", re.IGNORECASE)


def _install_env_audit() -> None:
    """Opt-in: record call stacks that mutate deployment-critical env vars."""
    import os
    import sys
    import traceback

    log_path = os.environ.get("MAIEUTOR_ENV_AUDIT")
    if not log_path:
        return
    watched = {"DB_PASSWORD", "SECRET_KEY", "ENVIRONMENT", "DATABASE_URL"}
    watched_hints = ("PASSWORD", "SECRET", "ENVIRONMENT", "DATABASE_URL")

    def _decode(value: object) -> str:
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return str(value)

    def _hook(event: str, args: tuple) -> None:
        if event != "os.putenv" or not args:
            return
        key = _decode(args[0])
        if key not in watched and not any(hint in key for hint in watched_hints):
            return
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(
                    f"{os.getpid()} {key}={_decode(args[1])[:3]}*** "
                    f"case={os.environ.get('PYTEST_CURRENT_TEST', '')}\n"
                )
                fh.write("".join(traceback.format_stack()[-8:]))
                fh.write("---\n")
        except Exception:
            pass

    sys.addaudithook(_hook)


def _disable_dotenv_autoload() -> None:
    """Stop third-party ``load_dotenv()`` calls from rewriting our environment.

    ``graphiti_core.driver.driver`` calls ``load_dotenv()`` at import time.
    python-dotenv walks up from the cwd and finds the repository ``.env``
    (``DB_PASSWORD``, ``SECRET_KEY``, ``ENVIRONMENT`` ...), so importing that
    module mid-test flips the app into "public deployment" mode: provider URLs
    must then be HTTPS and auth cookies become ``Secure``, which the HTTP test
    client refuses to send back. Import-time env mutation is never wanted
    inside the test process, so the autoload is disabled here.
    """

    try:
        import dotenv
        import dotenv.main as dotenv_main
    except Exception:  # dotenv is optional for the test suite
        return

    def _noop_load_dotenv(*args, **kwargs):
        return False

    dotenv.load_dotenv = _noop_load_dotenv
    dotenv_main.load_dotenv = _noop_load_dotenv
    dotenv_main.set_as_environment_variables = _noop_load_dotenv


_disable_dotenv_autoload()
_install_env_audit()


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


_SETTINGS_BASELINE: dict | None = None
_ENV_BASELINE: dict = {}
_LEAK_DETECTIONS: list[str] = []


def _restore_process_global_state(item_id: str = "") -> None:
    """Restore settings / DNS cache / rate-limit windows to their pre-test values.

    Several suites flip ``settings.ENVIRONMENT`` and hammer auth + registration
    endpoints. Without this guard the order of tests (or the xdist worker
    assignment) decides whether the next test sees a stale ``production``
    policy or an exhausted login bucket.

    This runs from pytest hooks rather than an autouse fixture on purpose:
    autouse fixtures are **not** applied to ``unittest.TestCase`` subclasses,
    which is exactly where the account/security suites live.
    """
    global _SETTINGS_BASELINE
    import os

    from app.config import settings as app_settings
    from app.middleware.security import reset_rate_limit_state
    from app.utils import outbound_url

    if _SETTINGS_BASELINE is None:
        _SETTINGS_BASELINE = dict(app_settings.__dict__)
        _ENV_BASELINE["DB_PASSWORD"] = os.environ.get("DB_PASSWORD")

    dirty = []
    if app_settings.ENVIRONMENT != _SETTINGS_BASELINE.get("ENVIRONMENT"):
        dirty.append(f"ENVIRONMENT={app_settings.ENVIRONMENT!r}")
    if app_settings.ALLOW_PRIVATE_AI_ENDPOINTS != _SETTINGS_BASELINE.get("ALLOW_PRIVATE_AI_ENDPOINTS"):
        dirty.append(f"ALLOW_PRIVATE_AI_ENDPOINTS={app_settings.ALLOW_PRIVATE_AI_ENDPOINTS!r}")
    if os.environ.get("DB_PASSWORD") != _ENV_BASELINE.get("DB_PASSWORD"):
        dirty.append("DB_PASSWORD changed")
    if dirty:
        _LEAK_DETECTIONS.append(f"{item_id} :: {', '.join(dirty)}")

    for key, value in _SETTINGS_BASELINE.items():
        if app_settings.__dict__.get(key) != value:
            app_settings.__dict__[key] = value
    baseline_pw = _ENV_BASELINE.get("DB_PASSWORD")
    if os.environ.get("DB_PASSWORD") != baseline_pw:
        if baseline_pw is None:
            os.environ.pop("DB_PASSWORD", None)
        else:
            os.environ["DB_PASSWORD"] = baseline_pw
    reset_rate_limit_state()
    outbound_url._dns_cache.clear()


def pytest_configure(config):  # noqa: ARG001 - pytest hook signature
    """Never require the chapter-prep background worker inside the test process.

    ``/health`` treats ``chapter_prep_worker`` as required whenever
    ``CHAPTER_PREP_WORKER_ENABLED`` and the environment is not ``test``. Test
    apps are built ad hoc without an app lifespan, so the worker never starts
    and every ``/health`` assertion would degrade. Disable the flag before the
    settings baseline is captured; suites that exercise the worker re-enable it
    explicitly. Set ``MAIEUTOR_TEST_KEEP_CHAPTER_PREP_WORKER=1`` to opt out.
    """
    import os

    if os.environ.get("MAIEUTOR_TEST_KEEP_CHAPTER_PREP_WORKER"):
        return
    from app.config import settings as app_settings

    app_settings.CHAPTER_PREP_WORKER_ENABLED = False


def pytest_report_header(config):  # noqa: ARG001 - pytest hook signature
    """Surface environment conditions that silently flip deployment policy.

    ``DB_PASSWORD`` in the environment makes ``_is_public_deployment()`` true,
    so every local-model/HTTP-stub test starts failing with "AI 服务地址必须
    使用 HTTPS". That is a shell-environment accident, not a code regression,
    and it is impossible to diagnose from the failure text alone.
    """
    import os

    notes = []
    if os.environ.get("DB_PASSWORD"):
        notes.append(
            "DB_PASSWORD is set in this shell -> tests run in PUBLIC deployment mode"
        )
    return notes


def pytest_runtest_setup(item):  # noqa: ARG001 - pytest hook signature
    _restore_process_global_state(f"SETUP {item.nodeid}")


def pytest_runtest_teardown(item, nextitem):  # noqa: ARG001 - pytest hook signature
    _restore_process_global_state(f"TEARDOWN {item.nodeid}")


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001 - pytest hook signature
    import os

    path = os.environ.get("PYTEST_STATE_LEAK_LOG")
    if path and _LEAK_DETECTIONS:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(_LEAK_DETECTIONS) + "\n")
