"""Production data-egress gate for externally hosted Embedding / RAG.

A saved global provider credential NEVER grants external transfer for every
user. Users who configure their own personal Embedding API key explicitly
authorize external embedding for their own account; otherwise, production
requires the account to be in RAG_EMBEDDING_ALLOWED_USER_IDS.
"""
from app.config import settings


def rag_embedding_user_allowed(user_id: int | None) -> bool:
    if str(settings.ENVIRONMENT).lower() not in ("prod", "production"):
        return True
    if user_id is None:
        return False
    from app.ai.rag_service import has_user_rag_api_key
    if has_user_rag_api_key(user_id):
        return True
    allowed = {item.strip() for item in str(settings.RAG_EMBEDDING_ALLOWED_USER_IDS).split(",")
               if item.strip().isdigit()}
    return str(int(user_id)) in allowed
