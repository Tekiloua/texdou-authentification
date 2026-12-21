from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from src.backend.auth.auth import (
    create_access_token,
    hash_password,
    verify_password,
)
from src.backend.models.user import User, UserRole
from src.backend.schemas.schemas import (
    UserLogin,
    UserCreate,
    UserResponse,
    UserAdminCreate,
    UserUpdate,
    DeleteUsersPayload,
)
from src.backend.db.database import get_db
from src.backend.auth.current_user import get_current_user
from src.backend.auth.permissions import require_permission, require_expert_v2
import os

router = APIRouter()

ACCESS_TOKEN_EXPIRE = timedelta(
    hours=int(os.getenv("ACCESS_TOKEN_EXPIRE_HOURS", "2"))
)
COOKIE_NAME = os.getenv("COOKIE_NAME", "access_token") or "access_token"


def _set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=os.getenv("COOKIE_SECURE", "false").lower() == "true",
        samesite="lax",
        max_age=int(ACCESS_TOKEN_EXPIRE.total_seconds()),
    )


def _check_role_assignment(caller: User, new_role: UserRole) -> None:
    """Jamais d'attribution Expert V2 dans le CRUD utilisateurs."""
    if new_role == UserRole.expert_v2:
        raise HTTPException(status_code=403, detail="Expert V2 non attribuable dans Utilisateurs")
    if new_role == UserRole.expert and caller.role != UserRole.expert_v2:
        raise HTTPException(status_code=403, detail="Seul Expert V2 peut attribuer Expert")


def _check_managed_user(caller: User, target: User) -> None:
    if target.role == UserRole.expert_v2:
        raise HTTPException(status_code=403, detail="Compte Expert V2 protégé")


# ─── LOGIN ───────────────────────────────────────────────────────────────────

@router.post("/login")
def login(user: UserLogin, response: Response, db: Session = Depends(get_db)):
    # numero est un int côté Pydantic mais un String en BDD → comparer avec str()
    db_user = db.query(User).filter(User.numero == str(user.numero)).first()

    if not db_user or not db_user.is_active or not verify_password(user.password, db_user.hashed_password):
        raise HTTPException(status_code=401, detail="Identifiants invalides")

    access_token = create_access_token(
        {"sub": db_user.numero, "role": db_user.role.value},
        expires_delta=ACCESS_TOKEN_EXPIRE,
    )

    _set_auth_cookie(response, access_token)

    return {"role": db_user.role.value}


# ─── REGISTER ────────────────────────────────────────────────────────────────

@router.post("/register", response_model=UserResponse)
def register(user: UserCreate, db: Session = Depends(get_db)):
    if user.numero < 100_000 or user.numero >= 1_000_000:
        raise HTTPException(status_code=400, detail="Matricule invalide (100000–999999)")

    if db.query(User).filter(User.numero == str(user.numero)).first():
        raise HTTPException(status_code=400, detail="Numéro déjà utilisé")

    # Une inscription publique n'accorde jamais de rôle privilégié.
    role = UserRole.normal

    new_user = User(
        username=user.username,
        numero=str(user.numero),
        hashed_password=hash_password(user.password),
        role=role,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    return new_user


# ─── LOGOUT ──────────────────────────────────────────────────────────────────

@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(key=COOKIE_NAME)
    return {"message": "Déconnecté"}


# ─── DÉPENDANCE : UTILISATEUR COURANT ────────────────────────────────────────

# Fonction importée depuis auth.current_user pour les autres routes.

@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return current_user

@router.get("/users", response_model=list[UserResponse])
def get_all_users(
    caller: User = Depends(require_permission("page:users")), db: Session = Depends(get_db)
):
    return db.query(User).filter(User.role != UserRole.expert_v2).order_by(User.id).all()


# ─── GESTION DES UTILISATEURS (BACKOFFICE, ADMIN + EXPERT) ───────────────────

@router.post("/users", response_model=UserResponse, status_code=201)
def create_user(
    user: UserAdminCreate,
    caller: User = Depends(require_permission("action:users-create")),
    db: Session = Depends(get_db),
):
    if db.query(User).filter(User.numero == str(user.numero)).first():
        raise HTTPException(status_code=400, detail="Numéro déjà utilisé")

    _check_role_assignment(caller, user.role)
    new_user = User(
        username=user.username,
        numero=str(user.numero),
        hashed_password=hash_password(user.password),
        role=user.role,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    return new_user


@router.put("/users/{user_id}", response_model=UserResponse)
def update_user(
    user_id: int,
    payload: UserUpdate,
    caller: User = Depends(require_permission("action:users-update")),
    db: Session = Depends(get_db),
):
    db_user = db.query(User).filter(User.id == user_id).first()
    if not db_user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    _check_managed_user(caller, db_user)
    if payload.role is not None:
        _check_role_assignment(caller, payload.role)

    if payload.numero is not None:
        numero_str = str(payload.numero)
        doublon = (
            db.query(User)
            .filter(User.numero == numero_str, User.id != user_id)
            .first()
        )
        if doublon:
            raise HTTPException(status_code=400, detail="Numéro déjà utilisé")
        db_user.numero = numero_str

    if payload.username is not None:
        db_user.username = payload.username

    if payload.role is not None:
        db_user.role = payload.role
    if payload.is_active is not None:
        if caller.id == db_user.id and not payload.is_active:
            raise HTTPException(status_code=400, detail="Impossible de désactiver votre compte")
        db_user.is_active = payload.is_active

    # Mot de passe : uniquement si explicitement fourni et non vide, sinon
    # on laisse l'existant tel quel (évite d'écraser avec une chaîne vide).
    if payload.password:
        db_user.hashed_password = hash_password(payload.password)

    db.commit()
    db.refresh(db_user)

    return db_user


@router.delete("/users")
def delete_users(
    payload: DeleteUsersPayload,
    caller: User = Depends(require_permission("action:users-delete")),
    db: Session = Depends(get_db),
):
    ids = set(payload.ids)
    if not ids:
        return {"deleted": 0}
    if caller.id in ids:
        raise HTTPException(
            status_code=400, detail="Impossible de supprimer votre propre compte"
        )

    # ⚠️ On charge les objets et on utilise db.delete() au lieu de
    # query.delete() : la suppression en masse (bulk) génère un simple
    # "DELETE FROM users ..." en SQL et IGNORE les cascades définies côté ORM
    # (relationship(..., cascade="all, delete-orphan")). Avec db.delete(),
    # SQLAlchemy supprime d'abord les conversations de l'utilisateur, ainsi que
    # leurs messages (cascade Conversation -> Message), puis l'utilisateur.
    users = db.query(User).filter(User.id.in_(ids)).all()
    for u in users:
        _check_managed_user(caller, u)
    for u in users:
        db.delete(u)
    db.commit()

    return {"deleted": len(users)}


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    caller: User = Depends(require_permission("action:users-delete")),
    db: Session = Depends(get_db),
):
    if user_id == caller.id:
        raise HTTPException(
            status_code=400, detail="Impossible de supprimer votre propre compte"
        )

    db_user = db.query(User).filter(User.id == user_id).first()
    if not db_user:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")

    _check_managed_user(caller, db_user)
    db.delete(db_user)
    db.commit()

    return {"message": "Utilisateur supprimé"}

class ExpertV2Profile(BaseModel):
    current_password: str
    username: str | None = None
    password: str | None = None


@router.put("/expert-v2/profile", response_model=UserResponse)
def update_expert_v2_profile(
    payload: ExpertV2Profile,
    caller: User = Depends(require_expert_v2()),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.current_password, caller.hashed_password):
        raise HTTPException(status_code=403, detail="Mot de passe actuel incorrect")
    if payload.username is not None:
        caller.username = payload.username.strip()
    if payload.password is not None:
        if len(payload.password) < 12:
            raise HTTPException(status_code=422, detail="Mot de passe trop court (12 caractères minimum)")
        caller.hashed_password = hash_password(payload.password)
    db.commit()
    db.refresh(caller)
    return caller
