"""Provider-independent contracts for the Kernel's owner-scoped read tools."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchArguments(ToolArguments):
    query: str = Field(default="", max_length=2000)
    limit: int = Field(default=5, ge=1, le=10)


class ListArguments(ToolArguments):
    limit: int = Field(default=5, ge=1, le=10)


class NameArguments(ToolArguments):
    name: str = Field(min_length=1, max_length=200)


class AssociationArguments(ToolArguments):
    text: str = Field(min_length=1, max_length=4000)
    limit: int = Field(default=5, ge=1, le=10)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    arguments: type[ToolArguments]
    permission: str = "owner_read"
    risk_level: Literal["read_only"] = "read_only"
    timeout_seconds: float = 20
    requires_confirmation: bool = False
    version: int = 1
    idempotent: bool = True
    retry_policy: str = "no_automatic_retry"

    def to_dict(self):
        return {"name": self.name, "description": self.description, "version": self.version,
            "input_schema": self.arguments.model_json_schema(),
            "output_schema": {"type": "object", "additionalProperties": True},
            "permission": self.permission, "risk_level": self.risk_level,
            "timeout": self.timeout_seconds, "requires_confirmation": self.requires_confirmation,
            "idempotent": self.idempotent, "retry_policy": self.retry_policy}

    def validate(self, args, *, user_id):
        if not isinstance(user_id, int) or user_id <= 0:
            raise ValueError("owner_required")
        return self.arguments.model_validate(args).model_dump()


TOOL_REGISTRY = {spec.name: spec for spec in [
    ToolSpec("search_notes", "按关键词检索我的笔记", SearchArguments),
    ToolSpec("search_materials", "按关键词检索我的学习资料", SearchArguments),
    ToolSpec("search_wrong_questions", "按关键词检索我的错题", SearchArguments),
    ToolSpec("search_memories", "检索关于我的已确认长期记忆", SearchArguments),
    ToolSpec("search_concepts", "检索知识图谱中的概念及关系", SearchArguments),
    ToolSpec("search_learner_state", "检索概念掌握度、置信度和遗忘风险", SearchArguments),
    ToolSpec("get_profile", "获取实际学习记录与缺失说明，不推断人格或效率", ToolArguments),
    ToolSpec("get_today_tasks", "获取我今天的任务", ListArguments),
    ToolSpec("get_recent_feedback", "获取我最近对建议的反馈", ListArguments),
    ToolSpec("concept_neighborhood", "查询某个知识点的图谱邻域", NameArguments),
    ToolSpec("find_associations", "对一段内容做旧知识联想", AssociationArguments),
    ToolSpec("context_retrieve", "检索资料、笔记、记忆及带条件的阶段性行为假设", SearchArguments),
]}
