"""First-party connector management, neutral intake and minimal receipts."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StrictBool,
    StringConstraints, field_validator, model_validator,
)

from app.utils.utc import UtcDateTime, to_utc

FOCUS_WRITE_CAPABILITY = "behavior:write"
_CONNECTION_STATUS = Literal["active", "paused", "revoked", "expired"]
_RECEIPT_STATUS = Literal["accepted", "processing", "processed", "failed", "quarantined", "revoked"]
_ISO_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})"
)


def _normalized_text(value: str, limit: int) -> str:
    value = unicodedata.normalize("NFC", value)
    if not value.strip() or len(value) > limit:
        raise ValueError("Invalid text length")
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value):
        raise ValueError("Control characters are not allowed")
    return value


DisplayName = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(lambda value: _normalized_text(value, 100)),
]
ExternalEventId = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=256),
    AfterValidator(lambda value: _normalized_text(value, 256)),
]
SourceObjectId = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$"),
]


class _ConnectorInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConnectionCreate(_ConnectorInput):
    provider_type: Literal["generic"] = "generic"
    display_name: DisplayName
    confirm_focus_ingest: StrictBool = False


class ConnectionPatch(_ConnectorInput):
    expected_consent_revision: Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]
    display_name: DisplayName | None = None
    status: Literal["active", "paused"] | None = None
    confirm_focus_ingest: StrictBool = False

    @model_validator(mode="after")
    def require_an_update(self) -> ConnectionPatch:
        for field in ("display_name", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError("Updates cannot contain null fields")
        if self.display_name is None and self.status is None and not self.confirm_focus_ingest:
            raise ValueError("An update or explicit consent is required")
        return self


class FocusCompletedData(_ConnectorInput):
    duration_seconds: Annotated[int, Field(strict=True, ge=1, le=86_400)]
    source_object_id: SourceObjectId | None = None


class EventCreate(_ConnectorInput):
    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    external_event_id: ExternalEventId
    event_kind: Literal["behavior.focus_completed"]
    occurred_at: AwareDatetime
    data: FocusCompletedData

    @field_validator("occurred_at", mode="before")
    @classmethod
    def require_iso_timestamp(cls, value: object) -> str:
        if not isinstance(value, str) or not _ISO_TIMESTAMP.fullmatch(value):
            raise ValueError("A timestamp with a UTC offset is required")
        return value

    @field_validator("occurred_at")
    @classmethod
    def normalize_event_time(cls, value: datetime) -> datetime:
        try:
            return to_utc(value)
        except (OverflowError, ValueError) as exc:
            raise ValueError("The UTC timestamp is out of range") from exc


class ConnectionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    provider_type: str
    display_name: str
    status: _CONNECTION_STATUS
    allowed_capabilities: list[str]
    consent_revision: int
    created_at: UtcDateTime
    updated_at: UtcDateTime
    revoked_at: UtcDateTime | None


class ConnectionPage(BaseModel):
    connections: list[ConnectionView]
    next_cursor: str | None


class EventReceipt(BaseModel):
    receipt_id: str
    status: _RECEIPT_STATUS
    occurred_at: UtcDateTime
    received_at: UtcDateTime
    processed_at: UtcDateTime | None
    error_code: Literal["EVENT_PROCESSING_FAILED", "EVENT_QUARANTINED"] | None = None


class EventSubmission(EventReceipt):
    code: Literal["EVENT_ACCEPTED", "EVENT_DUPLICATE"]


class ConnectorErrorDetail(BaseModel):
    code: str
    message: str


class ConnectorErrorResponse(BaseModel):
    detail: ConnectorErrorDetail
