from sqlalchemy import func
from src.backend.auth.permissions import require_permission
from src.backend.schemas.theme_schemas import DeleteThemesRequest, ThemeCreate, ThemeResponse
from fastapi import Depends, APIRouter, HTTPException
from src.backend.models import Theme, Texte_Theme
from src.backend.db.database import db_dependency

router = APIRouter()

@router.get("/themes", response_model=list[ThemeResponse])
def get_all_themes(db: db_dependency):
    themes = db.query(Theme).all()

    # Compteur direct (sans les textes des descendants), publié ou non.
    comptes = dict(
        db.query(Texte_Theme.theme_id, func.count(func.distinct(Texte_Theme.texte_id)))
        .filter(Texte_Theme.theme_id.isnot(None))
        .group_by(Texte_Theme.theme_id).all()
    )

    nodes: dict[int, ThemeResponse] = {
        theme.id: ThemeResponse(
            id=theme.id,
            nom=theme.nom,
            description=theme.description,
            slug=theme.slug,
            couleur=theme.couleur,
            parent_id=theme.parent_id,
            textes_concernes=comptes.get(theme.id, 0),
            sous_themes=[],
        )
        for theme in themes
    }

    roots: list[ThemeResponse] = []

    for theme in themes:
        if theme.parent_id is None:
            roots.append(nodes[theme.id])
        else:
            parent = nodes.get(theme.parent_id)
            if parent:
                parent.sous_themes.append(nodes[theme.id])

    return roots

@router.post("/add-theme", dependencies=[Depends(require_permission("page:themes"))])
def add_theme(theme: ThemeCreate, db: db_dependency):
    nouveau_theme = Theme(
        nom=theme.nom,
        description=theme.description,
        slug=theme.slug,
        couleur=theme.couleur,
        parent_id=theme.parent_id,
    )
    db.add(nouveau_theme)
    db.commit()
    db.refresh(nouveau_theme)
    return nouveau_theme

@router.delete("/delete-themes", dependencies=[Depends(require_permission("page:themes"))])
def delete_themes(payload: DeleteThemesRequest, db: db_dependency):
    ids = set(payload.ids)
    if not ids:
        raise HTTPException(status_code=400, detail="Aucun élément sélectionné.")
    elements = db.query(Theme).filter(Theme.id.in_(ids)).with_for_update().all()
    if len(elements) != len(ids):
        raise HTTPException(status_code=404, detail="Un ou plusieurs éléments sont introuvables.")

    # Ne jamais supprimer un élément encore référencé par un texte.
    utilisations = db.query(Texte_Theme.theme_id).filter(Texte_Theme.theme_id.in_(ids)).first()
    if utilisations:
        raise HTTPException(status_code=409, detail="Suppression impossible : des textes douaniers sont associés à cet élément.")

    # Les sous-éléments doivent être gérés explicitement pour préserver l'arbre.
    enfant = db.query(Theme.id).filter(Theme.parent_id.in_(ids), ~Theme.id.in_(ids)).first()
    if enfant:
        raise HTTPException(status_code=409, detail="Suppression impossible : cet élément possède des sous-éléments.")

    for element in elements:
        db.delete(element)
    db.commit()
    return {"message": f"{len(elements)} élément(s) supprimé(s)."}

@router.put("/update-theme/{theme_id}", dependencies=[Depends(require_permission("page:themes"))])
def update_theme(theme_id: int, theme: ThemeCreate, db: db_dependency):
    db_theme = db.query(Theme).filter(Theme.id == theme_id).first()

    if not db_theme:
        raise HTTPException(status_code=404, detail="Thème introuvable.")

    if theme.parent_id == theme_id:
        raise HTTPException(status_code=400, detail="Un thème ne peut pas être son propre parent.")
    parent_id = theme.parent_id
    visited = set()
    while parent_id is not None:
        if parent_id in visited or parent_id == theme_id:
            raise HTTPException(status_code=400, detail="Hiérarchie parent/enfant invalide.")
        visited.add(parent_id)
        parent = db.query(Theme).filter(Theme.id == parent_id).first()
        if parent is None:
            raise HTTPException(status_code=400, detail="Parent introuvable.")
        parent_id = parent.parent_id

    db_theme.nom = theme.nom
    db_theme.slug = theme.slug
    db_theme.description = theme.description
    db_theme.couleur = theme.couleur
    db_theme.parent_id = theme.parent_id

    db.commit()
    db.refresh(db_theme)
    return db_theme