"""RBAC TEXDOU : la table access est la source de vérité, sans cache.

Les routes publiques de détail ne retournent les sous-ressources que pour un
texte publié ; les agents disposant de page:textes peuvent voir les brouillons.
"""
import json
import logging
from fastapi import Cookie, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from src.backend.auth.auth import verify_token
from src.backend.auth.current_user import COOKIE_NAME, get_current_user
from src.backend.db.database import get_db
from src.backend.models.access import Access
from src.backend.models.user import User, UserRole

logger = logging.getLogger("texdou.security")


def log_access_denied(request: Request, reason: str, *, user=None, permission=None, status=403):
    # Ne jamais journaliser les cookies, JWT, mots de passe ni paramètres URL.
    logger.warning(json.dumps({
        "event": "access_denied", "status": status, "reason": reason,
        "method": request.method, "path": request.url.path,
        "user_id": getattr(user, "id", None),
        "role": str(getattr(getattr(user, "role", None), "value", getattr(user, "role", None))) if user else None,
        "permission": permission,
    }, ensure_ascii=False))


def _has_permission(db: Session, user: User, cle: str) -> bool:
    if user.role == UserRole.expert_v2:
        return True
    role = user.role.value if hasattr(user.role, "value") else str(user.role)
    return db.query(Access.id).filter(
        Access.cle == cle, Access.role == role, Access.autorise.is_(True)
    ).first() is not None


def require_permission(cle: str):
    """Dépendance FastAPI. Une permission absente est toujours refusée."""
    def verify(
        request: Request,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        if not _has_permission(db, user, cle):
            log_access_denied(request, "permission_missing_or_denied", user=user, permission=cle)
            raise HTTPException(status_code=403, detail="Accès interdit")
        return user
    verify.__rbac_permission__ = cle
    return verify


def require_published_or_permission(texte_param: str = "texte_id", permission: str = "page:textes"):
    """Autorise le détail d'un texte publié, ou un agent RBAC pour un brouillon.

    Un texte non publié sans permission renvoie 404, pour ne pas révéler son existence.
    """
    def verify(
        request: Request,
        db: Session = Depends(get_db),
        access_token: str | None = Cookie(default=None, alias=COOKIE_NAME),
    ) -> None:
        from src.backend.models.texte import Texte
        raw_id = request.path_params.get(texte_param)
        try:
            texte_id = int(raw_id)
        except (ValueError, TypeError):
            raise HTTPException(status_code=404, detail="Texte introuvable")
        texte = db.query(Texte).filter(Texte.id == texte_id).first()
        if texte is None:
            raise HTTPException(status_code=404, detail="Texte introuvable")
        if texte.publish == 1:
            return
        if access_token:
            payload = verify_token(access_token)
            sub = payload.get("sub") if isinstance(payload, dict) else None
            if isinstance(sub, str):
                user = db.query(User).filter(User.numero == sub).first()
                if user and user.is_active and _has_permission(db, user, permission):
                    return
        log_access_denied(request, "unpublished_resource", permission=permission, status=404)
        raise HTTPException(status_code=404, detail="Texte introuvable")
    verify.__rbac_permission__ = permission
    return verify


def require_expert_v2():
    """Privilege système immuable, reconnu par l'audit des routes."""
    def verify(
        request: Request,
        user: User = Depends(get_current_user),
    ) -> User:
        if user.role != UserRole.expert_v2:
            log_access_denied(request, "expert_v2_required", user=user, permission="system:expert_v2")
            raise HTTPException(status_code=403, detail="Réservé à Expert V2")
        return user
    verify.__system_permission__ = "expert_v2"
    return verify
