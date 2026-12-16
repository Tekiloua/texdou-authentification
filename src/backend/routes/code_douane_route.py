from src.backend.auth.permissions import require_permission
"""CRUD et indexation du Code des douanes dans une collection indépendante.
Chaque article constitue un seul chunk, sans subdivision.
Les hashes SQL doivent être corroborés par les vecteurs réellement présents.
"""

import hashlib
import logging
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import selectinload, sessionmaker

from src.backend.db.database import db_dependency, engine
from src.backend.models.code_douane import ArticleDouane, ChapitreDouane, SectionDouane, TitreDouane
from src.backend.models.user import User
from src.backend.routes.user_route import get_current_user
from src.backend.routes.rag_route import (
    _embed_texts_batched,
)
from src.backend.rag.code_collection import code_collection, CODE_COLLECTION_NAME
from src.backend.schemas.code_douane_schemas import (
    ArticleIn,
    ArticleIndexResult,
    ArticleOut,
    ChapitreIn,
    ChapitreOut,
    SectionIn,
    SectionOut,
    ReindexScheduled,
    TitreIn,
    TitreOut,
)

router = APIRouter(prefix="/code-douanes", tags=["code-douanes"])
logger = logging.getLogger(__name__)

SOURCE_NAME = "Code des douanes"
CHUNK_PREFIX = "article:"

# Session indépendante de la requête HTTP : les tâches de fond tournent après
# l'envoi de la réponse, quand la session injectée par db_dependency est déjà
# fermée.
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# ─── Construction du chunk ───────────────────────────────────────────────────
def _chunk_id(article_id: int, chunk_index: int = 1) -> str:
    return f"{CHUNK_PREFIX}{article_id}:chunk:{chunk_index}"


def _chunk_payload(t: TitreDouane, c: ChapitreDouane, a: ArticleDouane, section: SectionDouane | None = None) -> dict:
    article_label = f"Article {a.numero}" + (f" — {a.titre}" if a.titre else "")
    section = section if section is not None else a.section_parent
    section_path = f"Section {section.numero} — {section.titre} > " if section else ""
    hierarchy = (f"Titre {t.numero} — {t.titre} > "
                 f"Chapitre {c.numero} — {c.titre} > {section_path}{article_label}")
    citation = f"{SOURCE_NAME} — Article {a.numero}"
    digest = hashlib.sha256(f"{citation}\n{hierarchy}\n{a.contenu or ''}".encode("utf-8")).hexdigest()
    # Un article juridique est une unité indivisible : aucune coupure de son contenu.
    chunk = {
        "id": _chunk_id(a.id),
        "text": f"{hierarchy}\n\n{a.contenu or ''}",
        "metadata": {
            "source": SOURCE_NAME,
            "citation": citation,
            "source_type": "code_douanes",
            "article_id": a.id,
            "chapitre_id": c.id,
            "titre_id": t.id,
            "section_id": section.id if section else -1,
            "article_numero": str(a.numero),
            "chunk_index": 1,
            "inclus": 1,
        },
    }
    return {"text": chunk["text"], "chunks": [chunk],
            "digest": digest, "metadata": chunk["metadata"]}


def _article_is_indexed(article_id: int, digest: str, stored_hash: str | None,
                        expected_count: int) -> bool:
    if not stored_hash or stored_hash != digest:
        return False
    collection = code_collection()
    if collection is None:
        return False
    data = collection.get(where={"article_id": article_id}, include=["metadatas"])
    metas = data.get("metadatas") or []
    return (data.get("ids") == [_chunk_id(article_id)]
            and len(metas) == expected_count
            and all((meta or {}).get("source_type") == "code_douanes" for meta in metas))


# ─── Indexation Chroma ───────────────────────────────────────────────────────
async def index_articles(article_ids: list[int], force: bool = False) -> int:
    """Réindexe uniquement les articles demandés, dans la collection du Code.
    Le hash SQL seul ne suffit jamais à garantir la présence des vecteurs.
    """
    ids = list(dict.fromkeys(article_ids))
    if not ids:
        return 0
    with SessionLocal() as db:
        # Trois entités retournées = trois variables déballées ci-dessous.
        # La section est facultative et chargée via la relation de l'article.
        rows = (db.query(ArticleDouane, ChapitreDouane, TitreDouane)
                .join(ChapitreDouane, ArticleDouane.chapitre_id == ChapitreDouane.id)
                .join(TitreDouane, ChapitreDouane.titre_id == TitreDouane.id)
                .options(selectinload(ArticleDouane.section_parent))
                .filter(ArticleDouane.id.in_(ids)).all())
        items = []
        for a, c, t in rows:
            payload = _chunk_payload(t, c, a)
            items.append({"article_id": a.id, "stored_hash": a.index_hash, **payload})

    # Créer la collection uniquement lors d'une écriture explicite.
    collection = code_collection(create=True)
    written = 0
    for item in items:
        article_id = item["article_id"]
        chunks = item["chunks"]
        old = collection.get(where={"article_id": article_id}, include=["metadatas"])
        old_ids = old.get("ids") or []
        old_inclus = 0 if old_ids and all((m or {}).get("inclus", 1) == 0 for m in old.get("metadatas") or []) else 1
        expected_ids = [ch["id"] for ch in chunks]
        if (not force and item["stored_hash"] == item["digest"]
                and set(old_ids) == set(expected_ids)
                and all((m or {}).get("source_type") == "code_douanes"
                        for m in old.get("metadatas") or [])):
            continue
        vectors = await _embed_texts_batched([ch["text"] for ch in chunks])
        for pos in range(0, len(chunks), 30):
            batch = chunks[pos:pos+30]
            collection.upsert(
                ids=[ch["id"] for ch in batch],
                embeddings=vectors[pos:pos+30],
                documents=[ch["text"] for ch in batch],
                metadatas=[{**ch["metadata"], "inclus": old_inclus} for ch in batch],
            )
        stale = list(set(old_ids) - set(expected_ids))
        if stale:
            collection.delete(ids=stale)
        with SessionLocal() as db:
            article = db.get(ArticleDouane, article_id)
            if article is not None:
                article.index_hash = item["digest"]
                article.indexed_at = datetime.now()
                db.commit()
        written += len(chunks)
    return written


async def index_articles_safe(article_ids: list[int], force: bool = False) -> None:
    """Version tâche de fond : ne lève jamais (l'échec est loggé, l'article
    reste simplement marqué "non indexé" côté interface)."""
    try:
        written = await index_articles(article_ids, force=force)
        logger.info("[code-douanes] %s chunk(s) indexé(s) sur %s article(s) demandé(s)", written, len(article_ids))
    except Exception:
        logger.exception("[code-douanes] échec de l'indexation de %s article(s)", len(article_ids))


def _delete_vectors(article_ids: list[int]) -> int:
    collection = code_collection()
    if collection is None or not article_ids:
        return 0
    deleted = 0
    for article_id in article_ids:
        ids = collection.get(where={"article_id": article_id}).get("ids") or []
        if ids:
            collection.delete(ids=ids)
            deleted += len(ids)
    return deleted


def _article_ids_of_titre(db, titre_id: int) -> list[int]:
    return [
        row[0]
        for row in db.query(ArticleDouane.id)
        .join(ChapitreDouane, ArticleDouane.chapitre_id == ChapitreDouane.id)
        .filter(ChapitreDouane.titre_id == titre_id)
        .all()
    ]


def _article_ids_of_chapitre(db, chapitre_id: int) -> list[int]:
    return [
        row[0]
        for row in db.query(ArticleDouane.id)
        .filter(ArticleDouane.chapitre_id == chapitre_id)
        .all()
    ]


# ─── Sérialisation ───────────────────────────────────────────────────────────
def _article_out(t: TitreDouane, c: ChapitreDouane, a: ArticleDouane) -> dict:
    payload = _chunk_payload(t, c, a)
    up_to_date = _article_is_indexed(a.id, payload["digest"], a.index_hash, len(payload["chunks"]))
    return {
        "id": a.id,
        "chapitre_id": c.id,
        "section_id": a.section_id,
        "numero": a.numero,
        "titre": a.titre,
        "contenu": a.contenu,
        "indexed": up_to_date,
        "indexed_at": a.indexed_at,
    }


def _section_out(t: TitreDouane, c: ChapitreDouane, sec: SectionDouane) -> dict:
    return {"id": sec.id, "chapitre_id": c.id, "numero": sec.numero,
            "titre": sec.titre, "description": sec.description or "",
            "articles": [_article_out(t, c, a) for a in sec.articles]}


def _chapitre_out(t: TitreDouane, c: ChapitreDouane) -> dict:
    return {
        "id": c.id,
        "titre_id": t.id,
        "numero": c.numero,
        "titre": c.titre,
        "description": c.description or "",
        "articles": [_article_out(t, c, a) for a in c.articles if a.section_id is None],
        "sections": [_section_out(t, c, sec) for sec in c.sections],
    }


def _titre_out(t: TitreDouane) -> dict:
    return {
        "id": t.id,
        "numero": t.numero,
        "titre": t.titre,
        "description": t.description or "",
        "chapitres": [_chapitre_out(t, c) for c in t.chapitres],
    }


def _load_titre_or_404(db, titre_id: int) -> TitreDouane:
    titre = db.get(TitreDouane, titre_id)
    if not titre:
        raise HTTPException(status_code=404, detail="Titre introuvable")
    return titre


def _load_chapitre_or_404(db, chapitre_id: int) -> ChapitreDouane:
    chapitre = db.get(ChapitreDouane, chapitre_id)
    if not chapitre:
        raise HTTPException(status_code=404, detail="Chapitre introuvable")
    return chapitre


def _load_section_or_404(db, section_id: int) -> SectionDouane:
    section = db.get(SectionDouane, section_id)
    if section is None:
        raise HTTPException(status_code=404, detail="Section introuvable")
    return section


def _validate_section(db, chapitre_id: int, section_id: int | None) -> None:
    if section_id is not None:
        section = _load_section_or_404(db, section_id)
        if section.chapitre_id != chapitre_id:
            raise HTTPException(status_code=422, detail="La section doit appartenir au chapitre de l'article")


def _load_article_or_404(db, article_id: int) -> ArticleDouane:
    article = db.get(ArticleDouane, article_id)
    if not article:
        raise HTTPException(status_code=404, detail="Article introuvable")
    return article


# ─── Lecture : arborescence complète ─────────────────────────────────────────
@router.get("", response_model=list[TitreOut])
def get_code_douanes(db: db_dependency):
    titres = (
        db.query(TitreDouane)
        .options(selectinload(TitreDouane.chapitres).selectinload(ChapitreDouane.articles),
                 selectinload(TitreDouane.chapitres).selectinload(ChapitreDouane.sections).selectinload(SectionDouane.articles))
        .order_by(TitreDouane.id.asc())
        .all()
    )
    return [_titre_out(t) for t in titres]


# ─── Titres ──────────────────────────────────────────────────────────────────
@router.post("/titres", dependencies=[Depends(require_permission("page:code-douanes"))], response_model=TitreOut, status_code=201)
def add_titre(
    payload: TitreIn,
    db: db_dependency,
    current_user: User = Depends(get_current_user),
):
    titre = TitreDouane(**payload.model_dump())
    db.add(titre)
    db.commit()
    db.refresh(titre)
    return _titre_out(titre)


@router.put("/titres/{titre_id}", dependencies=[Depends(require_permission("page:code-douanes"))], response_model=TitreOut)
def update_titre(
    titre_id: int,
    payload: TitreIn,
    db: db_dependency,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    titre = _load_titre_or_404(db, titre_id)
    for field, value in payload.model_dump().items():
        setattr(titre, field, value)
    db.commit()
    db.refresh(titre)

    # La hiérarchie est dans le texte embeddé : le hash décide quels articles
    # ont réellement besoin d'un nouvel embedding (rien si seule la
    # description a changé).
    article_ids = _article_ids_of_titre(db, titre_id)
    if article_ids:
        background_tasks.add_task(index_articles_safe, article_ids)

    return _titre_out(titre)


@router.delete("/titres/{titre_id}", dependencies=[Depends(require_permission("page:code-douanes"))])
def delete_titre(
    titre_id: int,
    db: db_dependency,
    current_user: User = Depends(get_current_user),
):
    titre = _load_titre_or_404(db, titre_id)
    article_ids = _article_ids_of_titre(db, titre_id)
    db.delete(titre)  # chapitres et articles : ON DELETE CASCADE
    db.commit()
    return {"deleted": 1, "vectors_deleted": _delete_vectors(article_ids)}


# ─── Chapitres ───────────────────────────────────────────────────────────────
@router.post("/chapitres", dependencies=[Depends(require_permission("page:code-douanes"))], response_model=ChapitreOut, status_code=201)
def add_chapitre(
    payload: ChapitreIn,
    db: db_dependency,
    current_user: User = Depends(get_current_user),
):
    titre = _load_titre_or_404(db, payload.titre_id)
    chapitre = ChapitreDouane(**payload.model_dump())
    db.add(chapitre)
    db.commit()
    db.refresh(chapitre)
    return _chapitre_out(titre, chapitre)


@router.put("/chapitres/{chapitre_id}", dependencies=[Depends(require_permission("page:code-douanes"))], response_model=ChapitreOut)
def update_chapitre(
    chapitre_id: int,
    payload: ChapitreIn,
    db: db_dependency,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    chapitre = _load_chapitre_or_404(db, chapitre_id)
    titre = _load_titre_or_404(db, payload.titre_id)  # le chapitre peut changer de titre

    for field, value in payload.model_dump().items():
        setattr(chapitre, field, value)
    db.commit()
    db.refresh(chapitre)

    article_ids = _article_ids_of_chapitre(db, chapitre_id)
    if article_ids:
        background_tasks.add_task(index_articles_safe, article_ids)

    return _chapitre_out(titre, chapitre)


@router.delete("/chapitres/{chapitre_id}", dependencies=[Depends(require_permission("page:code-douanes"))])
def delete_chapitre(
    chapitre_id: int,
    db: db_dependency,
    current_user: User = Depends(get_current_user),
):
    chapitre = _load_chapitre_or_404(db, chapitre_id)
    article_ids = _article_ids_of_chapitre(db, chapitre_id)
    db.delete(chapitre)  # articles : ON DELETE CASCADE
    db.commit()
    return {"deleted": 1, "vectors_deleted": _delete_vectors(article_ids)}


# ─── Sections (facultatives sous les chapitres) ──────────────────────────────
@router.post("/sections", dependencies=[Depends(require_permission("page:code-douanes"))], response_model=SectionOut, status_code=201)
def add_section(payload: SectionIn, db: db_dependency, current_user: User = Depends(get_current_user)):
    chapitre = _load_chapitre_or_404(db, payload.chapitre_id)
    section = SectionDouane(**payload.model_dump())
    db.add(section)
    db.commit()
    db.refresh(section)
    titre = db.get(TitreDouane, chapitre.titre_id)
    return _section_out(titre, chapitre, section)


@router.put("/sections/{section_id}", dependencies=[Depends(require_permission("page:code-douanes"))], response_model=SectionOut)
def update_section(section_id: int, payload: SectionIn, db: db_dependency,
                   background_tasks: BackgroundTasks, current_user: User = Depends(get_current_user)):
    section = _load_section_or_404(db, section_id)
    chapitre = _load_chapitre_or_404(db, payload.chapitre_id)
    for field, value in payload.model_dump().items():
        setattr(section, field, value)
    # Les articles de la section doivent toujours appartenir au même chapitre.
    for article in section.articles:
        article.chapitre_id = payload.chapitre_id
    db.commit()
    db.refresh(section)
    ids = [a.id for a in section.articles]
    if ids:
        background_tasks.add_task(index_articles_safe, ids)
    titre = db.get(TitreDouane, chapitre.titre_id)
    return _section_out(titre, chapitre, section)


@router.delete("/sections/{section_id}", dependencies=[Depends(require_permission("page:code-douanes"))])
def delete_section(section_id: int, db: db_dependency, background_tasks: BackgroundTasks,
                   current_user: User = Depends(get_current_user)):
    section = _load_section_or_404(db, section_id)
    # Pas de suppression des articles : ils deviennent des enfants directs du chapitre.
    ids = [a.id for a in section.articles]
    for article in section.articles:
        article.section_id = None
    db.flush()
    db.delete(section)
    db.commit()
    if ids:
        background_tasks.add_task(index_articles_safe, ids)
    return {"deleted": 1, "articles_detached": len(ids)}


# ─── Articles ────────────────────────────────────────────────────────────────
def _article_response(db, article: ArticleDouane) -> dict:
    chapitre = db.get(ChapitreDouane, article.chapitre_id)
    titre = db.get(TitreDouane, chapitre.titre_id)
    return _article_out(titre, chapitre, article)


@router.post("/articles", dependencies=[Depends(require_permission("page:code-douanes"))], response_model=ArticleOut, status_code=201)
def add_article(
    payload: ArticleIn,
    db: db_dependency,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    _load_chapitre_or_404(db, payload.chapitre_id)
    _validate_section(db, payload.chapitre_id, payload.section_id)
    article = ArticleDouane(**payload.model_dump())
    db.add(article)
    db.commit()
    db.refresh(article)

    background_tasks.add_task(index_articles_safe, [article.id])
    return _article_response(db, article)


@router.put("/articles/{article_id}", dependencies=[Depends(require_permission("page:code-douanes"))], response_model=ArticleOut)
def update_article(
    article_id: int,
    payload: ArticleIn,
    db: db_dependency,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    article = _load_article_or_404(db, article_id)
    _load_chapitre_or_404(db, payload.chapitre_id)  # l'article peut changer de chapitre
    _validate_section(db, payload.chapitre_id, payload.section_id)

    for field, value in payload.model_dump().items():
        setattr(article, field, value)
    db.commit()
    db.refresh(article)

    # Même id Chroma "article:{id}" : l'upsert remplace l'ancien vecteur.
    background_tasks.add_task(index_articles_safe, [article.id])
    return _article_response(db, article)


@router.delete("/articles/{article_id}", dependencies=[Depends(require_permission("page:code-douanes"))])
def delete_article(
    article_id: int,
    db: db_dependency,
    current_user: User = Depends(get_current_user),
):
    article = _load_article_or_404(db, article_id)
    db.delete(article)
    db.commit()
    return {"deleted": 1, "vectors_deleted": _delete_vectors([article_id])}


# ─── Indexation manuelle ─────────────────────────────────────────────────────
@router.post("/articles/{article_id}/index", dependencies=[Depends(require_permission("page:code-douanes"))], response_model=ArticleIndexResult)
async def index_article_now(
    article_id: int,
    db: db_dependency,
    current_user: User = Depends(get_current_user),
):
    """Ré-indexation forcée (bouton "Réindexer" de l'interface). Synchrone :
    la réponse n'arrive qu'une fois le vecteur écrit, et une erreur
    d'embedding/Chroma est renvoyée au client (502)."""
    article = _load_article_or_404(db, article_id)
    chunk_text_len = len(article.contenu or "")
    db.close()

    try:
        await index_articles([article_id], force=True)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Échec de l'indexation : {e}")

    with SessionLocal() as s:
        fresh = s.get(ArticleDouane, article_id)
        chapitre = s.get(ChapitreDouane, fresh.chapitre_id)
        titre = s.get(TitreDouane, chapitre.titre_id)
        text = _chunk_payload(titre, chapitre, fresh)["text"]

    return {
        "article_id": article_id,
        "chunk_id": _chunk_id(article_id),
        "indexed": True,
        "characters": len(text) if text else chunk_text_len,
        "tokens_estimate": -(-len(text) // 4),  # même heuristique que le dialog (~4 car./token)
    }


@router.post("/reindex", dependencies=[Depends(require_permission("page:code-douanes"))], response_model=ReindexScheduled, status_code=202)
def reindex_stale_articles(
    db: db_dependency,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    """Reconstruit en tâche de fond les vecteurs de tous les articles du Code,
    sans modifier ni solliciter la collection active des textes Lexical."""
    ids = [row[0] for row in db.query(ArticleDouane.id).all()]
    if ids:
        background_tasks.add_task(index_articles_safe, ids, True)
    return {"scheduled": len(ids)}

@router.get("/index/status", dependencies=[Depends(require_permission("page:code-douanes"))])
def code_index_status(db: db_dependency):
    collection = code_collection()
    return {"collection": CODE_COLLECTION_NAME, "exists": collection is not None,
            "chunks": collection.count() if collection is not None else 0,
            "articles": db.query(ArticleDouane).count()}
