"""Non-secret, per-endpoint/model learned capability metadata."""
from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text
from sqlalchemy.sql import func
from app.database import Base


class AIModelCapability(Base):
    __tablename__ = 'ai_model_capabilities'

    base_url_hash = Column(String(64), primary_key=True)
    model = Column(String(255), primary_key=True)
    context_window = Column(Integer, nullable=True)
    max_output = Column(Integer, nullable=True)
    supports_tools = Column(Boolean, nullable=True)
    supports_parallel_tools = Column(Boolean, nullable=True)
    supports_images = Column(Boolean, nullable=True)
    thinking = Column(Boolean, nullable=True)
    prompt_cache = Column(String(16), nullable=True)
    unsupported_parameters = Column(Text, nullable=False, default='[]', server_default='[]')
    sources = Column(Text, nullable=False, default='{}', server_default='{}')
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
