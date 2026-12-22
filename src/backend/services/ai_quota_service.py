"""Basculement unifié LLM+VLM. Les compteurs par nature restent consultables.
Le compteur d'un cycle est mis à jour de façon atomique, et les appels en vol
ne peuvent réinjecter des tokens dans un cycle réinitialisé.
"""
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from calendar import monthrange
import logging
from sqlalchemy import update
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert
from src.backend.db.database import SessionLocal
from src.backend.models.modele import AiUnifiedCycle, AiUserCycle, LlmUserQuota
from src.backend.models.user import User, UserRole
from src.backend.services.model_config_service import get_models

log = logging.getLogger(__name__)
current_request_user: ContextVar[str | None] = ContextVar("ai_request_numero", default=None)
KINDS = ("chat", "vision")
SCOPES = ("global", "expert_v2")

def scope_of(user: User | None) -> str:
    return "expert_v2" if user is not None and user.role == UserRole.expert_v2 else "global"

def _cycle_end(start: datetime, period: str) -> datetime | None:
    if period == "manual":
        return None
    if period == "daily":
        return start + timedelta(days=1)
    if period == "weekly":
        return start + timedelta(days=7)
    year = start.year + (start.month == 12)
    month = 1 if start.month == 12 else start.month + 1
    return start.replace(year=year, month=month, day=min(start.day, monthrange(year, month)[1]))

def _scope_users(db: Session, scope: str):
    return db.query(User.id).filter(User.role == UserRole.expert_v2 if scope == "expert_v2" else User.role != UserRole.expert_v2)

def _reset_individuals(db: Session, scope: str) -> None:
    ids = _scope_users(db, scope)
    db.query(AiUserCycle).filter(AiUserCycle.user_id.in_(ids)).update({
        AiUserCycle.tokens_used: 0, AiUserCycle.generation: AiUserCycle.generation + 1}, synchronize_session=False)
    db.query(LlmUserQuota).filter(LlmUserQuota.user_id.in_(ids)).update({
        LlmUserQuota.tokens_used: 0, LlmUserQuota.generation: LlmUserQuota.generation + 1}, synchronize_session=False)

def _ensure_cycle(db: Session, scope: str) -> AiUnifiedCycle:
    row = db.query(AiUnifiedCycle).filter_by(scope=scope).with_for_update().one()
    now = datetime.now(timezone.utc)
    start = row.period_started_at
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    end = _cycle_end(start, row.reset_period)
    if end is not None and now >= end:
        row.tokens_used = 0
        row.generation += 1
        row.period_started_at = now
        _reset_individuals(db, scope)
    db.flush()
    return row

def cycle_status(db: Session, scope: str, kind: str | None = None) -> dict:
    # 'kind' conservé pour les anciens appels ; les deux familles partagent la même ligne.
    if scope not in SCOPES:
        raise ValueError("Périmètre IA invalide")
    row = _ensure_cycle(db, scope)
    result = {"scope": scope, "kind": "combined", "tokens_used": int(row.tokens_used),
              "threshold_tokens": int(row.threshold_tokens), "generation": row.generation,
              "reset_period": row.reset_period, "period_started_at": row.period_started_at.isoformat(),
              "regressed": row.tokens_used >= row.threshold_tokens}
    db.commit()
    return result

def select_ai_config(db: Session, user: User | None, kind: str) -> tuple[dict, dict]:
    if kind not in KINDS:
        raise ValueError("Type de modèle de secours inconnu")
    state = cycle_status(db, scope_of(user))
    if user is not None:
        db.execute(insert(AiUserCycle).values(user_id=user.id, kind=kind, tokens_used=0, generation=0)
                   .on_conflict_do_nothing(index_elements=["user_id", "kind"]))
        row = db.query(AiUserCycle).filter_by(user_id=user.id, kind=kind).one()
        state["individual_generation"] = row.generation
        db.commit()
    usage = ("regression" if kind == "chat" else "vision_regression") if state["regressed"] else kind
    return get_models()[usage], state

def add_tokens(user_id: int | None, state: dict, kind: str, tokens: int) -> None:
    tokens = max(0, int(tokens))
    if not tokens:
        return
    if kind not in KINDS:
        raise ValueError("Famille IA inconnue")
    with SessionLocal() as db:
        updated = db.execute(update(AiUnifiedCycle).where(
            AiUnifiedCycle.scope == state["scope"],
            AiUnifiedCycle.generation == state["generation"]
        ).values(tokens_used=AiUnifiedCycle.tokens_used + tokens))
        if updated.rowcount and user_id is not None and "individual_generation" in state:
            db.execute(update(AiUserCycle).where(
                AiUserCycle.user_id == user_id, AiUserCycle.kind == kind,
                AiUserCycle.generation == state["individual_generation"]
            ).values(tokens_used=AiUserCycle.tokens_used + tokens))
        db.commit()

def add_vision_usage(user: User | None, state: dict, usage: dict) -> None:
    amount = int(usage.get("total_tokens") or (usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)))
    if amount <= 0:
        log.warning("VLM: tokens manquants, consommation non mesurée")
    add_tokens(user.id if user else None, state, "vision", amount)
