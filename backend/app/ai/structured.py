"""Decode model candidates only. Domain code owns evidence checks and writes."""
from __future__ import annotations

import json
import math
import re
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from inspect import isawaitable
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError


Model = TypeVar("Model", bound=BaseModel)
_THOUGHT = re.compile(r"<(think|thinking|analysis|reasoning)>(.*?)</\1>\s*", re.I | re.S)
_THOUGHT_TAG = re.compile(r"</?(?:think|thinking|analysis|reasoning)>", re.I)
# Adapters can suppress hidden SDK/parameter retries on the text path without
# changing the provider's public chat signature or mutating shared clients.
structured_call_active = ContextVar("structured_call_active", default=False)


class InvalidCandidate(ValueError):
    """A generated candidate did not match the requested JSON format."""


class IncompleteResponse(ValueError):
    """No usable candidate: refusal, missing output or provider truncation."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InvalidCandidate("duplicate JSON key")
    return result


def _finite_number(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise InvalidCandidate("non-finite JSON number")
    return value


def parse_structured_json(raw: str) -> dict[str, Any] | list[Any]:
    """Accept exactly one object/array, optionally wrapped in closed model markup.

    Never search prose for braces or substitute inside strings (e.g. quotes).
    An explicit {} or [] is data; its meaning belongs to the caller's schema.
    """
    if not isinstance(raw, str):
        raise IncompleteResponse("expected JSON text")
    text = raw.strip()
    start = 0
    while match := _THOUGHT.match(text, start):
        if _THOUGHT_TAG.search(match[2]):
            raise InvalidCandidate("ambiguous reasoning prefix")
        start = match.end()
    text = text[start:]
    if len(text) >= 6 and text[:3] in ("```", "~~~") and text.endswith(text[:3]):
        text = text[3:-3].strip()
        if text[:4].casefold() == "json":
            text = text[4:].lstrip()
    if not text:
        raise IncompleteResponse("empty model response")
    try:
        value = json.loads(text, object_pairs_hook=_unique_object,
                           parse_constant=_finite_number, parse_float=_finite_number)
    except RecursionError as exc:
        raise InvalidCandidate("JSON nesting too deep") from exc
    if not isinstance(value, (dict, list)):
        raise InvalidCandidate("expected a JSON object or array")
    # JSON decoder recursion limits vary across Python versions and test runners.
    # Use a stable domain bound before nested data reaches validators or storage.
    pending = [(value, 1)]
    while pending:
        current, depth = pending.pop()
        if depth > 64:
            raise InvalidCandidate("JSON nesting too deep")
        children = current.values() if isinstance(current, dict) else current
        pending.extend((child, depth + 1) for child in children if isinstance(child, (list, dict)))
    return value


def ensure_complete_response(provider: Any) -> None:
    if getattr(provider, "last_response_truncated", False) is True:
        raise IncompleteResponse("truncated model response")
    if getattr(provider, "last_response_refused", False) is True:
        raise IncompleteResponse("refused model response")


_FEATURE = (
    r"(?<![a-z0-9_.])(?:response_format(?:\.type)?|json[ _-]schema|structured outputs?|结构化输出)"
    r"(?![a-z0-9_]|\.[a-z])"
)
_UNSUPPORTED = re.compile(
    rf"(?:unsupported|unknown|unrecognized|不支持|not support|doesn't support)"
    rf"(?: (?:request )?(?:argument|parameter|field|option|type)s?)?[\s:'\"`=]*{_FEATURE}"
    rf"|{_FEATURE}['\"` :]*(?:is |are )?(?:unsupported|not supported|不支持)\b",
    re.I,
)
_SCHEMA_ERROR = re.compile(
    r"invalid (?:json )?schema|(?:unsupported|unknown|unrecognized) (?:keyword|property|value|constraint)"
    r"|schema (?:keyword|property|constraint)|additionalproperties"
)


def _structured_unsupported(exc: Exception) -> bool:
    from app.ai.capability_errors import error_message, error_records
    from app.utils.ai_errors import classify_ai_failure

    failure = classify_ai_failure(exc)
    if failure.configuration or failure.retryable or failure.upstream_status not in (None, 400, 422):
        return False
    if isinstance(exc, NotImplementedError):
        return True
    if isinstance(exc, (AttributeError, TypeError, IncompleteResponse)):
        return False
    records = error_records(exc) if failure.upstream_status else [{"message": str(exc)}]
    for detail in records:
        param = detail.get("param")
        if param and param not in ("response_format", "response_format.type", "json_schema"):
            continue
        message = error_message(detail)
        if _SCHEMA_ERROR.search(message):
            continue
        if param and detail.get("code") in ("unsupported_parameter", "unknown_parameter"):
            return True
        if _UNSUPPORTED.search(message):
            return True
    return False


async def _call_once(provider: Any, method: str, invoke: Callable[..., Awaitable[Any]] | None,
                     kwargs: dict[str, Any]) -> Any:
    token = structured_call_active.set(True)
    try:
        if invoke is not None:
            result = await invoke(method, **kwargs)
        else:
            result = await getattr(provider, method)(**kwargs)
        ensure_complete_response(provider)
        return result
    finally:
        structured_call_active.reset(token)


async def structured_text_call(provider: Any, *, messages: list[dict[str, Any]],
                               system_prompt: str | None, temperature: float,
                               reasoning_effort: str | None = None) -> str:
    """One text request for callers with an existing budget and domain validator."""
    kwargs: dict[str, Any] = {
        "messages": messages, "system_prompt": system_prompt, "temperature": temperature,
    }
    if reasoning_effort is not None:
        import inspect
        try:
            sig = inspect.signature(getattr(provider, "chat"))
            if "reasoning_effort" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                kwargs["reasoning_effort"] = reasoning_effort
        except (TypeError, ValueError):
            pass
    return await _call_once(provider, "chat", None, kwargs)


async def structured_request(
    provider: Any, *, messages: list[dict[str, Any]], response_model: type[Model],
    system_prompt: str | None = None, temperature: float = 0.1, max_attempts: int = 1,
    invoke: Callable[..., Awaitable[Any]] | None = None, allow_repair: bool = False,
) -> Model:
    """Bound provider calls, including rejected native requests.

    Use this lower-level entry for metered/evidence-bound actions: ``invoke``
    wraps *each* provider method, and fallback alone never enables regeneration.
    The caller supplies its domain's JSON instructions for the text path.
    """
    if type(max_attempts) is not int or max_attempts < 1:
        raise ValueError("max_attempts must be a positive integer")
    supports = getattr(provider, "supports_structured_output", None)
    if callable(supports):
        supports = supports()
        if isawaitable(supports):
            supports = await supports
    native = callable(getattr(provider, "chat_structured", None)) and (supports is None or supports is True)
    repaired = False
    remaining = max_attempts
    while True:
        remaining -= 1
        method = "chat_structured" if native else "chat"
        kwargs: dict[str, Any] = {"messages": list(messages), "system_prompt": system_prompt, "temperature": temperature}
        if native:
            kwargs["response_model"] = response_model
        elif not system_prompt:
            schema = json.dumps(response_model.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
            kwargs["system_prompt"] = f"只输出一个符合以下 JSON Schema 的完整结果，不要附加说明：{schema}"
        received = False
        try:
            raw = await _call_once(provider, method, invoke, kwargs)
            received = True
            if isinstance(raw, str):
                raw = parse_structured_json(raw)
            if not isinstance(raw, (dict, list, response_model)):
                raise IncompleteResponse("missing structured model response")
            return response_model.model_validate(raw)
        except (InvalidCandidate, ValidationError, json.JSONDecodeError):
            ensure_complete_response(provider)
            # On the text path only validation of the returned candidate counts;
            # failure to decode the provider's HTTP envelope is not repairable.
            if not (received or native) or not allow_repair or repaired or not remaining:
                raise
            repaired = True
            # Never echo the invalid response, validator input or exception text.
            messages = [*messages, {"role": "user", "content": (
                "上次输出格式未通过校验。只修正 JSON 格式并返回一个完整结果，保留原始证据、编号和关联，不补造内容。"
            )}]
        except Exception as exc:
            if received or not native or repaired or not remaining or not _structured_unsupported(exc):
                raise
            native = False


async def structured_llm_call(
    provider: Any, *, messages: list[dict[str, Any]], response_model: type[Model],
    system_prompt: str | None = None, temperature: float = 0.1, max_attempts: int = 1,
) -> Model:
    """Return a Pydantic candidate, preferring the provider's native schema mode.

    ``max_attempts`` counts provider calls, including explicit schema rejection
    and at most one format correction. Supply JSON instructions in the prompt;
    without a system prompt the text path supplies the model's schema. Use
    ``structured_request`` for actions that must never regenerate a candidate.
    """
    return await structured_request(
        provider, messages=messages, response_model=response_model, system_prompt=system_prompt,
        temperature=temperature, max_attempts=max_attempts, allow_repair=True,
    )
