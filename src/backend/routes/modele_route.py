from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func
from urllib.parse import urlsplit
from src.backend.auth.permissions import require_permission
from src.backend.db.database import get_db
from src.backend.models.modele import Modele
from src.backend.models.user import User
from src.backend.schemas.modele_schemas import ModeleResponse, ModeleBatchUpdate, ModeleUpdate, Usage
from src.backend.services.model_config_service import invalidate_models

router = APIRouter(prefix="/modeles", tags=["modeles"])


@router.get("", response_model=list[ModeleResponse])
def list_modeles(db: Session = Depends(get_db), _: User = Depends(require_permission("modeles:read"))):
    return db.query(Modele).order_by(Modele.id).all()


def _apply_batch(changes, confirmed, db, user):
    # Transaction unique, sans commit intermédiaire.
    rows = {r.usage: r for r in db.query(Modele).order_by(Modele.id).with_for_update().all()}
    for usage, payload in changes.items():
        row = rows.get(usage)
        if row is None:
            raise HTTPException(404, f"Configuration {usage} introuvable")
        model_id = payload.model_id.strip()
        try:
            payload.validate_provider_url(payload.provider, payload.api_url)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        path = urlsplit(payload.api_url).path.rstrip("/")
        expected_endpoint = "/embeddings" if usage == "embedding" else "/chat/completions"
        if not path.endswith(expected_endpoint):
            raise HTTPException(422, f"L'usage {usage} nécessite un endpoint {expected_endpoint}")
        if usage == "embedding" and (row.model_id != model_id or row.api_url != payload.api_url or row.provider != payload.provider) and not confirmed:
            raise HTTPException(409, "Confirmez le changement d'embeddings (modèle ou URL). Réindexation manuelle.")
        if (row.model_id, row.api_url, row.provider) != (model_id, payload.api_url, payload.provider):
            row.model_id = model_id
            row.api_url = payload.api_url
            row.provider = payload.provider
            row.updated_by = user.id
            row.updated_at = func.now()
    db.commit()
    invalidate_models()
    return db.query(Modele).order_by(Modele.id).all()


@router.put("", response_model=list[ModeleResponse])
def update_all_modeles(payload: ModeleBatchUpdate, db: Session = Depends(get_db), user: User = Depends(require_permission("modeles:update"))):
    try:
        return _apply_batch(payload.changes, payload.confirm_embedding, db, user)
    except Exception:
        db.rollback()
        raise


@router.put("/{usage}", response_model=ModeleResponse)
def update_modele(usage: Usage, payload: ModeleUpdate, db: Session = Depends(get_db), user: User = Depends(require_permission("modeles:update"))):
    # Compatibilité avec les anciens clients : une modification individuelle.
    try:
        rows = _apply_batch({usage: payload}, payload.confirm_embedding, db, user)
        return next(r for r in rows if r.usage == usage)
    except Exception:
        db.rollback()
        raise
