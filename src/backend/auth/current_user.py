"""Authentification par cookie JWT ; la base reste la source du rôle."""
import os
import json
import logging
from fastapi import Cookie, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from src.backend.db.database import get_db
from src.backend.models.user import User
from src.backend.auth.auth import verify_token

logger = logging.getLogger("texdou.security")

COOKIE_NAME = os.getenv("COOKIE_NAME", "access_token") or "access_token"

def get_current_user(
    request: Request,
    access_token: str | None = Cookie(default=None, alias=COOKIE_NAME),
    db: Session = Depends(get_db),
) -> User:
    if not access_token:
        _log_unauthorized(request, "missing_cookie")
        raise HTTPException(status_code=401, detail="Non authentifié")
    payload = verify_token(access_token)
    if not payload or not isinstance(payload.get("sub"), str):
        _log_unauthorized(request, "invalid_or_expired_token")
        raise HTTPException(status_code=401, detail="Token invalide ou expiré")
    user = db.query(User).filter(User.numero == payload["sub"]).first()
    if user is None:
        _log_unauthorized(request, "unknown_user")
        raise HTTPException(status_code=401, detail="Utilisateur introuvable")
    if not user.is_active:
        _log_unauthorized(request, "inactive_user")
        raise HTTPException(status_code=401, detail="Compte désactivé")
    return user


def _log_unauthorized(request: Request, reason: str) -> None:
    logger.warning(json.dumps({
        "event": "access_denied", "status": 401, "reason": reason,
        "method": request.method, "path": request.url.path,
        "user_id": None, "role": None, "permission": None,
    }, ensure_ascii=False))
