"""Bounded, strict argument schemas for learning imports exposed over MCP."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


def _text(max_length: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)]


class AnkiImportItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    front: _text(1500) = Field(description="The exact front/question to review.")
    back: _text(6000) = Field(description="The factual answer/explanation.")
    tags: Annotated[str, StringConstraints(max_length=255)] | None = None
    note: Annotated[str, StringConstraints(max_length=4000)] | None = None


AnkiImportBatch = Annotated[list[AnkiImportItem], Field(min_length=1, max_length=50)]


class WrongQuestionImportItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: _text(3000) = Field(description="A question the user actually got wrong, not a hypothetical example.")
    user_answer: _text(3000) = Field(description="What the user actually answered incorrectly; never invent a mistake.")
    answer: _text(6000) = Field(description="Verified correct answer.")
    explanation: Annotated[str, StringConstraints(max_length=6000)] | None = None
    misconception: Annotated[str, StringConstraints(max_length=2000)] | None = Field(
        default=None, description="Observed misunderstanding or reason for this wrong answer."
    )
    knowledge_point: _text(200) | None = Field(
        default=None, description="Concept to link to the learner's mastery/evidence graph."
    )
    chapter_id: Annotated[int, Field(strict=True, ge=1)] | None = None
    question_type: Literal["short_answer", "choice", "fill_blank", "essay"] = "short_answer"
    difficulty: Annotated[int, Field(strict=True, ge=1, le=5)] = 2


WrongQuestionImportBatch = Annotated[list[WrongQuestionImportItem], Field(min_length=1, max_length=30)]
