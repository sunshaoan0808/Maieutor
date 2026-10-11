"""OAuth 2.1 for MCP clients: consent requests and codes, connections (grants), hashed tokens."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.database import Base


class OAuthGrant(Base):
    """One approved connection between a Maieutor user and an MCP client such as ChatGPT."""

    __tablename__ = "oauth_grants"
    __table_args__ = (
        CheckConstraint("lifetime_days BETWEEN 1 AND 365", name="ck_oauth_grants_lifetime_days"),
    )
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    client_id = Column(String(500), nullable=False)
    client_name = Column(String(200), nullable=False)
    scopes = Column(String(500), nullable=False)
    resource = Column(String(500), nullable=False)
    # Days a connection may sit unused before the user has to link again (refresh tokens slide).
    lifetime_days = Column(Integer, nullable=False)
    created_at = Column(DateTime, nullable=False)
    last_used_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime)
    revoked_reason = Column(String(32))


class OAuthToken(Base):
    """Access and refresh tokens. Only the sha256 of a token is stored."""

    __tablename__ = "oauth_tokens"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_oauth_tokens_token_hash"),
        CheckConstraint("kind IN ('access', 'refresh')", name="ck_oauth_tokens_kind"),
    )
    id = Column(Integer, primary_key=True)
    grant_id = Column(Integer, ForeignKey("oauth_grants.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(16), nullable=False)
    token_hash = Column(String(64), nullable=False)
    # A refresh may ask for fewer scopes than the grant holds, never more.
    scopes = Column(String(500), nullable=False)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    # Refresh tokens are single-use: rotation stamps used_at, and presenting one again revokes the grant.
    used_at = Column(DateTime)
    revoked_at = Column(DateTime)


class OAuthAuthorization(Base):
    """A consent request waiting for the user, then its one-time authorization code."""

    __tablename__ = "oauth_authorizations"
    __table_args__ = (
        UniqueConstraint("request_hash", name="uq_oauth_authorizations_request_hash"),
        UniqueConstraint("code_hash", name="uq_oauth_authorizations_code_hash"),
        CheckConstraint(
            "status IN ('pending', 'approved', 'denied', 'used')", name="ck_oauth_authorizations_status",
        ),
    )
    id = Column(Integer, primary_key=True)
    request_hash = Column(String(64), nullable=False)
    # Only the browser that opened the authorize URL (it holds the binding cookie) may see or decide it.
    binding_hash = Column(String(64), nullable=False)
    client_id = Column(String(500), nullable=False)
    client_name = Column(String(200), nullable=False)
    redirect_uri = Column(String(1000), nullable=False)
    state = Column(String(1000))
    code_challenge = Column(String(128), nullable=False)
    scopes = Column(String(500), nullable=False)
    resource = Column(String(500), nullable=False)
    status = Column(String(16), nullable=False, default="pending", server_default="pending")
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    lifetime_days = Column(Integer)
    code_hash = Column(String(64))
    # The connection created by redeeming the code; replaying the code revokes it.
    grant_id = Column(Integer, ForeignKey("oauth_grants.id", ondelete="SET NULL"))
    created_at = Column(DateTime, nullable=False)
    # Consent deadline while pending; code deadline once approved.
    expires_at = Column(DateTime, nullable=False)
