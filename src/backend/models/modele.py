from sqlalchemy import Column, DateTime, ForeignKey, Integer, BigInteger, String, func
from src.backend.db.database import Base


class Modele(Base):
    __tablename__ = "modeles"

    id = Column(Integer, primary_key=True)
    usage = Column(String(30), nullable=False, unique=True, index=True)
    provider = Column(String(50), nullable=False, default="openrouter")
    model_id = Column(String(255), nullable=False)
    api_url = Column(String(2048), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    updated_by = Column(Integer, nullable=True)  # user.id informatif, sans FK (audit après suppression utilisateur)


class RagIndexState(Base):
    __tablename__ = "rag_index_state"

    id = Column(Integer, primary_key=True)
    collection_name = Column(String(100), nullable=False, default="documents")
    embedding_model = Column(String(255), nullable=False)
    embedding_url = Column(String(2048), nullable=False)
    embedding_provider = Column(String(50), nullable=False, default="openrouter")
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class RagReindexJob(Base):
    __tablename__ = "rag_reindex_jobs"

    id = Column(Integer, primary_key=True)
    status = Column(String(20), nullable=False)
    source_collection = Column(String(100), nullable=False)
    target_collection = Column(String(100), nullable=False)
    target_model = Column(String(255), nullable=False)
    target_url = Column(String(2048), nullable=False)
    target_provider = Column(String(50), nullable=False, default="openrouter")
    total = Column(Integer, nullable=False, default=0)
    processed = Column(Integer, nullable=False, default=0)
    error = Column(String(1000), nullable=True)
    created_by = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at = Column(DateTime(timezone=True), nullable=True)


class LlmQuotaSettings(Base):
    __tablename__ = "llm_quota_settings"
    id = Column(Integer, primary_key=True)
    threshold_tokens = Column(Integer, nullable=False, default=100000)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    updated_by = Column(Integer, nullable=True)


class LlmUserQuota(Base):
    __tablename__ = "llm_user_quotas"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tokens_used = Column(BigInteger, nullable=False, default=0)
    generation = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
