"""Portable teaching-pack payloads.

The wire format is deliberately limited to curriculum text and prompt-only
skills.  Unknown fields are rejected so internal or sensitive fields cannot be
smuggled through an import.
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import Literal

TEACHING_PACK_FORMAT = "maieutor.teaching_pack.v1"


class TeachingPackSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=1, max_length=32, pattern=r"^[a-z0-9-]+$")
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    instructions: str = Field(min_length=1, max_length=4000)
    enabled: bool = True

    @field_validator("name", "instructions")
    @classmethod
    def require_non_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空白文本")
        return value


class TeachingPack(BaseModel):
    """Import schema; exports contain the same public fields."""

    model_config = ConfigDict(extra="forbid")

    format: Literal[TEACHING_PACK_FORMAT]
    exported_at: datetime | None = None
    title: str = Field(min_length=1, max_length=200)
    roadmap_outline: str | None = Field(default=None, max_length=20000)
    skills: list[TeachingPackSkill] = Field(default_factory=list, max_length=30)

    @field_validator("title")
    @classmethod
    def require_non_blank_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("标题不能为空白文本")
        return value
