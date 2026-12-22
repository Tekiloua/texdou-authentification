"""Quota LLM : configuration et compteurs protégés par settings:quota."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session
from sqlalchemy import update
from src.backend.auth.permissions import require_permission
from src.backend.auth.current_user import get_current_user
from src.backend.db.database import get_db
from src.backend.models.user import User, UserRole
from src.backend.models.modele import LlmQuotaSettings, LlmUserQuota, AiUnifiedCycle, AiUserCycle
from src.backend.services.llm_quota_service import quota_status
from src.backend.services.ai_quota_service import _reset_individuals
from datetime import datetime, timezone

router = APIRouter(prefix="/llm-quota", tags=["llm-quota"])


class ThresholdPayload(BaseModel):
    threshold_tokens: int = Field(ge=1, le=2_000_000_000)


class ResetPayload(BaseModel):
    user_id: int | None = None
    all_users: bool = False

    @model_validator(mode="after")
    def check_target(self):
        if (self.user_id is None) == (not self.all_users):
            raise ValueError("Choisir un utilisateur OU tous les utilisateurs")
        return self


@router.get("/me")
def my_quota(db: Session = Depends(get_db), user: User = Depends(require_permission("page:chatbot"))):
    return quota_status(db, user)


@router.get("/settings")
def settings(db: Session = Depends(get_db), _: User = Depends(require_permission("settings:quota"))):
    row = db.get(LlmQuotaSettings, 1)
    if row is None:
        raise HTTPException(503, "Migration des quotas non appliquée")
    new_cycle = db.get(AiUnifiedCycle, "global")
    return {"threshold_tokens": new_cycle.threshold_tokens if new_cycle else row.threshold_tokens}


@router.put("/settings")
def update_settings(payload: ThresholdPayload, db: Session = Depends(get_db), user: User = Depends(require_permission("settings:quota"))):
    row = db.get(LlmQuotaSettings, 1)
    if row is None:
        raise HTTPException(503, "Migration des quotas non appliquée")
    row.threshold_tokens = payload.threshold_tokens
    row.updated_by = user.id
    new_cycle = db.query(AiUnifiedCycle).filter_by(scope="global").with_for_update().one()
    new_cycle.threshold_tokens = payload.threshold_tokens
    db.commit()
    return {"threshold_tokens": row.threshold_tokens}


@router.get("/users")
def users_quota(db: Session = Depends(get_db), user: User = Depends(require_permission("settings:quota"))):
    users = db.query(User).filter(User.role != UserRole.expert_v2).order_by(User.id).all()
    quotas = {q.user_id: q.tokens_used for q in db.query(LlmUserQuota).all()}
    return [{"user_id": u.id, "username": u.username, "numero": u.numero,
             "tokens_used": int(quotas.get(u.id, 0))} for u in users]


@router.post("/reset")
def reset(payload: ResetPayload, db: Session = Depends(get_db), user: User = Depends(require_permission("settings:quota"))):
    if payload.all_users:
        ordinary_ids = db.query(User.id).filter(User.role != UserRole.expert_v2)
        changed = db.query(LlmUserQuota).filter(LlmUserQuota.user_id.in_(ordinary_ids)).update({
            LlmUserQuota.tokens_used: 0,
            LlmUserQuota.generation: LlmUserQuota.generation + 1,
        }, synchronize_session=False)
        cycle = db.query(AiUnifiedCycle).filter_by(scope="global").with_for_update().one()
        cycle.tokens_used = 0
        cycle.generation += 1
        cycle.period_started_at = datetime.now(timezone.utc)
        _reset_individuals(db, "global")
    else:
        target = db.get(User, payload.user_id)
        if target is None or target.role == UserRole.expert_v2:
            raise HTTPException(404, "Utilisateur introuvable")
        changed = db.query(LlmUserQuota).filter(LlmUserQuota.user_id == payload.user_id).update({
            LlmUserQuota.tokens_used: 0,
            LlmUserQuota.generation: LlmUserQuota.generation + 1,
        }, synchronize_session=False)
        db.query(AiUserCycle).filter_by(user_id=payload.user_id, kind="chat").update({
            AiUserCycle.tokens_used: 0,
            AiUserCycle.generation: AiUserCycle.generation + 1})
    db.commit()
    return {"reset": True, "updated_counters": changed}

# ─── Version 3 : quota unique LLM + VLM par périmètre ───────────────
from typing import Literal
from datetime import datetime, timezone
from src.backend.models.modele import AiUnifiedCycle, AiUserCycle
from src.backend.services.ai_quota_service import cycle_status, _reset_individuals

class CycleSettingsPayload(BaseModel):
    scope: Literal["global", "expert_v2"]
    threshold_tokens: int = Field(ge=1, le=2_000_000_000)
    reset_period: Literal["manual", "daily", "weekly", "monthly"] = "monthly"

class CycleResetPayload(BaseModel):
    scope: Literal["global", "expert_v2"]
    user_id: int | None = None

@router.get("/cycles")
def cycles(db: Session = Depends(get_db), user: User = Depends(require_permission("settings:quota"))):
    # Seul Expert V2 peut voir son quota et ses tokens de périmètre.
    scopes = ("global", "expert_v2") if user.role == UserRole.expert_v2 else ("global",)
    return [cycle_status(db, scope) for scope in scopes]

@router.put("/cycles/settings")
def update_cycle(payload: CycleSettingsPayload, db: Session = Depends(get_db), user: User = Depends(require_permission("settings:quota"))):
    if payload.scope == "expert_v2" and user.role != UserRole.expert_v2:
        raise HTTPException(403, "Seul Expert V2 peut modifier ses seuils")
    row = db.query(AiUnifiedCycle).filter_by(scope=payload.scope).with_for_update().one()
    row.threshold_tokens = payload.threshold_tokens
    row.reset_period = payload.reset_period
    db.commit()
    return cycle_status(db, payload.scope)

@router.get("/cycles/users")
def cycle_users(db: Session = Depends(get_db), user: User = Depends(require_permission("settings:quota"))):
    # Les renouvellements sont appliqués avant de lire le détail.
    scopes = ("global", "expert_v2") if user.role == UserRole.expert_v2 else ("global",)
    for scope in scopes:
        cycle_status(db, scope)
    counts = {(q.user_id, q.kind): int(q.tokens_used) for q in db.query(AiUserCycle).all()}
    users_query = db.query(User)
    if user.role != UserRole.expert_v2:
        users_query = users_query.filter(User.role != UserRole.expert_v2)
    return [{"user_id": u.id, "numero": u.numero, "username": u.username,
             "role": u.role.value, "chat": counts.get((u.id, "chat"), 0),
             "vision": counts.get((u.id, "vision"), 0),
             "total": counts.get((u.id, "chat"), 0) + counts.get((u.id, "vision"), 0)}
            for u in users_query.order_by(User.id).all()]

@router.post("/cycles/reset")
def reset_cycle(payload: CycleResetPayload, db: Session = Depends(get_db), user: User = Depends(require_permission("settings:quota"))):
    if payload.scope == "expert_v2" and user.role != UserRole.expert_v2:
        raise HTTPException(403, "Seul Expert V2 peut réinitialiser ses compteurs")
    row = db.query(AiUnifiedCycle).filter_by(scope=payload.scope).with_for_update().one()
    if payload.user_id is not None:
        target = db.get(User, payload.user_id)
        if target is None or (target.role == UserRole.expert_v2) != (payload.scope == "expert_v2"):
            raise HTTPException(404, "Utilisateur hors périmètre")
        if target.role == UserRole.expert_v2 and user.role != UserRole.expert_v2:
            raise HTTPException(403, "Compte Expert V2 protégé")
        if target.role != UserRole.expert_v2:
            # Le total historique global de la période n'est pas déduit par un reset individuel.
            db.query(AiUserCycle).filter_by(user_id=target.id).update({
                AiUserCycle.tokens_used: 0, AiUserCycle.generation: AiUserCycle.generation + 1})
            db.query(LlmUserQuota).filter_by(user_id=target.id).update({
                LlmUserQuota.tokens_used: 0, LlmUserQuota.generation: LlmUserQuota.generation + 1})
            db.commit()
            return {"reset": True, "global_unchanged": True}
    row.tokens_used = 0
    row.generation += 1
    row.period_started_at = datetime.now(timezone.utc)
    _reset_individuals(db, payload.scope)
    db.commit()
    return {"reset": True, "global_unchanged": False}
