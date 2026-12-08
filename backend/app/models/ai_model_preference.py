"""Per-user model limits and optional, explicit tool-intent router preference."""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint
from app.database import Base


class AIModelPreference(Base):
    __tablename__ = 'ai_model_preferences'
    __table_args__ = (UniqueConstraint('user_id', 'provider_name', 'model', name='uq_ai_model_preferences_owner_model'),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    provider_name = Column(String(50), nullable=False)
    model = Column(String(255), nullable=False)
    max_context_tokens = Column(Integer, nullable=True)
    max_output_tokens = Column(Integer, nullable=True)
    availability_status = Column(String(20), nullable=True)
    availability_reason = Column(String(80), nullable=True)
    availability_checked_at = Column(DateTime, nullable=True)


class AIToolRouterSetting(Base):
    __tablename__ = 'ai_tool_router_settings'
    __table_args__ = (UniqueConstraint('user_id', name='uq_ai_tool_router_settings_owner'),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    enabled = Column(Boolean, nullable=False, default=False, server_default='false')
    provider_name = Column(String(50), nullable=True)
    base_url = Column(String(500), nullable=True)
    api_key = Column(String(500), nullable=True)
    model = Column(String(255), nullable=True)
