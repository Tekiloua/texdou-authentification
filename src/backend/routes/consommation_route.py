from src.backend.auth.permissions import require_permission
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from src.backend.db.database import db_dependency
from src.backend.models.consommation import Consommation
from src.backend.schemas.consommation_schemas import (
    ConsommationResponse,
    ConsommationTotal,
)
from src.backend.routes.user_route import get_current_user
from src.backend.models.user import User, UserRole

router = APIRouter(prefix="/consommations", tags=["consommations"])


# ─── LISTER LES CONSOMMATIONS (historique détaillé) ────────────────────────
#
# Par défaut (mine=false) : consommations de TOUS les utilisateurs
# (consommation totale de l'application).
# Avec mine=true : uniquement celles de l'utilisateur connecté.

@router.get("", dependencies=[Depends(require_permission("page:consommations"))], response_model=list[ConsommationResponse])
def get_consommations(
    db: db_dependency,
    current_user: User = Depends(get_current_user),
    mine: bool = Query(
        False,
        description="Si true, ne renvoie que les consommations de l'utilisateur connecté",
    ),
):
    query = db.query(Consommation)

    if mine:
        query = query.filter(Consommation.numero == current_user.numero)
    elif current_user.role != UserRole.expert_v2:
        # Filtrage côté API : aucun historique Expert V2 transmis aux autres rôles.
        expert_v2_numeros = db.query(User.numero).filter(User.role == UserRole.expert_v2)
        query = query.filter(~Consommation.numero.in_(expert_v2_numeros))

    return query.order_by(Consommation.created_at.desc()).all()


# ─── TOTAL AGRÉGÉ ────────────────────────────────────────────────────────────
#
# mine=false (défaut) : total global ; mine=true : total de l'utilisateur.

@router.get("/total", dependencies=[Depends(require_permission("page:consommations"))], response_model=ConsommationTotal)
def get_total_consommation(
    db: db_dependency,
    current_user: User = Depends(get_current_user),
    mine: bool = Query(
        False,
        description="Si true, ne calcule le total que pour l'utilisateur connecté",
    ),
):
    query = db.query(
        func.coalesce(func.sum(Consommation.input), 0).label("total_input"),
        func.coalesce(func.sum(Consommation.output), 0).label("total_output"),
    )

    if mine:
        query = query.filter(Consommation.numero == current_user.numero)
    elif current_user.role != UserRole.expert_v2:
        # Même règle que pour la liste, afin de ne pas divulguer les tokens
        # d'Expert V2 via les totaux agrégés.
        expert_v2_numeros = db.query(User.numero).filter(User.role == UserRole.expert_v2)
        query = query.filter(~Consommation.numero.in_(expert_v2_numeros))

    result = query.first()

    total_input = result.total_input or 0
    total_output = result.total_output or 0

    return ConsommationTotal(
        numero=current_user.numero,
        total_input=total_input,
        total_output=total_output,
        total_tokens=total_input + total_output,
    )