"""Model/protocol-aware generation parameters and one-shot 400 fallback."""
from __future__ import annotations

import logging
import re
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, TypeVar

from app.ai.protocols import CHAT_COMPLETIONS, RESPONSES, MESSAGES, GEMINI_GENERATE_CONTENT
from app.utils.ai_errors import classify_ai_failure

logger = logging.getLogger(__name__)
T = TypeVar("T")
_UNSUPPORTED: OrderedDict[tuple[str, str, str], dict[str, str]] = OrderedDict()
_CACHE_LIMIT = 1024
_PARAMETERS = ("max_completion_tokens", "max_output_tokens", "max_tokens", "temperature", "top_p", "top_k", "store", "include")
_MARKERS = ("unsupported", "not supported", "does not support", "not allowed", "invalid parameter", "unknown parameter", "unrecognized", "unexpected", "not permitted", "cannot be used")


def _model_id(model: str) -> str:
    return (model or "").strip().lower()


def is_openai_reasoning_model(model: str) -> bool:
    """Recognize token boundaries; never treat gpt-4o as o4."""
    return bool(re.search(r"(?<![a-z0-9])(?:o[134]|gpt[-_]5)(?=$|[.\-_\[\s])", _model_id(model)))


def is_modern_claude_model(model: str) -> bool:
    name = _model_id(model)
    if re.search(r"(?<![a-z0-9])(?:claude[-_./])?(?:fable|mythos)(?=$|[.\-_\[\s\d])", name):
        return True
    match = re.search(
        r"(?<![a-z0-9])(?:claude[-_./])?(?:opus|sonnet|haiku)[-_./](\d{1,2})(?!\d)"
        r"(?:[.-](\d{1,2})(?!\d))?", name,
    )
    if not match:
        return False
    return (int(match.group(1)), int(match.group(2) or 0)) >= (4, 7)


def is_modern_gemini_model(model: str) -> bool:
    match = re.search(r"(?<![a-z0-9])gemini[-_](\d+)(?=$|[.\-_\[\s])", _model_id(model))
    return bool(match and int(match.group(1)) >= 3)


def omit_sampling_parameters(model: str) -> bool:
    return is_openai_reasoning_model(model) or is_modern_claude_model(model) or is_modern_gemini_model(model)


def is_thinking_model(model: str) -> bool:
    name = _model_id(model)
    return (omit_sampling_parameters(model)
            or bool(re.search(r"(?<![a-z0-9])deepseek[-_](?:reasoner|v4(?:[.\-_]|$))", name))
            or bool(re.search(r"(?<![a-z0-9])thinking(?=$|[.\-_\[\s])", name)))


def default_output_tokens(model: str, configured: int | None) -> int:
    return configured if configured is not None and configured > 0 else (16000 if is_thinking_model(model) else 4096)


def _cache_key(protocol: str, model: str, base_url: str) -> tuple[str, str, str]:
    return (protocol, (base_url or "").strip().lower().rstrip("/"), _model_id(model))


def request_parameters(
    protocol: str, model: str, temperature: float | None,
    output_tokens: int | None, *, base_url: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the final generation kwargs, reusable by tool calls."""
    output_fields = {
        CHAT_COMPLETIONS: "max_completion_tokens" if is_openai_reasoning_model(model) else "max_tokens",
        RESPONSES: "max_output_tokens",
        MESSAGES: "max_tokens",
        GEMINI_GENERATE_CONTENT: "max_output_tokens",
    }
    if protocol not in output_fields:
        raise ValueError(f"Unsupported AI protocol: {protocol}")
    params: dict[str, Any] = dict(extra or {})
    if output_tokens is not None:
        params[output_fields[protocol]] = output_tokens
    if temperature is not None:
        params["temperature"] = temperature
    if omit_sampling_parameters(model):
        params.pop("temperature", None)
    if is_modern_claude_model(model) or is_modern_gemini_model(model):
        params.pop("top_p", None)
        params.pop("top_k", None)
    for field, action in _UNSUPPORTED.get(_cache_key(protocol, model, base_url), {}).items():
        value = params.pop(field, None)
        if action in ("max_completion_tokens", "max_tokens") and value is not None:
            params[action] = value
    return params


def _error_text(exc: Exception) -> str:
    try:
        response = getattr(exc, "response", None)
        if response is not None:
            try:
                data = response.json()
                if isinstance(data, dict):
                    detail = data.get("error") or data.get("detail") or data
                    if isinstance(detail, dict):
                        return " ".join(str(x) for x in (detail.get("message"), detail.get("param"), detail.get("code")) if x is not None)
                    if isinstance(detail, str):
                        return detail
            except Exception:
                pass
        return str(exc)
    except Exception:
        return ""


def _unsupported_parameter(exc: Exception, params: dict[str, Any]) -> str | None:
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if status != 400:
        return None
    error = _error_text(exc).lower()
    if not any(marker in error for marker in _MARKERS):
        return None
    for field in _PARAMETERS:
        if field in params and re.search(r"(?<![a-z_])" + re.escape(field) + r"(?![a-z_])", error):
            return field
    return None


def _learn_and_adjust(
    exc: Exception, protocol: str, model: str, base_url: str,
    params: dict[str, Any],
) -> dict[str, Any] | None:
    # A numeric output ceiling returned by the vendor is stronger than the
    # client's configured upper bound; reduce it and reissue only once.
    from app.ai.model_capability_store import classify_capability_error
    observation = classify_capability_error(exc)
    if 'max_output' in observation:
        corrected = dict(params)
        for output_field in ('max_output_tokens', 'max_completion_tokens', 'max_tokens'):
            if output_field in corrected and corrected[output_field] > observation['max_output']:
                corrected[output_field] = observation['max_output']
                return corrected
    field = _unsupported_parameter(exc, params)
    if not field:
        return None
    action = (
        "max_completion_tokens" if field == "max_tokens" and protocol == CHAT_COMPLETIONS
        else "max_tokens" if field == "max_completion_tokens" and protocol == CHAT_COMPLETIONS
        else "drop"
    )
    corrected = dict(params)
    value = corrected.pop(field)
    if action != "drop":
        corrected[action] = value
    if corrected == params:
        return None
    key = _cache_key(protocol, model, base_url)
    learned = _UNSUPPORTED.setdefault(key, {})
    learned[field] = action
    _UNSUPPORTED.move_to_end(key)
    if len(_UNSUPPORTED) > _CACHE_LIMIT:
        _UNSUPPORTED.popitem(last=False)
    # Do not log raw upstream error bodies or Base URLs (they may contain credentials).
    logger.warning("AI parameter 400 fallback model=%s protocol=%s field=%s action=%s", model, protocol, field, action)
    return corrected


async def request_with_parameter_retry(
    protocol: str, model: str, base_url: str, temperature: float | None,
    output_tokens: int | None, call: Callable[[dict[str, Any]], Awaitable[T]],
    *, on_error: Callable[[Exception, dict[str, Any]], Awaitable[None]] | None = None,
) -> T:
    params = request_parameters(protocol, model, temperature, output_tokens, base_url=base_url)
    try:
        return await call(params)
    except Exception as exc:
        if on_error is not None:
            try:
                await on_error(exc, params)
            except Exception:
                logger.exception('Failed to persist upstream model capability error')
        failure = classify_ai_failure(exc)
        if failure.configuration or failure.retryable:
            raise
        corrected = _learn_and_adjust(exc, protocol, model, base_url, params)
        if corrected is None:
            raise
    return await call(corrected)


async def stream_with_parameter_retry(
    protocol: str, model: str, base_url: str, temperature: float | None,
    output_tokens: int | None, stream: Callable[[dict[str, Any]], AsyncIterator[T]],
    *, on_error: Callable[[Exception, dict[str, Any]], Awaitable[None]] | None = None,
) -> AsyncIterator[T]:
    """Retry once only if the failed attempt emitted NO stream events."""
    params = request_parameters(protocol, model, temperature, output_tokens, base_url=base_url)
    attempted = False
    while True:
        emitted = False
        try:
            async for event in stream(params):
                emitted = True
                yield event
            return
        except Exception as exc:
            if on_error is not None:
                try:
                    await on_error(exc, params)
                except Exception:
                    logger.exception('Failed to persist upstream model capability error')
            if emitted or attempted:
                raise
            corrected = _learn_and_adjust(exc, protocol, model, base_url, params)
            if corrected is None:
                raise
            params = corrected
            attempted = True


def seed_parameter_compatibility(protocol: str, model: str, base_url: str,
                                 unsupported: list[str]) -> None:
    """Restore persistent parameter rejections when constructing a provider."""
    key = _cache_key(protocol, model, base_url)
    learned = _UNSUPPORTED.setdefault(key, {})
    for field in unsupported:
        if field not in _PARAMETERS:
            continue
        learned[field] = (
            'max_completion_tokens' if field == 'max_tokens' and protocol == CHAT_COMPLETIONS
            else 'max_tokens' if field == 'max_completion_tokens' and protocol == CHAT_COMPLETIONS
            else 'drop'
        )
    _UNSUPPORTED.move_to_end(key)
    if len(_UNSUPPORTED) > _CACHE_LIMIT:
        _UNSUPPORTED.popitem(last=False)
