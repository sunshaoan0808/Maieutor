"""Regression tests for Wave 1 audit hardening (W1-1, W1-2, W1-4, W1-5)."""
from __future__ import annotations

import ast
import io
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from openpyxl import load_workbook
from pydantic import ValidationError

from app.routers.agent import AgentToolCallRequest
from app.routers.ai_settings import ProviderCreate, ProviderUpdate
from app.routers.chat import ChatRequest
from app.routers.chat_projects import MaterialBatchUpdate, ProjectFoldersUpdate
from app.routers.concepts import AssociateRequest
from app.routers.conversations import ConversationMessageCreate
from app.routers.learning import AdaptiveReplanRequest, GenerateTasksRequest
from app.routers.pomodoro import PomodorosBatchCreate
from app.services.silent_ai_policy import call_silent_chat
from app.services.study_export_formatter import (
    build_export_tables,
    render_study_report_bytes,
    sanitize_spreadsheet_cell,
)
from app.services.web_search import (
    SearchProviderSettings,
    _bounded_post_json,
    _bounded_public_get_text,
    _search_tavily,
)

SERVICES_DIR = Path(__file__).resolve().parents[1] / "app" / "services"


# ---------------------------------------------------------------------------
# W1-1: call_silent_chat & coverage of all 16 services
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_call_silent_chat_applies_reasoning_headroom_and_low_effort():
    captured: dict = {}

    class ThinkingProvider:
        model = "gpt-5"
        max_output_tokens = 16000

        async def chat(
            self,
            messages,
            system_prompt=None,
            temperature=0.7,
            reasoning_effort=None,
            max_tokens=None,
        ):
            captured["messages"] = messages
            captured["system_prompt"] = system_prompt
            captured["temperature"] = temperature
            captured["reasoning_effort"] = reasoning_effort
            captured["max_tokens"] = max_tokens
            return '{"ok": true}'

    provider = ThinkingProvider()
    out = await call_silent_chat(
        provider,
        [{"role": "user", "content": "hi"}],
        system_prompt="sys",
        temperature=0.1,
        base_max_tokens=1000,
        reasoning_max_tokens=3200,
        timeout=10.0,
    )
    assert out == '{"ok": true}'
    assert captured["max_tokens"] == 3200
    assert captured["reasoning_effort"] == "low"
    assert provider.max_output_tokens == 16000


@pytest.mark.asyncio
async def test_call_silent_chat_supports_legacy_and_kwonly_mocks():
    seen_limits: list[int] = []

    class LegacyPositionalProvider:
        model = "deepseek-reasoner"
        max_output_tokens = 8192

        async def chat(self, messages, system_prompt=None, temperature=0.1):
            seen_limits.append(self.max_output_tokens)
            return "ok-pos"

    class KwOnlyProvider:
        model = "gpt-4o"
        max_output_tokens = 4096

        async def chat(self, *, messages, system_prompt=None):
            return f"ok-kw:{len(messages)}"

    legacy = LegacyPositionalProvider()
    assert await call_silent_chat(
        legacy,
        [{"role": "user", "content": "x"}],
        system_prompt="s",
        base_max_tokens=800,
        reasoning_max_tokens=2600,
        timeout=None,
    ) == "ok-pos"
    assert seen_limits == [2600]
    assert legacy.max_output_tokens == 8192

    kw = KwOnlyProvider()
    assert await call_silent_chat(
        kw,
        [{"role": "user", "content": "y"}],
        system_prompt="s",
        temperature=None,
    ) == "ok-kw:1"

    from unittest.mock import AsyncMock

    async def kw_side_effect(**kwargs):
        return f"ok-mock:{len(kwargs['messages'])}"

    mock_provider = SimpleNamespace(
        model="gpt-4o",
        max_output_tokens=4096,
        chat=AsyncMock(side_effect=kw_side_effect),
    )
    assert await call_silent_chat(
        mock_provider,
        [{"role": "user", "content": "z"}],
        system_prompt="s",
    ) == "ok-mock:1"


def test_w1_1_services_do_not_call_bare_provider_chat():
    target_files = [
        "agent_service.py",
        "chapter_quiz_ai.py",
        "chat_titles.py",
        "chat_turn_persistence.py",
        "coach_persona_quote_service.py",
        "concept_service.py",
        "folder_mindmap_service.py",
        "hierarchical_plan_service.py",
        "material_learning_analysis.py",
        "material_service.py",
        "memory_service.py",
        "pdf_ocr_service.py",
        "practice_coaching.py",
        "review_lineage_service.py",
        "side_thread_service.py",
        "vision_fallback_service.py",
    ]
    bare_calls: list[str] = []
    for filename in target_files:
        tree = ast.parse((SERVICES_DIR / filename).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "chat"
            ):
                bare_calls.append(f"{filename}:{node.lineno}")
    assert bare_calls == [], f"Unexpected bare .chat() calls: {bare_calls}"


# ---------------------------------------------------------------------------
# W1-2: Request parameter and Pydantic list bounds
# ---------------------------------------------------------------------------


def test_w1_2_pydantic_bounds_reject_abuse():
    with pytest.raises(ValidationError):
        ConversationMessageCreate(role="system", content="hijack")
    with pytest.raises(ValidationError):
        ConversationMessageCreate(role="user", content="ok", image_data=["img"] * 11)
    with pytest.raises(ValidationError):
        AssociateRequest(text="abc", limit=0)
    with pytest.raises(ValidationError):
        AssociateRequest(text="abc", limit=51)
    with pytest.raises(ValidationError):
        GenerateTasksRequest(days=0)
    with pytest.raises(ValidationError):
        GenerateTasksRequest(days=366)
    with pytest.raises(ValidationError):
        AdaptiveReplanRequest(days=400)
    with pytest.raises(ValidationError):
        AgentToolCallRequest(tool="get_profile", limit=51)
    with pytest.raises(ValidationError):
        ChatRequest(message="hi", material_ids=list(range(51)))
    with pytest.raises(ValidationError):
        ChatRequest(message="hi", history=[{"role": "user", "content": "a"}] * 201)
    with pytest.raises(ValidationError):
        MaterialBatchUpdate(add_material_ids=list(range(201)))
    with pytest.raises(ValidationError):
        ProjectFoldersUpdate(folder_paths=["a"] * 201)
    with pytest.raises(ValidationError):
        PomodorosBatchCreate(records=[], completed_ats=[datetime(2026, 1, 1)] * 501)
    with pytest.raises(ValidationError):
        ProviderCreate(display_name="p", available_models=["m"] * 501)
    with pytest.raises(ValidationError):
        ProviderUpdate(available_models=["m"] * 501)


@pytest.mark.asyncio
async def test_w1_2_negative_pagination_returns_422_not_500():
    from app.auth import get_current_user
    from app.database import get_db
    from app.main import app

    fake_user = SimpleNamespace(id=1, username="tester")

    async def _fake_user():
        return fake_user

    async def _fake_db():
        yield None

    app.dependency_overrides[get_current_user] = _fake_user
    app.dependency_overrides[get_db] = _fake_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.get("/api/pomodoro/recent?limit=-1")
            r2 = await client.get("/api/materials/?skip=-5&limit=10")
            r3 = await client.get("/api/materials/?skip=0&limit=-1")
            r4 = await client.get("/api/materials/search?query=test&top_k=0")
            assert r1.status_code == 422
            assert r2.status_code == 422
            assert r3.status_code == 422
            assert r4.status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


# ---------------------------------------------------------------------------
# W1-4: CSV/Excel formula injection neutralization & bytes renderer
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("=CMD|' /C calc'!A0", "'=CMD|' /C calc'!A0"),
        ("+1+1", "'+1+1"),
        ("-2+3", "'-2+3"),
        ("@SUM(1,2)", "'@SUM(1,2)"),
        ("\t=1+1", "'\t=1+1"),
        ("\r=1+1", "'\r=1+1"),
        ("  =HYPERLINK(\"http://evil\")", "'  =HYPERLINK(\"http://evil\")"),
        ("正常学习任务", "正常学习任务"),
        ("", ""),
    ],
)
def test_w1_4_sanitize_spreadsheet_cell(raw: str, expected: str):
    assert sanitize_spreadsheet_cell(raw) == expected


def test_w1_4_export_neutralizes_formulas_in_csv_and_excel():
    pomos = [
        SimpleNamespace(
            started_at=datetime(2026, 12, 18, 9, 0),
            created_at=datetime(2026, 12, 18, 9, 0),
            duration=25.0,
            completed=True,
            stop_reason="completed",
            task_name="=HYPERLINK(\"http://evil.example\")",
        )
    ]
    wqs = [
        SimpleNamespace(
            question=SimpleNamespace(content="+1+cmd|' /C calc'!A0"),
            knowledge_point="@SUM(A1:A2)",
            wrong_count=2,
            review_count=1,
            recall_difficulty="hard",
            mastery_score=0.5,
            mastery_status="partial",
        )
    ]
    focus_df, mistake_df = build_export_tables(pomos, wqs, "zh-CN")
    assert focus_df.iloc[0]["任务名称"].startswith("'")
    assert mistake_df.iloc[0]["错题内容"].startswith("'")
    assert mistake_df.iloc[0]["知识点"].startswith("'")
    assert focus_df.iloc[0]["时长(分钟)"] == 25.0

    csv_bytes = render_study_report_bytes(pomos, wqs, "zh-CN", "csv")
    csv_text = csv_bytes.decode("utf-8-sig")
    assert "'=HYPERLINK" in csv_text

    xlsx_bytes = render_study_report_bytes(pomos, wqs, "zh-CN", "excel")
    wb = load_workbook(io.BytesIO(xlsx_bytes), read_only=True)
    assert wb.worksheets[0]["F2"].value == "'=HYPERLINK(\"http://evil.example\")"
    assert wb.worksheets[1]["A2"].value == "'+1+cmd|' /C calc'!A0"
    assert wb.worksheets[1]["B2"].value == "'@SUM(A1:A2)"


# ---------------------------------------------------------------------------
# W1-5: Hardened public web search client (SSRF redirects & byte bounds)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w1_5_public_get_blocks_private_redirect_and_caps_bytes():
    class RedirectToLoopbackClient:
        def stream(self, method, url, **kwargs):
            class _Ctx:
                async def __aenter__(self_inner):
                    return httpx.Response(
                        302,
                        headers={"location": "http://127.0.0.1/internal"},
                        request=httpx.Request(method, url),
                    )

                async def __aexit__(self_inner, exc_type, exc, tb):
                    return False

            return _Ctx()

    with pytest.raises(ValueError):
        await _bounded_public_get_text(
            RedirectToLoopbackClient(),
            "https://html.duckduckgo.com/html/",
            params={"q": "python"},
        )

    class OversizedStreamClient:
        def stream(self, method, url, **kwargs):
            class _Resp:
                status_code = 200
                headers = {}
                encoding = "utf-8"

                def raise_for_status(self_inner):
                    return None

                async def aiter_bytes(self_inner):
                    for _ in range(20):
                        yield b"A" * 100

            class _Ctx:
                async def __aenter__(self_inner):
                    return _Resp()

                async def __aexit__(self_inner, exc_type, exc, tb):
                    return False

            return _Ctx()

    clipped = await _bounded_public_get_text(
        OversizedStreamClient(),
        "https://www.bing.com/search",
        max_bytes=250,
    )
    assert len(clipped) == 250


@pytest.mark.asyncio
async def test_w1_5_tavily_post_rejects_oversized_response_and_uses_public_client():
    class OversizedPostClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def stream(self, method, url, **kwargs):
            class _Resp:
                status_code = 200
                headers = {}

                def raise_for_status(self_inner):
                    return None

                async def aiter_bytes(self_inner):
                    yield b"x" * 2048

            class _Ctx:
                async def __aenter__(self_inner):
                    return _Resp()

                async def __aexit__(self_inner, exc_type, exc, tb):
                    return False

            return _Ctx()

    with pytest.raises(ValueError, match="maximum allowed size"):
        await _bounded_post_json(
            OversizedPostClient(),
            "https://api.tavily.com/search",
            payload={"query": "test"},
            headers={},
            max_bytes=1024,
        )

    called_public_client = False

    class FakePublicClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, **kwargs):
            return httpx.Response(
                200,
                json={"results": [{"title": "Safe", "url": "https://example.com/safe", "content": "ok"}]},
                request=httpx.Request("POST", url),
            )

    def _fake_factory(*, timeout=20.0):
        nonlocal called_public_client
        called_public_client = True
        return FakePublicClient()

    with patch("app.services.web_search.create_public_web_client", side_effect=_fake_factory):
        res = await _search_tavily(
            "python",
            limit=3,
            settings=SearchProviderSettings(enabled=True, provider="tavily", tavily_api_key="tvly-key"),
        )
    assert called_public_client is True
    assert len(res) == 1 and res[0].title == "Safe"
