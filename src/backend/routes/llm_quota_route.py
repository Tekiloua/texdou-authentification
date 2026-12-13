"""Quota LLM individuel et configuration administrateur.
Utilise uniquement les permissions existantes de la table access.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session
from sqlalchemy import update
from src.backend.auth.permissions import require_permission
from src.backend.auth.current_user import get_current_user
from src.backend.db.database import get_db
from src.backend.models.user import User, UserRole
from src.backend.models.modele import LlmQuotaSettings, LlmUserQuota
from src.backend.services.llm_quota_service import quota_status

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


def _admin_only(user: User):
    if user.role not in (UserRole.admin, UserRole.expert):
        raise HTTPException(status_code=403, detail="Réservé à l'administration")


@router.get("/me")
def my_quota(db: Session = Depends(get_db), user: User = Depends(require_permission("page:chatbot"))):
    return quota_status(db, user)


@router.get("/settings")
def settings(db: Session = Depends(get_db), _: User = Depends(require_permission("settings:env"))):
    row = db.get(LlmQuotaSettings, 1)
    if row is None:
        raise HTTPException(503, "Migration des quotas non appliquée")
    return {"threshold_tokens": row.threshold_tokens}


@router.put("/settings")
def update_settings(payload: ThresholdPayload, db: Session = Depends(get_db), user: User = Depends(require_permission("settings:env"))):
    _admin_only(user)
    row = db.get(LlmQuotaSettings, 1)
    if row is None:
        raise HTTPException(503, "Migration des quotas non appliquée")
    row.threshold_tokens = payload.threshold_tokens
    row.updated_by = user.id
    db.commit()
    return {"threshold_tokens": row.threshold_tokens}


@router.get("/users")
def users_quota(db: Session = Depends(get_db), user: User = Depends(require_permission("page:users"))):
    _admin_only(user)
    users = db.query(User).order_by(User.id).all()
    quotas = {q.user_id: q.tokens_used for q in db.query(LlmUserQuota).all()}
    return [{"user_id": u.id, "username": u.username, "numero": u.numero,
             "tokens_used": int(quotas.get(u.id, 0))} for u in users]


@router.post("/reset")
def reset(payload: ResetPayload, db: Session = Depends(get_db), user: User = Depends(require_permission("page:users"))):
    _admin_only(user)
    if payload.all_users:
        changed = db.query(LlmUserQuota).update({
            LlmUserQuota.tokens_used: 0,
            LlmUserQuota.generation: LlmUserQuota.generation + 1,
        }, synchronize_session=False)
    else:
        if db.get(User, payload.user_id) is None:
            raise HTTPException(404, "Utilisateur introuvable")
        changed = db.query(LlmUserQuota).filter(LlmUserQuota.user_id == payload.user_id).update({
            LlmUserQuota.tokens_used: 0,
            LlmUserQuota.generation: LlmUserQuota.generation + 1,
        }, synchronize_session=False)
    db.commit()
    return {"reset": True, "updated_counters": changed}
