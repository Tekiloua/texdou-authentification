from sqlalchemy import func
from src.backend.auth.permissions import require_permission
from src.backend.schemas.categorie_schemas import CategorieCreate, CategorieResponse, DeleteCategoriesRequest
from fastapi import APIRouter, Depends, HTTPException
from src.backend.models import Categorie, Texte
from src.backend.db.database import db_dependency, get_db, Session

router = APIRouter()

@router.get("/categories", response_model=list[CategorieResponse])
def get_all_categories(db: db_dependency):
    categories = db.query(Categorie).all()

    # Compteur direct (sans les textes des descendants), publié ou non.
    comptes = dict(
        db.query(Texte.categorie_id, func.count(Texte.id))
        .filter(Texte.categorie_id.isnot(None))
        .group_by(Texte.categorie_id).all()
    )

    nodes: dict[int, CategorieResponse] = {
        categorie.id: CategorieResponse(
            id=categorie.id,
            nom=categorie.nom,
            description=categorie.description,
            slug=categorie.slug,
            couleur=categorie.couleur,
            parent_id=categorie.parent_id,
            textes_concernes=comptes.get(categorie.id, 0),
            sous_categories=[],
        )
        for categorie in categories
    }

    roots: list[CategorieResponse] = []

    for categorie in categories:
        if categorie.parent_id is None:
            roots.append(nodes[categorie.id])
        else:
            parent = nodes.get(categorie.parent_id)
            if parent:
                parent.sous_categories.append(nodes[categorie.id])

    return roots

@router.post("/add-categorie", dependencies=[Depends(require_permission("page:categories"))])
def add_categorie(categorie: CategorieCreate, db: Session = Depends(get_db)):
    existante = db.query(Categorie).filter(Categorie.nom == categorie.nom).first()
    if existante:
        raise HTTPException(
            status_code=409,
            detail=f"Une catégorie avec le nom « {categorie.nom} » existe déjà."
        )

    nouvelle_categorie = Categorie(
        nom=categorie.nom,
        description=categorie.description,
        slug=categorie.slug,
        couleur=categorie.couleur,
        parent_id=categorie.parent_id,
    )
    db.add(nouvelle_categorie)
    db.commit()
    db.refresh(nouvelle_categorie)
    return nouvelle_categorie


@router.delete("/delete-categories", dependencies=[Depends(require_permission("page:categories"))])
def delete_categories(payload: DeleteCategoriesRequest, db: db_dependency):
    ids = set(payload.ids)
    if not ids:
        raise HTTPException(status_code=400, detail="Aucun élément sélectionné.")
    elements = db.query(Categorie).filter(Categorie.id.in_(ids)).with_for_update().all()
    if len(elements) != len(ids):
        raise HTTPException(status_code=404, detail="Un ou plusieurs éléments sont introuvables.")

    # Ne jamais supprimer un élément encore référencé par un texte.
    utilisations = db.query(Texte.categorie_id).filter(Texte.categorie_id.in_(ids)).first()
    if utilisations:
        raise HTTPException(status_code=409, detail="Suppression impossible : des textes douaniers sont associés à cet élément.")

    # Les sous-éléments doivent être gérés explicitement pour préserver l'arbre.
    enfant = db.query(Categorie.id).filter(Categorie.parent_id.in_(ids), ~Categorie.id.in_(ids)).first()
    if enfant:
        raise HTTPException(status_code=409, detail="Suppression impossible : cet élément possède des sous-éléments.")

    for element in elements:
        db.delete(element)
    db.commit()
    return {"message": f"{len(elements)} élément(s) supprimé(s)."}


@router.put("/update-categorie/{categorie_id}", dependencies=[Depends(require_permission("page:categories"))])
def update_categorie(categorie_id: int, payload: CategorieCreate, db: db_dependency):
    element = db.query(Categorie).filter(Categorie.id == categorie_id).first()
    if element is None:
        raise HTTPException(status_code=404, detail="Élément introuvable.")
    if payload.parent_id == categorie_id:
        raise HTTPException(status_code=400, detail="Un élément ne peut pas être son propre parent.")
    # Éviter les cycles dans la hiérarchie.
    parent_id = payload.parent_id
    visited = set()
    while parent_id is not None:
        if parent_id in visited or parent_id == categorie_id:
            raise HTTPException(status_code=400, detail="Hiérarchie parent/enfant invalide.")
        visited.add(parent_id)
        parent = db.query(Categorie).filter(Categorie.id == parent_id).first()
        if parent is None:
            raise HTTPException(status_code=400, detail="Parent introuvable.")
        parent_id = parent.parent_id
    for field in ("nom", "slug", "description", "couleur", "parent_id"):
        setattr(element, field, getattr(payload, field))
    db.commit()
    db.refresh(element)
    return element
