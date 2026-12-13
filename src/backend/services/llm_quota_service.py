"""Quotas individuels. Aucune remise à zéro automatique.
Les mises à jour sont atomiques en SQL, sans verrou durant les appels IA.
"""
import logging
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from src.backend.db.database import SessionLocal
from src.backend.models.modele import LlmQuotaSettings, LlmUserQuota
from src.backend.models.consommation import Consommation
from src.backend.models.user import User

logger = logging.getLogger(__name__)


class QuotaAccountingError(RuntimeError):
    """Erreur de comptabilisation des tokens de génération."""



def selected_model_usage(state: dict) -> str:
    """Sélectionne le modèle de génération selon le quota utilisateur."""
    return "regression" if state["regressed"] else "chat"


def _ensure_quota(db: Session, user_id: int) -> None:
    db.execute(insert(LlmUserQuota).values(user_id=user_id, tokens_used=0, generation=0)
               .on_conflict_do_nothing(index_elements=["user_id"]))
    db.commit()


def quota_status(db: Session, user: User) -> dict:
    _ensure_quota(db, user.id)
    settings = db.get(LlmQuotaSettings, 1)
    if settings is None:
        raise RuntimeError("Configuration du quota absente : appliquez alembic upgrade head")
    row = db.get(LlmUserQuota, user.id)
    total = int(row.tokens_used)
    threshold = int(settings.threshold_tokens)
    return {"user_id": user.id, "tokens_used": total, "threshold_tokens": threshold,
            "regressed": total >= threshold, "generation": row.generation}


def record_usage(user_id: int, numero: str, generation: int, usage: dict, phase: str) -> None:
    """Historique même si un reset survient pendant un appel IA; compteur non réactivé après reset.
    Phase fournie pour les logs, la table historique actuelle garde son format.
    """
    incoming = max(0, int(usage.get("input_tokens", 0)))
    outgoing = max(0, int(usage.get("output_tokens", 0)))
    if incoming + outgoing == 0:
        logger.warning("llm_usage_zero phase=%s user_id=%s", phase, user_id)
    try:
        with SessionLocal() as db:
            db.add(Consommation(numero=numero, input=incoming, output=outgoing))
            db.execute(update(LlmUserQuota).where(
                LlmUserQuota.user_id == user_id, LlmUserQuota.generation == generation
            ).values(tokens_used=LlmUserQuota.tokens_used + incoming + outgoing))
            db.commit()
    except SQLAlchemyError as exc:
        logger.exception("llm_accounting_failed phase=%s user_id=%s", phase, user_id)
        raise QuotaAccountingError("Comptabilisation des tokens indisponible") from exc
    logger.info("llm_usage phase=%s user_id=%s input=%s output=%s estimated=%s",
                phase, user_id, incoming, outgoing, bool(usage.get("estimated")))
