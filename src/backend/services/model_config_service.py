"""Configuration IA centralisée : une requête SQL au premier accès et après invalidation.
Single worker uniquement ; les mises à jour utilisent le verrou Python RLock.
"""
from threading import RLock
from sqlalchemy.orm import Session
from src.backend.db.database import SessionLocal
from src.backend.models.modele import Modele, RagIndexState

USAGES = ("chat", "embedding", "chunking", "vision", "regression", "vision_regression")
DEFAULTS = {
    "chat": "deepseek/deepseek-v4-flash",
    "embedding": "perplexity/pplx-embed-v1-4b",
    "chunking": "google/gemini-3.1-flash-lite",
    "vision": "google/gemini-3.1-flash-lite",
    "regression": "google/gemini-3.1-flash-lite",
    "vision_regression": "google/gemini-3.1-flash-lite",
}
_lock = RLock()
_cache: dict[str, dict[str, str]] | None = None
_index_cache: tuple[str, str, str, str] | None = None


def invalidate_models() -> None:
    global _cache
    with _lock:
        _cache = None


def invalidate_index() -> None:
    global _index_cache
    with _lock:
        _index_cache = None


def get_models() -> dict[str, dict[str, str]]:
    global _cache
    with _lock:
        if _cache is None:
            with SessionLocal() as db:
                rows = db.query(Modele).all()
                result = {r.usage: {"model_id": r.model_id, "api_url": r.api_url, "provider": r.provider} for r in rows}
                if set(result) != set(USAGES):
                    raise RuntimeError("Configuration modeles incomplète : appliquez 'alembic upgrade head'.")
                _cache = result
        return {usage: dict(values) for usage, values in _cache.items()}


def get_model(usage: str) -> str:
    if usage not in USAGES:
        raise ValueError(f"Usage de modèle inconnu : {usage}")
    return get_models()[usage]["model_id"]


def get_model_url(usage: str) -> str:
    if usage not in USAGES:
        raise ValueError(f"Usage de modèle inconnu : {usage}")
    return get_models()[usage]["api_url"]


def get_active_index() -> tuple[str, str]:
    """(nom collection, modèle ayant réellement créé ses vecteurs)."""
    global _index_cache
    with _lock:
        if _index_cache is None:
            with SessionLocal() as db:
                row = db.get(RagIndexState, 1)
                if row is None:
                    raise RuntimeError("rag_index_state absent : appliquez la migration Alembic.")
                _index_cache = (row.collection_name, row.embedding_model, row.embedding_url, row.embedding_provider)
        return _index_cache[:2]


def get_active_index_url() -> str:
    get_active_index()
    with _lock:
        return _index_cache[2]


def get_provider(usage: str) -> str:
    return get_models()[usage]["provider"]

def get_active_index_provider() -> str:
    get_active_index()
    with _lock:
        return _index_cache[3]
