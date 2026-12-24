"""H5P interactive packages model."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, func
from app.database import Base


class H5PPackage(Base):
    __tablename__ = "h5p_packages"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="SET NULL"), nullable=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=True, index=True)
    title = Column(String(200), nullable=False)
    main_library = Column(String(120), nullable=False)
    h5p_json = Column(JSON, nullable=False, default=dict)
    content_json = Column(JSON, nullable=False, default=dict)
    source = Column(String(20), nullable=False, default="ai")  # "ai" | "upload"
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class H5PPregenChapterFailure(Base):
    """Tracks recent failed daily-pregen attempts so failing chapters cool down."""

    __tablename__ = "h5p_pregen_chapter_failures"

    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    failure_count = Column(Integer, nullable=False, default=0, server_default="0")
    last_failed_at = Column(DateTime, nullable=False)
    last_error = Column(String(500), nullable=True)
