"""External MCP client service: registration CRUD, tool discovery, and guarded execution."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import copy
from dataclasses import dataclass
import hashlib
import json
import logging
import re
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.protocols import CHAT_COMPLETIONS
from app.models.external_mcp import ExternalMcpServer
from app.services.tool_registry import ToolSpec, coach_tool_schema
from app.utils.outbound_url import validate_ai_provider_url
from app.utils.prompt_safety import UNTRUSTED_CONTEXT_POLICY, wrap_untrusted_context
from app.utils.secret_crypto import decrypt_secret, encrypt_secret
from app.utils.utc import to_utc_iso, utc_now_db

logger = logging.getLogger(__name__)

SUPPORTED_TRANSPORTS = ("streamable_http", "sse")
SUPPORTED_TOOL_POLICIES = ("read_only", "allow_all")
MCP_TOOL_PREFIX = "mcp__"
MAX_MCP_RESULT_CHARS = 12_000
MAX_TOOLS_PER_SERVER = 100
MAX_TOOL_DISCOVERY_PAGES = 5
MAX_TOOL_NAME_LEN = 64
MAX_SLUG_LEN = 48
MAX_URL_LEN = 500
DEFAULT_DISCOVER_TIMEOUT_SECONDS = 12.0
DEFAULT_CALL_TIMEOUT_SECONDS = 20.0

_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_SLUG_SAFE_RE = re.compile(r"[^a-z0-9_-]+")
_TOOL_SAFE_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")

_MUTATION_NAME_TOKENS = frozenset({
    "delete",
    "del",
    "remove",
    "rm",
    "drop",
    "destroy",
    "purge",
    "wipe",
    "clear",
    "write",
    "update",
    "upsert",
    "create",
    "add",
    "insert",
    "edit",
    "modify",
    "patch",
    "put",
    "set",
    "append",
    "send",
    "post",
    "publish",
    "submit",
    "exec",
    "execute",
    "run",
    "eval",
    "shell",
    "bash",
    "cmd",
    "commit",
    "push",
    "merge",
    "revert",
    "archive",
    "move",
    "rename",
    "assign",
    "revoke",
    "grant",
    "approve",
    "reject",
    "cancel",
    "trigger",
    "dispatch",
    "start",
    "stop",
    "restart",
    "kill",
})


class ExternalMcpError(Exception):
    """Base error for external MCP operations."""


class ExternalMcpValidationError(ExternalMcpError, ValueError):
    """Raised when user-supplied MCP server configuration or URL is invalid."""


class ExternalMcpConflictError(ExternalMcpError, ValueError):
    """Raised when a server slug conflicts with an existing server for the same user."""


class ExternalMcpNotFoundError(ExternalMcpError, LookupError):
    """Raised when a server or tool does not exist for the current owner."""


class ExternalMcpPolicyError(ExternalMcpError, PermissionError):
    """Raised when an external tool invocation violates the server's tool_policy."""


@dataclass(frozen=True)
class ExternalMcpToolBundle:
    """Resolved LLM-ready external MCP tool declarations, specs, and metadata."""

    declarations: list[dict[str, Any]]
    metadata: dict[str, dict[str, Any]]
    tool_specs: dict[str, ToolSpec]

    def declarations_for(self, protocol: str) -> list[dict[str, Any]]:
        """Render provider-native declarations for OpenAI, Anthropic, or Gemini."""
        return [coach_tool_schema(spec, protocol) for spec in self.tool_specs.values()]


def _url_origin(url: str | None) -> str:
    parsed = urlsplit(str(url or "").strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def normalize_mcp_slug(slug: str | None, *, fallback_name: str | None = None) -> str:
    """Normalize a server slug to lowercase [a-z0-9_-] without double underscores."""
    explicit = slug is not None and bool(str(slug).strip())
    raw = str(slug if explicit else (fallback_name or "")).strip().lower()
    cleaned = _SLUG_SAFE_RE.sub("_", raw)
    # Double underscore is the delimiter in `mcp__<slug>__<tool_name>`, so collapse runs.
    cleaned = re.sub(r"_+", "_", cleaned)
    cleaned = re.sub(r"-+", "-", cleaned)
    cleaned = cleaned.strip("_-")[:MAX_SLUG_LEN].strip("_-")
    if cleaned:
        return cleaned
    if explicit:
        raise ExternalMcpValidationError("MCP 服务标识仅支持小写字母、数字、连字符和下划线")
    seed = str(fallback_name or "").strip()
    if not seed:
        raise ExternalMcpValidationError("MCP 服务名称不能为空")
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8]
    return f"mcp_{digest}"


def normalize_transport(value: str | None) -> str:
    transport = str(value or "streamable_http").strip().lower()
    if transport not in SUPPORTED_TRANSPORTS:
        raise ExternalMcpValidationError(
            f"不支持的传输协议：{transport}（仅支持 streamable_http 或 sse）"
        )
    return transport


def normalize_tool_policy(value: str | None) -> str:
    policy = str(value or "read_only").strip().lower()
    if policy not in SUPPORTED_TOOL_POLICIES:
        raise ExternalMcpValidationError(
            f"不支持的工具权限策略：{policy}（仅支持 read_only 或 allow_all）"
        )
    return policy


def normalize_auth_header_name(value: str | None) -> str:
    header = str(value or "").strip() or "Authorization"
    if not _HEADER_NAME_RE.match(header):
        raise ExternalMcpValidationError("认证请求头名称格式无效（仅支持字母、数字和短横线）")
    return header


def _validate_auth_token_input(token: str | None) -> str:
    raw = str(token or "").strip()
    if "\r" in raw or "\n" in raw:
        raise ExternalMcpValidationError("认证令牌不能包含换行符")
    return raw


async def validate_external_mcp_url(url: str | None) -> str:
    """Apply Maieutor's SSRF outbound URL guard to an external MCP server URL."""
    raw = str(url or "").strip()
    if not raw:
        raise ExternalMcpValidationError("MCP 服务地址不能为空")
    if len(raw) > MAX_URL_LEN:
        raise ExternalMcpValidationError(f"MCP 服务地址长度不能超过 {MAX_URL_LEN} 字符")
    try:
        validated = await validate_ai_provider_url(raw)
    except ValueError as exc:
        raise ExternalMcpValidationError(str(exc)) from exc
    if not validated:
        raise ExternalMcpValidationError("MCP 服务地址不能为空")
    return validated


def build_auth_headers(
    auth_header_name: str | None,
    encrypted_auth_token: str | None,
) -> dict[str, str]:
    """Decrypt a stored token and build outbound HTTP authentication headers."""
    token = decrypt_secret(encrypted_auth_token).strip() if encrypted_auth_token else ""
    if not token:
        return {}
    header_name = normalize_auth_header_name(auth_header_name)
    if header_name.lower() == "authorization" and " " not in token:
        value = f"Bearer {token}"
    else:
        value = token
    return {header_name: value}


def _read_annotation_flag(annotations: Any, *keys: str) -> bool | None:
    if annotations is None:
        return None
    for key in keys:
        if isinstance(annotations, dict):
            if key in annotations and isinstance(annotations[key], bool):
                return annotations[key]
        else:
            val = getattr(annotations, key, None)
            if isinstance(val, bool):
                return val
    return None


def infer_tool_read_only(tool_name: str, annotations: Any = None) -> bool:
    """Return True only when an external MCP tool is safe under read_only policy."""
    read_only_hint = _read_annotation_flag(annotations, "read_only_hint", "readOnlyHint")
    if read_only_hint is False:
        return False
    destructive_hint = _read_annotation_flag(annotations, "destructive_hint", "destructiveHint")
    if destructive_hint is True:
        return False

    expanded = _CAMEL_BOUNDARY_RE.sub(r"\1_\2", str(tool_name or "")).lower()
    tokens = [tok for tok in _TOKEN_SPLIT_RE.split(expanded) if tok]
    if any(tok in _MUTATION_NAME_TOKENS for tok in tokens):
        return False
    return True


def is_tool_allowed_by_policy(tool_entry: dict[str, Any], tool_policy: str) -> bool:
    """Check whether a cached tool entry is allowed under the server's tool_policy."""
    if str(tool_policy or "read_only").strip().lower() == "allow_all":
        return True
    if tool_entry.get("read_only") is False:
        return False
    return infer_tool_read_only(
        str(tool_entry.get("name") or ""),
        tool_entry.get("annotations"),
    )


def make_prefixed_tool_name(slug: str, tool_name: str) -> str:
    """Build a provider-safe prefixed tool name `mcp__<slug>__<tool_name>`."""
    safe_tool = _TOOL_SAFE_RE.sub("_", str(tool_name or "").strip()).strip("_") or "tool"
    candidate = f"{MCP_TOOL_PREFIX}{slug}__{safe_tool}"
    if len(candidate) <= MAX_TOOL_NAME_LEN:
        return candidate
    suffix = hashlib.sha256(f"{slug}:{tool_name}".encode("utf-8")).hexdigest()[:6]
    prefix_budget = MAX_TOOL_NAME_LEN - len(suffix) - 1
    return f"{candidate[:prefix_budget]}_{suffix}"


def parse_prefixed_tool_name(prefixed_name: str) -> tuple[str, str]:
    """Extract `(slug, tool_segment)` from `mcp__<slug>__<tool_name>`."""
    raw = str(prefixed_name or "").strip()
    if not raw.startswith(MCP_TOOL_PREFIX):
        raise ExternalMcpValidationError("invalid_external_mcp_tool_name")
    rest = raw[len(MCP_TOOL_PREFIX):]
    if "__" not in rest:
        raise ExternalMcpValidationError("invalid_external_mcp_tool_name")
    slug, tool_part = rest.split("__", 1)
    if not slug or not tool_part:
        raise ExternalMcpValidationError("invalid_external_mcp_tool_name")
    return slug, tool_part


def sanitize_mcp_input_schema(raw_schema: Any) -> dict[str, Any]:
    """Normalize an external tool's JSON Schema so OpenAI/Anthropic/Gemini accept it."""
    if not isinstance(raw_schema, dict):
        return {"type": "object", "properties": {}}
    schema = copy.deepcopy(raw_schema)
    schema.pop("$schema", None)
    if schema.get("type") != "object":
        schema["type"] = "object"
    props = schema.get("properties")
    if not isinstance(props, dict):
        schema["properties"] = {}
    required = schema.get("required")
    if required is not None:
        if isinstance(required, list):
            cleaned_req = [str(item) for item in required if isinstance(item, str) and item in schema["properties"]]
            if cleaned_req:
                schema["required"] = list(dict.fromkeys(cleaned_req))
            else:
                schema.pop("required", None)
        else:
            schema.pop("required", None)
    return schema


def parse_cached_tools(cached_tools_json: str | None) -> list[dict[str, Any]]:
    """Safely deserialize `cached_tools_json` from a server row."""
    if not cached_tools_json:
        return []
    try:
        raw = json.loads(cached_tools_json)
    except (ValueError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    items: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        read_only_raw = entry.get("read_only")
        read_only = (
            bool(read_only_raw)
            if isinstance(read_only_raw, bool)
            else infer_tool_read_only(name, entry.get("annotations"))
        )
        items.append({
            "name": name,
            "description": str(entry.get("description") or "").strip()[:500],
            "input_schema": sanitize_mcp_input_schema(entry.get("input_schema")),
            "read_only": read_only,
        })
    return items


def _make_dynamic_arguments_model(prefixed_name: str, input_schema: dict[str, Any]) -> type[BaseModel]:
    """Create a Pydantic model class wrapping an external MCP tool's JSON Schema."""
    frozen_schema = sanitize_mcp_input_schema(input_schema)

    class ExternalMcpArguments(BaseModel):
        model_config = ConfigDict(extra="allow")

        @model_validator(mode="before")
        @classmethod
        def _coerce_mapping(cls, value: Any) -> dict[str, Any]:
            if value is None:
                return {}
            if not isinstance(value, dict):
                raise ValueError("MCP tool arguments must be a JSON object")
            return value

        @classmethod
        def model_json_schema(cls, *args: Any, **kwargs: Any) -> dict[str, Any]:
            return copy.deepcopy(frozen_schema)

    safe_cls_name = re.sub(r"[^A-Za-z0-9_]", "_", f"ExternalMcpArgs_{prefixed_name}")
    ExternalMcpArguments.__name__ = safe_cls_name
    ExternalMcpArguments.__qualname__ = safe_cls_name
    return ExternalMcpArguments


def _sanitize_error_text(exc: BaseException, *, secret_to_redact: str = "") -> str:
    msg = str(exc).strip() or type(exc).__name__
    if secret_to_redact:
        msg = msg.replace(secret_to_redact, "[REDACTED]")
    msg = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[REDACTED]", msg)
    return msg[:400]


def _build_mcp_timeout(timeout_seconds: float) -> Any:
    try:
        import httpx2

        return httpx2.Timeout(timeout_seconds, read=timeout_seconds)
    except ImportError:
        import httpx

        return httpx.Timeout(timeout_seconds, read=timeout_seconds)


def _import_mcp_client_primitives() -> tuple[Any, Any, Any, Any]:
    """Import official MCP client primitives, supporting mcp v2 (and v1 fallback)."""
    from mcp.client.session import ClientSession
    from mcp.client.sse import sse_client
    import mcp.client.streamable_http as streamable_http_mod

    streamable_fn = getattr(streamable_http_mod, "streamable_http_client", None) or getattr(
        streamable_http_mod, "streamablehttp_client", None
    )
    if streamable_fn is None:
        raise ExternalMcpError("当前 MCP SDK 缺少 streamable_http_client 支持")

    create_http_client = getattr(streamable_http_mod, "create_mcp_http_client", None)
    if create_http_client is None:
        from mcp.shared._httpx_utils import create_mcp_http_client as _create_http

        create_http_client = _create_http

    return ClientSession, streamable_fn, sse_client, create_http_client


@asynccontextmanager
async def _open_mcp_session(
    server_url: str,
    transport: str,
    headers: dict[str, str] | None,
    timeout_seconds: float,
) -> AsyncIterator[Any]:
    """Open and initialize an official MCP ClientSession with guaranteed cleanup."""
    ClientSession, streamable_fn, sse_fn, create_http_client = _import_mcp_client_primitives()

    if transport == "sse":
        async with sse_fn(
            server_url,
            headers=headers or None,
            timeout=timeout_seconds,
            sse_read_timeout=timeout_seconds,
        ) as transport_streams:
            read_stream, write_stream = transport_streams[0], transport_streams[1]
            async with ClientSession(
                read_stream,
                write_stream,
                read_timeout_seconds=timeout_seconds,
            ) as session:
                await session.initialize()
                yield session
        return

    http_timeout = _build_mcp_timeout(timeout_seconds)
    async with create_http_client(
        headers=headers or None,
        timeout=http_timeout,
    ) as http_client:
        async with streamable_fn(
            server_url,
            http_client=http_client,
            terminate_on_close=True,
        ) as transport_streams:
            read_stream, write_stream = transport_streams[0], transport_streams[1]
            async with ClientSession(
                read_stream,
                write_stream,
                read_timeout_seconds=timeout_seconds,
            ) as session:
                await session.initialize()
                yield session


def _extract_tool_entry(tool: Any) -> dict[str, Any] | None:
    if isinstance(tool, dict):
        name = str(tool.get("name") or "").strip()
        description = str(tool.get("description") or "").strip()
        raw_schema = tool.get("input_schema") if "input_schema" in tool else tool.get("inputSchema")
        annotations = tool.get("annotations")
    else:
        name = str(getattr(tool, "name", "") or "").strip()
        description = str(getattr(tool, "description", "") or "").strip()
        raw_schema = getattr(tool, "input_schema", None)
        if raw_schema is None:
            raw_schema = getattr(tool, "inputSchema", None)
        annotations = getattr(tool, "annotations", None)

    if not name:
        return None
    return {
        "name": name,
        "description": description[:500],
        "input_schema": sanitize_mcp_input_schema(raw_schema),
        "read_only": infer_tool_read_only(name, annotations),
    }


async def discover_external_mcp_tools(
    server_url: str,
    transport: str = "streamable_http",
    headers: dict[str, str] | None = None,
    *,
    timeout_seconds: float = DEFAULT_DISCOVER_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Connect to an external MCP server and return its normalized tool catalog."""
    validated_url = await validate_external_mcp_url(server_url)
    normalized_transport = normalize_transport(transport)
    timeout = max(1.0, min(60.0, float(timeout_seconds)))

    async def _discover() -> list[dict[str, Any]]:
        discovered: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        seen_cursors: set[str] = set()
        cursor: str | None = None

        async with _open_mcp_session(validated_url, normalized_transport, headers, timeout) as session:
            for _ in range(MAX_TOOL_DISCOVERY_PAGES):
                if cursor is None:
                    result = await session.list_tools()
                else:
                    try:
                        from mcp.types import PaginatedRequestParams

                        result = await session.list_tools(params=PaginatedRequestParams(cursor=cursor))
                    except TypeError:
                        result = await session.list_tools(cursor=cursor)

                tools = getattr(result, "tools", None)
                if tools is None and isinstance(result, dict):
                    tools = result.get("tools")
                for tool in tools or []:
                    entry = _extract_tool_entry(tool)
                    if entry is None or entry["name"] in seen_names:
                        continue
                    seen_names.add(entry["name"])
                    discovered.append(entry)
                    if len(discovered) >= MAX_TOOLS_PER_SERVER:
                        return discovered

                next_cursor = getattr(result, "next_cursor", None)
                if next_cursor is None:
                    next_cursor = getattr(result, "nextCursor", None)
                if next_cursor is None and isinstance(result, dict):
                    next_cursor = result.get("next_cursor") or result.get("nextCursor")
                if not next_cursor or str(next_cursor) in seen_cursors:
                    break
                cursor = str(next_cursor)
                seen_cursors.add(cursor)
        return discovered

    return await asyncio.wait_for(_discover(), timeout=timeout)


def _extract_call_tool_text(result: Any) -> tuple[str, bool]:
    """Flatten an MCP CallToolResult into bounded plain text and an `is_error` flag."""
    if isinstance(result, dict):
        is_error = bool(result.get("is_error") or result.get("isError"))
        blocks = result.get("content") or []
        structured = result.get("structured_content")
        if structured is None:
            structured = result.get("structuredContent")
    else:
        is_error = bool(getattr(result, "is_error", False) or getattr(result, "isError", False))
        blocks = getattr(result, "content", None) or []
        structured = getattr(result, "structured_content", None)
        if structured is None:
            structured = getattr(result, "structuredContent", None)

    parts: list[str] = []
    for block in blocks:
        if isinstance(block, str):
            parts.append(block)
            continue
        if isinstance(block, dict):
            btype = str(block.get("type") or "")
            if "text" in block and block["text"] is not None:
                parts.append(str(block["text"]))
            elif btype == "image":
                mime = block.get("mimeType") or block.get("mime_type") or "image/*"
                parts.append(f"[image content omitted: {mime}]")
            elif btype == "audio":
                mime = block.get("mimeType") or block.get("mime_type") or "audio/*"
                parts.append(f"[audio content omitted: {mime}]")
            elif btype == "resource_link":
                parts.append(f"[resource link: {block.get('uri') or block.get('name') or ''}]")
            elif btype == "resource" and isinstance(block.get("resource"), dict):
                res = block["resource"]
                if res.get("text") is not None:
                    parts.append(str(res["text"]))
                else:
                    parts.append(f"[embedded resource: {res.get('uri') or 'blob'}]")
            else:
                parts.append(json.dumps(block, ensure_ascii=False))
            continue

        text = getattr(block, "text", None)
        if text is not None:
            parts.append(str(text))
            continue
        btype = str(getattr(block, "type", "") or "")
        if btype == "image":
            mime = getattr(block, "mime_type", None) or getattr(block, "mimeType", None) or "image/*"
            parts.append(f"[image content omitted: {mime}]")
        elif btype == "audio":
            mime = getattr(block, "mime_type", None) or getattr(block, "mimeType", None) or "audio/*"
            parts.append(f"[audio content omitted: {mime}]")
        elif btype == "resource_link":
            uri = getattr(block, "uri", None) or getattr(block, "name", None) or ""
            parts.append(f"[resource link: {uri}]")
        elif btype == "resource":
            res = getattr(block, "resource", None)
            res_text = getattr(res, "text", None) if res is not None else None
            if res_text is not None:
                parts.append(str(res_text))
            else:
                res_uri = getattr(res, "uri", None) if res is not None else "blob"
                parts.append(f"[embedded resource: {res_uri}]")
        else:
            model_dump = getattr(block, "model_dump", None)
            if callable(model_dump):
                parts.append(json.dumps(model_dump(mode="json"), ensure_ascii=False))
            else:
                parts.append(str(block))

    if structured is not None:
        try:
            structured_text = json.dumps(structured, ensure_ascii=False)
        except TypeError:
            structured_text = str(structured)
        if structured_text and structured_text not in parts:
            parts.append(structured_text)

    combined = "\n".join(part for part in parts if part).strip()
    return combined or "(empty result)", is_error


def _wrap_bounded_untrusted_result(
    *,
    label: str,
    raw_text: str,
    source: str,
    max_chars: int = MAX_MCP_RESULT_CHARS,
) -> tuple[str, bool]:
    """Wrap external tool text in `wrap_untrusted_context` while guaranteeing `len <= max_chars`."""
    empty_wrapper = wrap_untrusted_context(label, "", source=source)
    body_budget = max(256, max_chars - len(empty_wrapper) - 32)
    truncated = len(raw_text) > body_budget
    wrapped = wrap_untrusted_context(label, raw_text, source=source, max_chars=body_budget)

    # `html.escape` inside `wrap_untrusted_context` can expand `<`, `>`, `&`.
    # If expansion pushed total length past `max_chars`, tighten budget cleanly.
    while len(wrapped) > max_chars and body_budget > 64:
        overflow = len(wrapped) - max_chars
        body_budget = max(64, body_budget - max(overflow, 64))
        truncated = True
        wrapped = wrap_untrusted_context(label, raw_text, source=source, max_chars=body_budget)

    if len(wrapped) > max_chars:
        truncated = True
        wrapped = wrapped[:max_chars]
    return wrapped, truncated


async def build_external_mcp_tool_specs(
    db: AsyncSession,
    user_id: int,
    *,
    protocol: str | None = None,
) -> ExternalMcpToolBundle:
    """Build LLM-ready external MCP tool declarations, ToolSpecs, and metadata for one user."""
    result = await db.execute(
        select(ExternalMcpServer)
        .where(
            ExternalMcpServer.user_id == int(user_id),
            ExternalMcpServer.enabled.is_(True),
        )
        .order_by(ExternalMcpServer.id.asc())
    )
    servers = list(result.scalars().all())

    tool_specs: dict[str, ToolSpec] = {}
    metadata: dict[str, dict[str, Any]] = {}

    for server in servers:
        cached_tools = parse_cached_tools(server.cached_tools_json)
        for entry in cached_tools:
            if not is_tool_allowed_by_policy(entry, server.tool_policy):
                continue
            prefixed_name = make_prefixed_tool_name(server.slug, entry["name"])
            if prefixed_name in tool_specs:
                continue
            raw_desc = entry["description"] or f"External MCP tool {entry['name']}"
            description = f"[外部MCP:{server.name}] {raw_desc}"[:500]
            args_model = _make_dynamic_arguments_model(prefixed_name, entry["input_schema"])
            is_read_only = bool(entry["read_only"])
            spec = ToolSpec(
                name=prefixed_name,
                description=description,
                arguments=args_model,
                permission="owner_external_mcp",
                risk_level="read_only" if is_read_only else "bounded_write",
                timeout_seconds=DEFAULT_CALL_TIMEOUT_SECONDS,
                requires_confirmation=False,
                idempotent=is_read_only,
                kind="read",
                label=f"外部 MCP · {server.name}: {entry['name']}",
                result_cap=MAX_MCP_RESULT_CHARS,
                parallel_safe=is_read_only,
            )
            tool_specs[prefixed_name] = spec
            metadata[prefixed_name] = {
                "server_id": int(server.id),
                "server_name": server.name,
                "slug": server.slug,
                "tool_name": entry["name"],
                "prefixed_name": prefixed_name,
                "description": description,
                "input_schema": entry["input_schema"],
                "read_only": is_read_only,
                "tool_policy": server.tool_policy,
                "transport": server.transport,
                "url": server.url,
            }

    effective_protocol = protocol or CHAT_COMPLETIONS
    declarations = [coach_tool_schema(spec, effective_protocol) for spec in tool_specs.values()]
    return ExternalMcpToolBundle(
        declarations=declarations,
        metadata=metadata,
        tool_specs=tool_specs,
    )


async def execute_external_mcp_tool(
    db: AsyncSession,
    user_id: int,
    prefixed_name: str,
    args: dict[str, Any] | None = None,
    *,
    timeout_seconds: float = DEFAULT_CALL_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Execute one owner-scoped external MCP tool with SSRF, policy, and prompt-safety guards."""
    slug, tool_part = parse_prefixed_tool_name(prefixed_name)
    server = await db.scalar(
        select(ExternalMcpServer).where(
            ExternalMcpServer.user_id == int(user_id),
            ExternalMcpServer.slug == slug,
            ExternalMcpServer.enabled.is_(True),
        )
    )
    if server is None:
        raise ExternalMcpNotFoundError("external_mcp_server_not_found")

    cached_tools = parse_cached_tools(server.cached_tools_json)
    matched_entry: dict[str, Any] | None = None
    for entry in cached_tools:
        if make_prefixed_tool_name(server.slug, entry["name"]) == prefixed_name or entry["name"] == tool_part:
            matched_entry = entry
            break

    if matched_entry is None:
        raise ExternalMcpNotFoundError("external_mcp_tool_not_found")

    if not is_tool_allowed_by_policy(matched_entry, server.tool_policy):
        raise ExternalMcpPolicyError("external_mcp_tool_policy_denied")

    validated_url = await validate_external_mcp_url(server.url)
    normalized_transport = normalize_transport(server.transport)
    decrypted_token = decrypt_secret(server.encrypted_auth_token) if server.encrypted_auth_token else ""
    headers = build_auth_headers(server.auth_header_name, server.encrypted_auth_token)
    remote_tool_name = matched_entry["name"]
    call_args = dict(args) if isinstance(args, dict) else {}
    timeout = max(1.0, min(60.0, float(timeout_seconds)))

    async def _call() -> Any:
        async with _open_mcp_session(validated_url, normalized_transport, headers, timeout) as session:
            return await session.call_tool(remote_tool_name, arguments=call_args)

    try:
        call_result = await asyncio.wait_for(_call(), timeout=timeout)
    except asyncio.TimeoutError:
        return {
            "status": "error",
            "error": "external_mcp_timeout",
            "message": f"外部 MCP 工具 {server.name}/{remote_tool_name} 调用超时（>{int(timeout)}s）",
            "server_slug": server.slug,
            "server_name": server.name,
            "tool_name": remote_tool_name,
            "is_error": True,
            "truncated": False,
            "untrusted": True,
            "safety_notice": UNTRUSTED_CONTEXT_POLICY,
        }
    except ExternalMcpValidationError:
        raise
    except Exception as exc:
        safe_err = _sanitize_error_text(exc, secret_to_redact=decrypted_token)
        logger.warning(
            "external_mcp_call_failed user_id=%s server_id=%s tool=%s error=%s",
            user_id,
            server.id,
            remote_tool_name,
            safe_err,
        )
        return {
            "status": "error",
            "error": "external_mcp_call_failed",
            "message": f"外部 MCP 工具调用失败：{safe_err}",
            "server_slug": server.slug,
            "server_name": server.name,
            "tool_name": remote_tool_name,
            "is_error": True,
            "truncated": False,
            "untrusted": True,
            "safety_notice": UNTRUSTED_CONTEXT_POLICY,
        }

    raw_text, is_error = _extract_call_tool_text(call_result)
    source = f"external_mcp:{server.slug}:{remote_tool_name}"
    label = f"外部 MCP 工具返回：{server.name} / {remote_tool_name}"
    wrapped_content, truncated = _wrap_bounded_untrusted_result(
        label=label,
        raw_text=raw_text,
        source=source,
        max_chars=MAX_MCP_RESULT_CHARS,
    )
    return {
        "status": "error" if is_error else "ok",
        "source": source,
        "server_slug": server.slug,
        "server_name": server.name,
        "tool_name": remote_tool_name,
        "is_error": is_error,
        "truncated": truncated,
        "original_chars": len(raw_text),
        "untrusted": True,
        "safety_notice": UNTRUSTED_CONTEXT_POLICY,
        "content": wrapped_content,
    }


def serialize_server(row: ExternalMcpServer) -> dict[str, Any]:
    """Serialize an ExternalMcpServer for API responses without ever leaking tokens."""
    cached_tools = parse_cached_tools(row.cached_tools_json)
    tools_view = [
        {
            "name": item["name"],
            "prefixed_name": make_prefixed_tool_name(row.slug, item["name"]),
            "description": item["description"],
            "input_schema": item["input_schema"],
            "read_only": item["read_only"],
            "allowed": is_tool_allowed_by_policy(item, row.tool_policy),
        }
        for item in cached_tools
    ]
    exposed_count = sum(1 for item in tools_view if item["allowed"])
    return {
        "id": int(row.id),
        "name": row.name,
        "slug": row.slug,
        "transport": row.transport,
        "url": row.url,
        "auth_header_name": row.auth_header_name or "Authorization",
        "has_auth_token": bool((row.encrypted_auth_token or "").strip()),
        "enabled": bool(row.enabled),
        "tool_policy": row.tool_policy,
        "tools": tools_view,
        "tool_count": len(tools_view),
        "exposed_tool_count": exposed_count,
        "last_status": row.last_status,
        "last_error": row.last_error,
        "last_synced_at": to_utc_iso(row.last_synced_at) if row.last_synced_at else None,
        "created_at": to_utc_iso(row.created_at) if row.created_at else None,
        "updated_at": to_utc_iso(row.updated_at) if row.updated_at else None,
    }


async def list_servers(db: AsyncSession, user_id: int) -> list[ExternalMcpServer]:
    result = await db.execute(
        select(ExternalMcpServer)
        .where(ExternalMcpServer.user_id == int(user_id))
        .order_by(ExternalMcpServer.id.asc())
    )
    return list(result.scalars().all())


async def get_server(db: AsyncSession, user_id: int, server_id: int) -> ExternalMcpServer | None:
    return await db.scalar(
        select(ExternalMcpServer).where(
            ExternalMcpServer.user_id == int(user_id),
            ExternalMcpServer.id == int(server_id),
        )
    )


async def create_server(
    db: AsyncSession,
    user_id: int,
    *,
    name: str,
    url: str,
    slug: str | None = None,
    transport: str = "streamable_http",
    auth_header_name: str | None = "Authorization",
    auth_token: str | None = None,
    enabled: bool = True,
    tool_policy: str = "read_only",
    test_on_create: bool = True,
    timeout_seconds: float = DEFAULT_DISCOVER_TIMEOUT_SECONDS,
) -> ExternalMcpServer:
    cleaned_name = str(name or "").strip()
    if not cleaned_name:
        raise ExternalMcpValidationError("MCP 服务名称不能为空")
    if len(cleaned_name) > 80:
        raise ExternalMcpValidationError("MCP 服务名称长度不能超过 80 字符")

    normalized_slug = normalize_mcp_slug(slug, fallback_name=cleaned_name)
    normalized_transport = normalize_transport(transport)
    normalized_policy = normalize_tool_policy(tool_policy)
    normalized_header = normalize_auth_header_name(auth_header_name)
    validated_url = await validate_external_mcp_url(url)
    cleaned_token = _validate_auth_token_input(auth_token)
    encrypted_token = encrypt_secret(cleaned_token) if cleaned_token else None

    existing = await db.scalar(
        select(ExternalMcpServer.id).where(
            ExternalMcpServer.user_id == int(user_id),
            ExternalMcpServer.slug == normalized_slug,
        )
    )
    if existing is not None:
        raise ExternalMcpConflictError(f"已存在相同标识的外部 MCP 服务：{normalized_slug}")

    now = utc_now_db()
    row = ExternalMcpServer(
        user_id=int(user_id),
        name=cleaned_name,
        slug=normalized_slug,
        transport=normalized_transport,
        url=validated_url,
        auth_header_name=normalized_header,
        encrypted_auth_token=encrypted_token,
        enabled=bool(enabled),
        tool_policy=normalized_policy,
        cached_tools_json=None,
        last_status="untested",
        last_error=None,
        last_synced_at=None,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ExternalMcpConflictError(f"已存在相同标识的外部 MCP 服务：{normalized_slug}") from exc
    await db.refresh(row)

    if test_on_create:
        try:
            row = await sync_server_tools(
                db,
                int(user_id),
                int(row.id),
                timeout_seconds=timeout_seconds,
            )
        except ExternalMcpValidationError:
            raise
        except Exception as exc:
            # Never fail creation on transient remote discovery failures.
            row.last_status = "error"
            row.last_error = _sanitize_error_text(exc, secret_to_redact=cleaned_token)
            row.last_synced_at = utc_now_db()
            row.updated_at = utc_now_db()
            await db.commit()
            await db.refresh(row)

    return row


async def update_server(
    db: AsyncSession,
    user_id: int,
    server_id: int,
    *,
    name: str | None = None,
    slug: str | None = None,
    transport: str | None = None,
    url: str | None = None,
    auth_header_name: str | None = None,
    auth_token: str | None = None,
    clear_auth_token: bool = False,
    enabled: bool | None = None,
    tool_policy: str | None = None,
) -> ExternalMcpServer:
    row = await get_server(db, int(user_id), int(server_id))
    if row is None:
        raise ExternalMcpNotFoundError("外部 MCP 服务不存在")

    connection_changed = False
    origin_changed = False

    if name is not None:
        cleaned_name = str(name).strip()
        if not cleaned_name:
            raise ExternalMcpValidationError("MCP 服务名称不能为空")
        if len(cleaned_name) > 80:
            raise ExternalMcpValidationError("MCP 服务名称长度不能超过 80 字符")
        row.name = cleaned_name

    if slug is not None:
        normalized_slug = normalize_mcp_slug(slug)
        if normalized_slug != row.slug:
            conflict = await db.scalar(
                select(ExternalMcpServer.id).where(
                    ExternalMcpServer.user_id == int(user_id),
                    ExternalMcpServer.slug == normalized_slug,
                    ExternalMcpServer.id != row.id,
                )
            )
            if conflict is not None:
                raise ExternalMcpConflictError(f"已存在相同标识的外部 MCP 服务：{normalized_slug}")
            row.slug = normalized_slug

    if transport is not None:
        normalized_transport = normalize_transport(transport)
        if normalized_transport != row.transport:
            row.transport = normalized_transport
            connection_changed = True

    if url is not None:
        validated_url = await validate_external_mcp_url(url)
        if validated_url != row.url:
            origin_changed = _url_origin(validated_url) != _url_origin(row.url)
            row.url = validated_url
            connection_changed = True

    if auth_header_name is not None:
        row.auth_header_name = normalize_auth_header_name(auth_header_name)

    if clear_auth_token:
        row.encrypted_auth_token = None
    elif auth_token is not None:
        cleaned_token = _validate_auth_token_input(auth_token)
        row.encrypted_auth_token = encrypt_secret(cleaned_token) if cleaned_token else None
    elif origin_changed and row.encrypted_auth_token:
        # Prevent leaking a previously stored token to a different host after URL edit.
        row.encrypted_auth_token = None

    if enabled is not None:
        row.enabled = bool(enabled)

    if tool_policy is not None:
        row.tool_policy = normalize_tool_policy(tool_policy)

    if connection_changed:
        row.last_status = "untested"
        row.last_error = None

    row.updated_at = utc_now_db()
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ExternalMcpConflictError(f"已存在相同标识的外部 MCP 服务：{row.slug}") from exc
    await db.refresh(row)
    return row


async def delete_server(db: AsyncSession, user_id: int, server_id: int) -> bool:
    row = await get_server(db, int(user_id), int(server_id))
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    return True


async def sync_server_tools(
    db: AsyncSession,
    user_id: int,
    server_id: int,
    *,
    timeout_seconds: float = DEFAULT_DISCOVER_TIMEOUT_SECONDS,
) -> ExternalMcpServer:
    """Re-discover remote tools and persist updated status and cached tool catalog."""
    row = await get_server(db, int(user_id), int(server_id))
    if row is None:
        raise ExternalMcpNotFoundError("外部 MCP 服务不存在")

    decrypted_token = decrypt_secret(row.encrypted_auth_token) if row.encrypted_auth_token else ""

    try:
        validated_url = await validate_external_mcp_url(row.url)
    except ExternalMcpValidationError as exc:
        now = utc_now_db()
        row.last_status = "error"
        row.last_error = _sanitize_error_text(exc, secret_to_redact=decrypted_token)
        row.last_synced_at = now
        row.updated_at = now
        await db.commit()
        await db.refresh(row)
        raise

    headers = build_auth_headers(row.auth_header_name, row.encrypted_auth_token)
    now = utc_now_db()
    try:
        tools = await discover_external_mcp_tools(
            validated_url,
            row.transport,
            headers,
            timeout_seconds=timeout_seconds,
        )
    except ExternalMcpValidationError as exc:
        row.last_status = "error"
        row.last_error = _sanitize_error_text(exc, secret_to_redact=decrypted_token)
        row.last_synced_at = now
        row.updated_at = now
        await db.commit()
        await db.refresh(row)
        raise
    except Exception as exc:
        row.last_status = "error"
        row.last_error = _sanitize_error_text(exc, secret_to_redact=decrypted_token)
        row.last_synced_at = now
        row.updated_at = now
        await db.commit()
        await db.refresh(row)
        return row

    row.cached_tools_json = json.dumps(tools, ensure_ascii=False)
    row.last_status = "ok"
    row.last_error = None
    row.last_synced_at = now
    row.updated_at = now
    await db.commit()
    await db.refresh(row)
    return row
