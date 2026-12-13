from sqlalchemy import func
from src.backend.auth.permissions import require_permission
from src.backend.schemas.statut_schemas import DeleteStatutsRequest, StatutCreate, StatutResponse
from fastapi import APIRouter, Depends, HTTPException
from src.backend.models import Statut, Texte
from src.backend.db.database import db_dependency, get_db, Session

router = APIRouter()

@router.get("/statuts", response_model=list[StatutResponse])
def get_all_statuts(db: db_dependency):
    statuts = db.query(Statut).all()

    # Compteur direct (sans les textes des descendants), publié ou non.
    comptes = dict(
        db.query(Texte.statut_id, func.count(Texte.id))
        .filter(Texte.statut_id.isnot(None))
        .group_by(Texte.statut_id).all()
    )

    nodes: dict[int, StatutResponse] = {
        statut.id: StatutResponse(
            id=statut.id,
            nom=statut.nom,
            description=statut.description,
            slug=statut.slug,
            couleur=statut.couleur,
            parent_id=statut.parent_id,
            textes_concernes=comptes.get(statut.id, 0),
            sous_statuts=[],
        )
        for statut in statuts
    }

    roots: list[StatutResponse] = []

    for statut in statuts:
        if statut.parent_id is None:
            roots.append(nodes[statut.id])
        else:
            parent = nodes.get(statut.parent_id)
            if parent:
                parent.sous_statuts.append(nodes[statut.id])

    return roots

@router.post("/add-statut", dependencies=[Depends(require_permission("page:statuts"))])
def add_statut(statut: StatutCreate, db: Session = Depends(get_db)):
    nouvelle_statut = Statut(
        nom=statut.nom,
        description=statut.description,
        slug=statut.slug,
        couleur=statut.couleur,
        parent_id=statut.parent_id,
    )
    db.add(nouvelle_statut)
    db.commit()
    db.refresh(nouvelle_statut)
    return nouvelle_statut

@router.delete("/delete-statuts", dependencies=[Depends(require_permission("page:statuts"))])
def delete_statuts(payload: DeleteStatutsRequest, db: db_dependency):
    ids = set(payload.ids)
    if not ids:
        raise HTTPException(status_code=400, detail="Aucun élément sélectionné.")
    elements = db.query(Statut).filter(Statut.id.in_(ids)).with_for_update().all()
    if len(elements) != len(ids):
        raise HTTPException(status_code=404, detail="Un ou plusieurs éléments sont introuvables.")

    # Ne jamais supprimer un élément encore référencé par un texte.
    utilisations = db.query(Texte.statut_id).filter(Texte.statut_id.in_(ids)).first()
    if utilisations:
        raise HTTPException(status_code=409, detail="Suppression impossible : des textes douaniers sont associés à cet élément.")

    # Les sous-éléments doivent être gérés explicitement pour préserver l'arbre.
    enfant = db.query(Statut.id).filter(Statut.parent_id.in_(ids), ~Statut.id.in_(ids)).first()
    if enfant:
        raise HTTPException(status_code=409, detail="Suppression impossible : cet élément possède des sous-éléments.")

    for element in elements:
        db.delete(element)
    db.commit()
    return {"message": f"{len(elements)} élément(s) supprimé(s)."}


@router.put("/update-statut/{statut_id}", dependencies=[Depends(require_permission("page:statuts"))])
def update_statut(statut_id: int, payload: StatutCreate, db: db_dependency):
    element = db.query(Statut).filter(Statut.id == statut_id).first()
    if element is None:
        raise HTTPException(status_code=404, detail="Élément introuvable.")
    if payload.parent_id == statut_id:
        raise HTTPException(status_code=400, detail="Un élément ne peut pas être son propre parent.")
    # Éviter les cycles dans la hiérarchie.
    parent_id = payload.parent_id
    visited = set()
    while parent_id is not None:
        if parent_id in visited or parent_id == statut_id:
            raise HTTPException(status_code=400, detail="Hiérarchie parent/enfant invalide.")
        visited.add(parent_id)
        parent = db.query(Statut).filter(Statut.id == parent_id).first()
        if parent is None:
            raise HTTPException(status_code=400, detail="Parent introuvable.")
        parent_id = parent.parent_id
    for field in ("nom", "slug", "description", "couleur", "parent_id"):
        setattr(element, field, getattr(payload, field))
    db.commit()
    db.refresh(element)
    return element
