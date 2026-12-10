"""
code_douane_route.py
────────────────────
CRUD du Code des douanes (Titre > Chapitre > Article) + indexation Chroma.

Principe d'indexation : 1 article = 1 chunk, id Chroma stable "article:{id}".
  - le texte embeddé = hiérarchie ("Titre X — … > Chapitre Y — … > Article Z — …")
    suivie du contenu de l'article ;
  - upsert sur le même id : l'ancien vecteur est remplacé, jamais dupliqué ;
  - créer/modifier un article le (ré)indexe en tâche de fond ;
  - renommer un titre/chapitre (ou déplacer un chapitre/article) ré-indexe les
    articles concernés, car la hiérarchie fait partie du texte embeddé ;
  - un hash du texte embeddé évite de rappeler l'API d'embedding quand rien
    n'a changé ;
  - supprimer un article/chapitre/titre supprime les vecteurs correspondants ;
  - le champ "inclus" d'un chunk existant est conservé lors d'un ré-upsert.

Les chunks portent metadata["source"] = "Code des douanes" : la case RAG et
/rag/toggle-inclusion peuvent donc activer/désactiver tout le code d'un coup.
"""

import hashlib
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import selectinload, sessionmaker

from src.backend.db.database import db_dependency, engine
from src.backend.models.code_douane import ArticleDouane, ChapitreDouane, TitreDouane
from src.backend.models.user import User
from src.backend.routes.user_route import get_current_user
from src.backend.routes.rag_route import (
    _collection,
    _embed_texts_batched,
    _upsert_chroma_batched,
)
from src.backend.schemas.code_douane_schemas import (
    ArticleIn,
    ArticleIndexResult,
    ArticleOut,
    ChapitreIn,
    ChapitreOut,
    ReindexScheduled,
    TitreIn,
    TitreOut,
)

router = APIRouter(prefix="/code-douanes", tags=["code-douanes"])

SOURCE_NAME = "Code des douanes"
CHUNK_PREFIX = "article:"

# Session indépendante de la requête HTTP : les tâches de fond tournent après
# l'envoi de la réponse, quand la session injectée par db_dependency est déjà
# fermée.
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# ─── Construction du chunk ───────────────────────────────────────────────────
def _chunk_id(article_id: int) -> str:
    return f"{CHUNK_PREFIX}{article_id}"


def _chunk_payload(t: TitreDouane, c: ChapitreDouane, a: ArticleDouane) -> dict:
    """Texte embeddé + métadonnées + hash pour un article (même format que
    l'aperçu affiché dans ArticleIndexDialog côté frontend)."""
    article_label = f"Article {a.numero}" + (f" — {a.titre}" if a.titre else "")
    hierarchy = (
        f"Titre {t.numero} — {t.titre} > "
        f"Chapitre {c.numero} — {c.titre} > "
        f"{article_label}"
    )
    text = f"{hierarchy}\n\n{a.contenu}"
    citation = f"{SOURCE_NAME} — Article {a.numero}"
    digest = hashlib.sha256(f"{citation}\n{text}".encode("utf-8")).hexdigest()
    metadata = {
        "source": SOURCE_NAME,
        "citation": citation,  # utilisé par rag_retriever pour citer l'article
        "article_id": a.id,
        "chapitre_id": c.id,
        "titre_id": t.id,
        "article_numero": a.numero,
        "chunk_index": 1,
        "inclus": 1,
    }
    return {"text": text, "digest": digest, "metadata": metadata}


# ─── Indexation Chroma ───────────────────────────────────────────────────────
async def index_articles(article_ids: list[int], force: bool = False) -> int:
    """(Ré)indexe les articles donnés. Sans `force`, ignore ceux dont le hash
    du texte embeddé n'a pas changé. Retourne le nombre de chunks écrits.
    Lève une exception en cas d'échec (embedding, Chroma)."""
    ids = list(dict.fromkeys(article_ids))
    if not ids:
        return 0

    with SessionLocal() as db:
        rows = (
            db.query(ArticleDouane, ChapitreDouane, TitreDouane)
            .join(ChapitreDouane, ArticleDouane.chapitre_id == ChapitreDouane.id)
            .join(TitreDouane, ChapitreDouane.titre_id == TitreDouane.id)
            .filter(ArticleDouane.id.in_(ids))
            .all()
        )
        items = []
        for a, c, t in rows:
            payload = _chunk_payload(t, c, a)
            items.append({"article_id": a.id, "stored_hash": a.index_hash, **payload})

    todo = [it for it in items if force or it["stored_hash"] != it["digest"]]
    if not todo:
        return 0

    chunk_ids = [_chunk_id(it["article_id"]) for it in todo]
    texts = [it["text"] for it in todo]

    vectors = await _embed_texts_batched(texts)

    # Conserve le statut "inclus" d'un chunk déjà indexé (un admin a pu le
    # désactiver) : l'upsert écrase sinon les métadonnées par inclus=1.
    existing = _collection.get(ids=chunk_ids, include=["metadatas"])
    inclus_by_id = {
        cid: (meta or {}).get("inclus", 1)
        for cid, meta in zip(existing.get("ids", []), existing.get("metadatas") or [])
    }
    metadatas = []
    for it, cid in zip(todo, chunk_ids):
        meta = dict(it["metadata"])
        meta["inclus"] = inclus_by_id.get(cid, 1)
        metadatas.append(meta)

    _upsert_chroma_batched(chunk_ids, vectors, texts, metadatas)

    now = datetime.now()
    with SessionLocal() as db:
        for it in todo:
            article = db.get(ArticleDouane, it["article_id"])
            if article is not None:
                article.index_hash = it["digest"]
                article.indexed_at = now
        db.commit()

    return len(todo)


async def index_articles_safe(article_ids: list[int], force: bool = False) -> None:
    """Version tâche de fond : ne lève jamais (l'échec est loggé, l'article
    reste simplement marqué "non indexé" côté interface)."""
    try:
        written = await index_articles(article_ids, force=force)
        print(f"[code-douanes] {written} article(s) indexé(s) sur {len(article_ids)} demandé(s)")
    except Exception as e:
        print(f"[code-douanes] échec de l'indexation ({len(article_ids)} article(s)) : {e}")


def _delete_vectors(article_ids: list[int]) -> int:
    if not article_ids:
        return 0
    try:
        _collection.delete(ids=[_chunk_id(i) for i in article_ids])
        return len(article_ids)
    except Exception as e:
        print(f"[code-douanes] échec de la suppression des vecteurs : {e}")
        return 0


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
    up_to_date = a.index_hash is not None and a.index_hash == _chunk_payload(t, c, a)["digest"]
    return {
        "id": a.id,
        "chapitre_id": c.id,
        "numero": a.numero,
        "titre": a.titre,
        "contenu": a.contenu,
        "indexed": up_to_date,
        "indexed_at": a.indexed_at,
    }


def _chapitre_out(t: TitreDouane, c: ChapitreDouane) -> dict:
    return {
        "id": c.id,
        "titre_id": t.id,
        "numero": c.numero,
        "titre": c.titre,
        "description": c.description or "",
        "articles": [_article_out(t, c, a) for a in c.articles],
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
        .options(selectinload(TitreDouane.chapitres).selectinload(ChapitreDouane.articles))
        .order_by(TitreDouane.id.asc())
        .all()
    )
    return [_titre_out(t) for t in titres]


# ─── Titres ──────────────────────────────────────────────────────────────────
@router.post("/titres", response_model=TitreOut, status_code=201)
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


@router.put("/titres/{titre_id}", response_model=TitreOut)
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


@router.delete("/titres/{titre_id}")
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
@router.post("/chapitres", response_model=ChapitreOut, status_code=201)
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


@router.put("/chapitres/{chapitre_id}", response_model=ChapitreOut)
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


@router.delete("/chapitres/{chapitre_id}")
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


# ─── Articles ────────────────────────────────────────────────────────────────
def _article_response(db, article: ArticleDouane) -> dict:
    chapitre = db.get(ChapitreDouane, article.chapitre_id)
    titre = db.get(TitreDouane, chapitre.titre_id)
    return _article_out(titre, chapitre, article)


@router.post("/articles", response_model=ArticleOut, status_code=201)
def add_article(
    payload: ArticleIn,
    db: db_dependency,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    _load_chapitre_or_404(db, payload.chapitre_id)
    article = ArticleDouane(**payload.model_dump())
    db.add(article)
    db.commit()
    db.refresh(article)

    background_tasks.add_task(index_articles_safe, [article.id])
    return _article_response(db, article)


@router.put("/articles/{article_id}", response_model=ArticleOut)
def update_article(
    article_id: int,
    payload: ArticleIn,
    db: db_dependency,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    article = _load_article_or_404(db, article_id)
    _load_chapitre_or_404(db, payload.chapitre_id)  # l'article peut changer de chapitre

    for field, value in payload.model_dump().items():
        setattr(article, field, value)
    db.commit()
    db.refresh(article)

    # Même id Chroma "article:{id}" : l'upsert remplace l'ancien vecteur.
    background_tasks.add_task(index_articles_safe, [article.id])
    return _article_response(db, article)


@router.delete("/articles/{article_id}")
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
@router.post("/articles/{article_id}/index", response_model=ArticleIndexResult)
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


@router.post("/reindex", response_model=ReindexScheduled, status_code=202)
def reindex_stale_articles(
    db: db_dependency,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
):
    """Indexe en tâche de fond tous les articles dont le vecteur est absent
    ou périmé (utile pour l'indexation initiale du code existant). Les
    articles à jour sont ignorés grâce au hash."""
    ids = [row[0] for row in db.query(ArticleDouane.id).all()]
    if ids:
        background_tasks.add_task(index_articles_safe, ids)
    return {"scheduled": len(ids)}