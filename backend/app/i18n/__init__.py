"""Locale-aware user-facing wording for web requests and background jobs."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Literal

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User

Locale = Literal["zh-CN", "en-US"]
logger = logging.getLogger(__name__)
_TRANSLATIONS = json.loads((Path(__file__).with_name("en-US.json")).read_text(encoding="utf-8"))


def normalize_locale(value: str | None) -> Locale:
    return "en-US" if value == "en-US" else "zh-CN"


def request_locale(request: Request | None) -> Locale:
    """Browser request headers select the language; never trust arbitrary values."""
    if request is None:
        return "zh-CN"
    return normalize_locale(request.headers.get("X-Mnemox-Locale"))


async def user_locale(db: AsyncSession, user_id: int) -> Locale:
    """Background jobs use persisted user preference rather than browser headers."""
    result = await db.scalar(select(User.locale).where(User.id == user_id))
    return normalize_locale(result)


def t(source: str, locale: str = "zh-CN", **params: Any) -> str:
    """Translate a Chinese source string and interpolate explicit named values."""
    if normalize_locale(locale) == "en-US":
        translated = _TRANSLATIONS.get(source)
        if not isinstance(translated, str):
            logger.debug("missing backend translation: %s", source)
            translated = source
    else:
        translated = source
    try:
        return translated.format_map(params) if params else translated
    except (KeyError, ValueError, IndexError):
        logger.debug("invalid backend translation placeholders: %s", source)
        return translated


def language_instruction(locale: str) -> str:
    if normalize_locale(locale) == "en-US":
        return "Respond in English unless the user explicitly asks for another language."
    return "请使用简体中文回复，除非用户明确要求使用其他语言。"
