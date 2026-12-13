from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, UniqueConstraint, func
from sqlalchemy.orm import relationship
from src.backend.db.database import Base


class Prompt(Base):
    __tablename__ = "prompts"
    key = Column(String(60), primary_key=True)
    label = Column(String(120), nullable=False)
    active_version = Column(Integer, nullable=False, default=0)
    versions = relationship("PromptVersion", back_populates="prompt", cascade="all, delete-orphan")


class PromptVersion(Base):
    __tablename__ = "prompt_versions"
    id = Column(Integer, primary_key=True)
    prompt_key = Column(String(60), ForeignKey("prompts.key", ondelete="CASCADE"), nullable=False)
    version = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_by = Column(Integer, nullable=True)
    prompt = relationship("Prompt", back_populates="versions")
    __table_args__ = (UniqueConstraint("prompt_key", "version", name="uq_prompt_version"),)
