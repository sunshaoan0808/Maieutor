"""AI API protocol definitions and legacy compatibility helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

CHAT_COMPLETIONS = "chat_completions"
RESPONSES = "responses"
MESSAGES = "messages"
GEMINI_GENERATE_CONTENT = "gemini_generate_content"

def gemini_api_root(base_url: str | None) -> str:
    """Return the collection root used by both model discovery and generation."""
    parsed = urlsplit(base_url or "https://generativelanguage.googleapis.com")
    path = (parsed.path.rstrip("/") or "/v1beta").removesuffix("/models")
    return parsed._replace(path=path).geturl()


SUPPORTED_API_PROTOCOLS = {
    CHAT_COMPLETIONS,
    RESPONSES,
    MESSAGES,
    GEMINI_GENERATE_CONTENT,
}

_PROTOCOL_ALIASES = {
    "openai": CHAT_COMPLETIONS,
    "chat": CHAT_COMPLETIONS,
    "completion": CHAT_COMPLETIONS,
    "completions": CHAT_COMPLETIONS,
    "chat_completion": CHAT_COMPLETIONS,
    "chat_completions": CHAT_COMPLETIONS,
    "response": RESPONSES,
    "responses": RESPONSES,
    "anthropic": MESSAGES,
    "claude": MESSAGES,
    "message": MESSAGES,
    "messages": MESSAGES,
    "gemini": GEMINI_GENERATE_CONTENT,
    "generate_content": GEMINI_GENERATE_CONTENT,
    "gemini_generate_content": GEMINI_GENERATE_CONTENT,
    "deepseek": CHAT_COMPLETIONS,
    "qwen": CHAT_COMPLETIONS,
}


@dataclass(frozen=True)
class ProtocolCapabilities:
    chat: bool = True
    streaming: bool = True
    tool_calling: bool = False
    structured_output: bool = False
    native_web_search: bool = False

    def as_dict(self) -> dict[str, bool]:
        return {
            "chat": self.chat,
            "streaming": self.streaming,
            "tool_calling": self.tool_calling,
            "structured_output": self.structured_output,
            "native_web_search": self.native_web_search,
        }


_PROTOCOL_CAPABILITIES = {
    CHAT_COMPLETIONS: ProtocolCapabilities(tool_calling=True),
    RESPONSES: ProtocolCapabilities(
        tool_calling=True,
        native_web_search=True,
    ),
    MESSAGES: ProtocolCapabilities(tool_calling=True),
    GEMINI_GENERATE_CONTENT: ProtocolCapabilities(tool_calling=True),
}


def normalize_api_protocol(
    value: Optional[str],
    *,
    provider_name: str = "",
    base_url: str = "",
    model: str = "",
) -> str:
    """Normalize an explicit protocol or infer a safe legacy default.

    Legacy inference deliberately prefers Chat Completions for OpenAI-compatible
    relays. A provider should only use Responses when it is explicitly selected.
    """
    raw = (value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if raw:
        normalized = _PROTOCOL_ALIASES.get(raw, raw)
        if normalized in SUPPORTED_API_PROTOCOLS:
            return normalized

    name = (provider_name or "").strip().lower()
    base = (base_url or "").strip().lower()
    model_name = (model or "").strip().lower()

    if name == "claude" or name.startswith(("claude-", "anthropic-")):
        return MESSAGES
    if name == "gemini" or name.startswith("gemini-"):
        return GEMINI_GENERATE_CONTENT
    if "/v1/messages" in base:
        return MESSAGES
    if "/v1beta/models" in base or "generativelanguage.googleapis.com" in base:
        return GEMINI_GENERATE_CONTENT
    if "claude" in model_name:
        return MESSAGES
    if "gemini" in model_name:
        return GEMINI_GENERATE_CONTENT

    return CHAT_COMPLETIONS


def protocol_capabilities(api_protocol: Optional[str]) -> ProtocolCapabilities:
    protocol = normalize_api_protocol(api_protocol)
    return _PROTOCOL_CAPABILITIES[protocol]
