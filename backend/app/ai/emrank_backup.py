"""Safe identity and dimension gates for a remote embedding backup."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence

import os


def is_retryable_embedding_error(exc: BaseException) -> bool:
    """Only fail over on provider/network conditions, not bad input/config."""
    status = getattr(exc, "status_code", None) or getattr(exc, "response", None)
    if status is not None:
        status_code = getattr(status, "status_code", status)
        try:
            if int(status_code) in {408, 425, 429, 500, 502, 503, 504}:
                return True
        except (TypeError, ValueError):
            pass
    text = str(exc).lower()
    retry_tokens = (
        "timeout", "timed out", "connection", "connecterror", "temporarily",
        "rate limit", "rate_limit", "too many requests", "service unavailable",
        "bad gateway", "gateway timeout", "status 5", "http 5",
        "503", "502", "504", "429", "408",
    )
    return any(token in text for token in retry_tokens)


EMRANK_API_KEY_ENV = "EMRANK_API_KEY"
EMRANK_BASE_URL_ENV = "EMRANK_BASE_URL"
EMRANK_MODEL_ENV = "EMRANK_EMBEDDING_MODEL"
EMRANK_DIMENSION_ENV = "EMRANK_EMBEDDING_DIMENSION"


EMRANK_COLLECTION_VERSION = "v2"


@dataclass(frozen=True)
class EmbeddingIndexIdentity:
    """The vector contract that a Chroma collection is allowed to contain."""

    base_name: str
    user_id: int
    model: str
    dimension: int
    version: str = EMRANK_COLLECTION_VERSION

    @property
    def collection_name(self) -> str:
        return (
            f"{self.base_name}_{self.version}_u{self.user_id}"
            f"_d{self.dimension}"
        )

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            "embedding_provider": "emrank",
            "embedding_model": self.model,
            "embedding_dimension": self.dimension,
            "collection_version": self.version,
            "user_id": self.user_id,
        }


def build_emrank_identity(
    *,
    base_name: str,
    user_id: int,
    model: str,
    dimension: int,
) -> EmbeddingIndexIdentity:
    """Build a non-shareable, versioned per-user index identity.

    A missing/invalid dimension is refused rather than guessed.  Guessing would
    allow a 1024D provider to be attached to an index created for another
    model, which is an unsafe data-integrity failure.
    """
    dimension = int(dimension)
    if dimension <= 0:
        raise ValueError("EMRank embedding dimension must be explicit and positive")
    user_id = int(user_id)
    if user_id <= 0:
        raise ValueError("EMRank user_id must be positive")
    if not str(model).strip():
        raise ValueError("EMRank embedding model must be explicit")
    if not str(base_name).strip():
        raise ValueError("RAG collection base name must be explicit")
    return EmbeddingIndexIdentity(
        base_name=str(base_name),
        user_id=user_id,
        model=str(model),
        dimension=dimension,
    )


def vector_matches_dimension(vector: Sequence[float] | None, dimension: int) -> bool:
    """Return true only for a non-empty vector of exactly the expected size."""
    try:
        expected = int(dimension)
    except (TypeError, ValueError):
        return False
    return expected > 0 and vector is not None and len(vector) == expected


def resolve_emrank_collection_name(
    *,
    base_name: str,
    user_id: int,
    model: str,
    dimension: int,
) -> str:
    """Return the safe collection name or raise instead of falling back."""
    return build_emrank_identity(
        base_name=base_name,
        user_id=user_id,
        model=model,
        dimension=dimension,
    ).collection_name


def metadata_matches_identity(
    metadata: Mapping[str, Any] | None,
    *,
    user_id: int,
    model: str,
    dimension: int,
) -> bool:
    """Reject an existing collection whose persisted contract differs."""
    if not isinstance(metadata, Mapping):
        return False
    try:
        stored_dimension = int(metadata.get("embedding_dimension") or 0)
        stored_user_id = int(metadata.get("user_id") or 0)
        expected_dimension = int(dimension)
        expected_user_id = int(user_id)
    except (TypeError, ValueError):
        return False
    return (
        str(metadata.get("embedding_provider")) == "emrank"
        and str(metadata.get("embedding_model")) == str(model)
        and stored_dimension == expected_dimension
        and str(metadata.get("collection_version")) == EMRANK_COLLECTION_VERSION
        and stored_user_id == expected_user_id
    )


def configured_emrank_backup(
    config: Mapping[str, Any],
    *,
    base_collection_name: str,
    user_id: Optional[int],
) -> Optional[dict[str, Any]]:
    """Parse opt-in EMRank settings; absent identity means explicit refusal."""
    if not bool(config.get("enabled")) or user_id is None:
        return None
    api_key = str(config.get("api_key") or os.getenv(EMRANK_API_KEY_ENV) or "").strip()
    model = str(config.get("model") or os.getenv(EMRANK_MODEL_ENV) or "").strip()
    base_url = str(config.get("base_url") or os.getenv(EMRANK_BASE_URL_ENV) or "").strip()
    configured_dimension = config.get("dimension") or os.getenv(EMRANK_DIMENSION_ENV) or 0
    if not api_key or not model or not base_url:
        return None
    try:
        identity = build_emrank_identity(
            base_name=base_collection_name,
            user_id=int(user_id),
            model=model,
            dimension=int(configured_dimension),
        )
    except (TypeError, ValueError):
        return None
    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": identity.model,
        "dimension": identity.dimension,
        "collection_name": identity.collection_name,
        "collection_metadata": identity.metadata,
    }


def select_embedding_route(
    *,
    primary: Mapping[str, Any],
    backup: Optional[Mapping[str, Any]],
    primary_failed: bool,
) -> Optional[dict[str, Any]]:
    """Choose primary first and EMRank only after a primary failure.

    The caller must provide a separately identified backup collection.  No
    backup route is returned when it lacks a complete identity contract.
    """
    route = backup if primary_failed else primary
    if not isinstance(route, Mapping):
        return None
    try:
        model = str(route.get("model") or "").strip()
        base_url = str(route.get("base_url") or "").strip()
        api_key = str(route.get("api_key") or "").strip()
        dimension = int(route.get("dimension") or 0)
        collection_name = str(route.get("collection_name") or "").strip()
    except (TypeError, ValueError):
        return None
    # The primary provider's dimension is not known until its response is
    # observed. Keep it eligible here, but always require a complete EMRank
    # dimension before selecting the backup route.
    if not model or not base_url or not api_key or not collection_name:
        return None
    if primary_failed and dimension <= 0:
        return None
    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
        "dimension": dimension,
        "collection_name": collection_name,
        "is_backup": bool(primary_failed),
    }
