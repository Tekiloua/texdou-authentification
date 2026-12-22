from sqlalchemy import Column, DateTime, ForeignKey, Integer, BigInteger, String, func, UniqueConstraint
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


class AiQuotaCycle(Base):
    """Compteur de période atomique, distinct pour chaque famille et périmètre."""
    __tablename__ = "ai_quota_cycles"
    scope = Column(String(20), primary_key=True)  # global | expert_v2
    kind = Column(String(20), primary_key=True)   # chat | vision
    threshold_tokens = Column(BigInteger, nullable=False, default=100000)
    tokens_used = Column(BigInteger, nullable=False, default=0)
    generation = Column(Integer, nullable=False, default=0)
    reset_period = Column(String(20), nullable=False, default="monthly")
    period_started_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class AiUserCycle(Base):
    __tablename__ = "ai_user_cycles"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    kind = Column(String(20), primary_key=True)
    tokens_used = Column(BigInteger, nullable=False, default=0)
    generation = Column(Integer, nullable=False, default=0)


class ProviderCredential(Base):
    __tablename__ = "ai_provider_credentials"
    provider = Column(String(50), primary_key=True)
    encrypted_key = Column(String(4096), nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class AiUnifiedCycle(Base):
    """Un seul seuil LLM+VLM par périmètre, avec génération atomique."""
    __tablename__ = "ai_unified_cycles"
    scope = Column(String(20), primary_key=True)
    threshold_tokens = Column(BigInteger, nullable=False, default=100000)
    tokens_used = Column(BigInteger, nullable=False, default=0)
    generation = Column(Integer, nullable=False, default=0)
    reset_period = Column(String(20), nullable=False, default="monthly")
    period_started_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
