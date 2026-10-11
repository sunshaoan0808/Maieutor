"""Strict MCP contracts; payload bytes bound snapshots, the turn cap only bounds merge cost."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

SourceType = Literal["material", "note", "memory", "concept", "learner_state"]
Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
MessageText = Annotated[str, StringConstraints(min_length=1, max_length=100000)]
TopK = Annotated[int, Field(strict=True, ge=1, le=20)]
Sources = Annotated[list[SourceType], Field(min_length=1, max_length=5)]


class CompleteTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: MessageText
    assistant: MessageText


# MCP_MAX_REQUEST_BYTES bounds the payload; 1000 turns is far beyond what a model can emit in one call.
ConversationTurns = Annotated[list[CompleteTurn], Field(min_length=1, max_length=1000)]

# Item and list sizes here are only sanity bounds: a slightly long answer must not block the turn sync.
# The real per-field caps live in external_chat_checkpoint_service, which truncates or drops and reports back.
_Line = Annotated[str, StringConstraints(max_length=2000)]
_Lines = Annotated[list[_Line], Field(max_length=20)]


class MemoryCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    memory_key: Annotated[str, StringConstraints(min_length=1, max_length=200)] = Field(
        description="Short snake_case English key, stable across checkpoints for the same fact, e.g. weak_topic_binary_search."
    )
    memory_value: Annotated[str, StringConstraints(min_length=1, max_length=2000)] = Field(
        description="One self-contained sentence about the user (max 300 chars)."
    )
    category: Literal["weakness", "goal", "style", "preference"] = "preference"
    memory_type: Literal["semantic", "episodic"] = Field(
        default="semantic",
        description="semantic = lasting trait or goal; episodic = a weakness or confusion seen in this chat only.",
    )
    confidence: Annotated[float, Field(ge=0, le=1)] = 0.7
    evidence: Annotated[str, StringConstraints(min_length=1, max_length=2000)] = Field(
        description=(
            "One contiguous passage (10-300 chars) copied verbatim from this chat that supports the memory. "
            "goal/style/preference quotes must come from a USER message. Maieutor drops memories whose quote it cannot find."
        )
    )


class Checkpoint(BaseModel):
    """What the user learned in this chat so far; Maieutor validates and stages it, then asks the user to confirm."""

    model_config = ConfigDict(extra="forbid")
    summary: Annotated[str, StringConstraints(min_length=1, max_length=4000)] = Field(
        description="30-80 words: the topic of this chat and how far the user got (max 500 chars)."
    )
    questions_asked: _Lines = Field(default_factory=list, description="Key subject questions the USER asked, not small talk. At most 5.")
    confusions: _Lines = Field(default_factory=list, description="Points the user was confused about (repeated follow-ups, 'I don't get it'). At most 3.")
    misconceptions: _Lines = Field(
        default_factory=list,
        description="Wrong beliefs the user expressed that were corrected in this chat; each becomes a review item. At most 3.",
    )
    memory_candidates: Annotated[list[MemoryCandidate], Field(max_length=20)] = Field(
        default_factory=list,
        description="Lasting facts worth remembering about the user. They stay unconfirmed until the user approves them. At most 5.",
    )
    review_prompts: _Lines = Field(default_factory=list, description="Questions to ask the user next time to check retention. At most 3.")
