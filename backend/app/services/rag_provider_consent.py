"""Production data-egress gate for externally hosted Embedding / RAG.

A saved global provider credential NEVER grants external transfer for every
user. Empty allowlist means no production user content is sent.
"""
from app.config import settings


def rag_embedding_user_allowed(user_id: int | None) -> bool:
    if str(settings.ENVIRONMENT).lower() not in ("prod", "production"):
        return True
    if user_id is None:
        return False
    allowed = {item.strip() for item in str(settings.RAG_EMBEDDING_ALLOWED_USER_IDS).split(",")
               if item.strip().isdigit()}
    return str(int(user_id)) in allowed
