from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from src.backend.db.database import get_db
from src.backend.models.access import Access
from src.backend.models.user import User, UserRole
from src.backend.schemas.access_schemas import (
    AccessMatrixResponse,
    AccessUpdateRequest,
)

from src.backend.auth.current_user import get_current_user
from src.backend.auth.permissions import require_expert_v2

router = APIRouter(prefix="/access", tags=["access"])

ROLES = ("normal", "admin", "expert")
def build_matrix(db: Session) -> dict[str, list[str]]:
    matrix: dict[str, list[str]] = {}
    for row in db.query(Access).all():
        roles = matrix.setdefault(row.cle, [])
        if row.autorise and row.role in ROLES:
            roles.append(row.role)
    for roles in matrix.values():
        roles.sort(key=ROLES.index)
    return matrix


@router.get("", response_model=AccessMatrixResponse)
def get_access(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),  # tout utilisateur connecté (sidebar, gardes)
):
    return {"matrix": build_matrix(db)}


@router.put("", response_model=AccessMatrixResponse)
def update_access(
    payload: AccessUpdateRequest,
    db: Session = Depends(get_db),
    caller: User = Depends(require_expert_v2()),
):
    cles = {c.cle for c in payload.changes}
    if len(cles) != len(payload.changes):
        raise HTTPException(status_code=422, detail="Clés de permission dupliquées")
    # La section Accès est verrouillée dans l'interface : appliquer aussi
    # cette règle dans l'API, pour éviter la perte du dernier administrateur.
    if "settings:acces" in cles:
        raise HTTPException(status_code=403, detail="Permission de gestion des accès verrouillée")
    # Pas de création silencieuse de permissions non définies : la matrice
    # existante reste la seule source des clés autorisées.
    known = {key for (key,) in db.query(Access.cle).distinct().all()}
    unknown = cles - known
    if unknown:
        raise HTTPException(status_code=422, detail="Clé de permission inconnue")

    existing = {
        (r.cle, r.role): r
        for r in db.query(Access).filter(Access.cle.in_(cles)).all()
    }

    for change in payload.changes:
        granted = set(change.roles)
        for role in ROLES:
            row = existing.get((change.cle, role))
            if row is None:
                db.add(Access(cle=change.cle, role=role, autorise=role in granted))
            else:
                row.autorise = role in granted

    db.commit()
    return {"matrix": build_matrix(db)}