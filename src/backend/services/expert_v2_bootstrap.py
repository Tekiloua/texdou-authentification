"""Création idempotente du compte système Expert V2.

Aucune synchronisation des identifiants après création : la BDD fait foi.
"""
import logging
import os
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from src.backend.db.database import SessionLocal
from src.backend.models.user import User, UserRole
from src.backend.auth.auth import hash_password

logger = logging.getLogger("texdou.security")

def ensure_expert_v2():
    with SessionLocal() as db:
        if db.execute(select(User.id).where(User.role == UserRole.expert_v2)).first():
            return
        numero = os.getenv("EXPERT_V2_IDENTIFIANT", "").strip()
        password = os.getenv("EXPERT_V2_PASSWORD", "")
        username = os.getenv("EXPERT_V2_USERNAME", "Expert V2").strip() or "Expert V2"
        if not (len(numero) == 6 and numero.isdigit() and 100000 <= int(numero) <= 999999):
            raise RuntimeError("Expert V2 absent : EXPERT_V2_IDENTIFIANT doit contenir six chiffres")
        if len(password) < 12:
            raise RuntimeError("Expert V2 absent : EXPERT_V2_PASSWORD doit contenir au moins douze caractères")
        if db.execute(select(User.id).where(User.numero == numero)).first():
            raise RuntimeError("Expert V2 absent : matricule initial déjà utilisé par un autre compte")
        db.add(User(numero=numero, username=username, hashed_password=hash_password(password), role=UserRole.expert_v2, is_active=True))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            # Un autre processus a peut-être créé le seul Expert V2 simultanément.
            if db.execute(select(User.id).where(User.role == UserRole.expert_v2)).first():
                return
            raise RuntimeError("Impossible de créer Expert V2 : collision sur le matricule") from None
        logger.info("Compte système Expert V2 initialisé")
