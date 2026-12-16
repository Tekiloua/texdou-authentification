from src.backend.auth.permissions import require_permission
from src.backend.services.model_config_service import get_active_index
from src.backend.config import CHROMA_DIR
import sqlite3
import os
from fastapi import Depends, APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional
import math

router = APIRouter(prefix="/chroma", tags=["ChromaDB"])

# Chemin absolu résolu depuis l'emplacement de CE fichier,
# indépendamment du répertoire de travail au lancement de uvicorn.
_HERE = os.path.dirname(os.path.abspath(__file__))
CHROMA_DB_PATH = os.getenv(
    "CHROMA_DB_PATH",
    str(CHROMA_DIR / "chroma.sqlite3"),
)
# Normalise les ".." pour un affichage lisible dans les logs
CHROMA_DB_PATH = os.path.normpath(CHROMA_DB_PATH)


def get_chroma_connection():
    if not os.path.exists(CHROMA_DB_PATH):
        raise HTTPException(
            status_code=503,
            detail=f"Base ChromaDB introuvable : {CHROMA_DB_PATH}",
        )
    conn = sqlite3.connect(CHROMA_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# ── Modèles de réponse ────────────────────────────────────────────────────────

class ChunkItem(BaseModel):
    id: int
    embedding_id: str
    created_at: str
    document: Optional[str] = None
    chunk_index: Optional[int] = None
    source: Optional[str] = None
    markdown_path: Optional[str] = None
    pages: Optional[str] = None
    batch: Optional[str] = None
    # Statut d'inclusion dans la recherche RAG (metadata "inclus" côté
    # Chroma, 0 ou 1 — voir rag_route.py:set_inclus_for_source). Par défaut
    # à 1 pour les chunks anciens qui n'ont pas encore cette clé (voir
    # rag_route.py:_backfill_missing_inclus_field, qui les corrige de toute
    # façon au démarrage).
    inclus: int = 1


class PaginatedChunks(BaseModel):
    items: list[ChunkItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class CollectionInfo(BaseModel):
    id: str
    name: str
    dimension: Optional[int]
    total_embeddings: int


class StatsResponse(BaseModel):
    total_chunks: int
    total_sources: int
    collections: list[CollectionInfo]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _build_metadata_dict(rows) -> dict:
    """Transforme les lignes embedding_metadata en dict clé→valeur."""
    meta: dict = {}
    for row in rows:
        key = row["key"]
        value = (
            row["string_value"]
            or (str(row["int_value"]) if row["int_value"] is not None else None)
            or (str(row["float_value"]) if row["float_value"] is not None else None)
        )
        meta[key] = value
    return meta


# ── Routes ────────────────────────────────────────────────────────────────────

@router.get("/stats", dependencies=[Depends(require_permission("page:bdd-vectorielle"))], response_model=StatsResponse, summary="Statistiques globales")
def get_stats():
    conn = get_chroma_connection()
    try:
        cur = conn.cursor()

        active_name = get_active_index()[0]
        active_filter = "e.segment_id IN (SELECT s.id FROM segments s JOIN collections c ON s.collection = c.id WHERE c.name = ?)"
        cur.execute(f"SELECT COUNT(*) FROM embeddings e WHERE {active_filter}", (active_name,))
        total_chunks = cur.fetchone()[0]

        cur.execute(
            "SELECT COUNT(DISTINCT m.string_value) FROM embedding_metadata m JOIN embeddings e ON e.id = m.id JOIN segments s ON s.id = e.segment_id JOIN collections c ON c.id = s.collection WHERE m.key = 'source' AND c.name = ?", (active_name,)
        )
        total_sources = cur.fetchone()[0]

        cur.execute("SELECT id, name, dimension FROM collections")
        collections_raw = cur.fetchall()

        collections = []
        for col in collections_raw:
            if col["name"] != active_name:
                continue
            cur.execute("SELECT COUNT(*) FROM embeddings e JOIN segments s ON s.id = e.segment_id WHERE s.collection = ?", (col["id"],))
            count = cur.fetchone()[0]
            collections.append(
                CollectionInfo(
                    id=col["id"],
                    name=col["name"],
                    dimension=col["dimension"],
                    total_embeddings=count,
                )
            )

        return StatsResponse(
            total_chunks=total_chunks,
            total_sources=total_sources,
            collections=collections,
        )
    finally:
        conn.close()


@router.get("/chunks", dependencies=[Depends(require_permission("page:bdd-vectorielle"))], response_model=PaginatedChunks, summary="Liste paginée des chunks")
def get_chunks(
    page: int = Query(1, ge=1, description="Numéro de page"),
    page_size: int = Query(20, ge=1, le=100, description="Taille de la page"),
    source: Optional[str] = Query(None, description="Filtrer par nom de fichier source"),
    search: Optional[str] = Query(None, description="Recherche plein texte dans le contenu"),
):
    conn = get_chroma_connection()
    try:
        cur = conn.cursor()
        offset = (page - 1) * page_size

        base_query = "SELECT DISTINCT e.id, e.embedding_id, e.created_at FROM embeddings e"
        count_query = "SELECT COUNT(DISTINCT e.id) FROM embeddings e"
        joins = ""
        conditions = ["e.segment_id IN (SELECT s.id FROM segments s JOIN collections c ON c.id = s.collection WHERE c.name = ?)"]
        params: list = [get_active_index()[0]]

        if source:
            joins += " JOIN embedding_metadata em_src ON e.id = em_src.id AND em_src.key = 'source'"
            conditions.append("em_src.string_value LIKE ?")
            params.append(f"%{source}%")

        if search:
            joins += " JOIN embedding_fulltext_search_content efts ON e.id = efts.id"
            conditions.append("efts.c0 LIKE ?")
            params.append(f"%{search}%")

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        cur.execute(f"{count_query}{joins} {where_clause}", params)
        total = cur.fetchone()[0]

        cur.execute(
            f"{base_query}{joins} {where_clause} ORDER BY e.id LIMIT ? OFFSET ?",
            params + [page_size, offset],
        )
        rows = cur.fetchall()

        items: list[ChunkItem] = []
        for row in rows:
            cur.execute(
                "SELECT key, string_value, int_value, float_value FROM embedding_metadata WHERE id = ?",
                (row["id"],),
            )
            meta = _build_metadata_dict(cur.fetchall())
            items.append(
                ChunkItem(
                    id=row["id"],
                    embedding_id=row["embedding_id"],
                    created_at=row["created_at"],
                    document=meta.get("chroma:document"),
                    chunk_index=int(meta["chunk_index"]) if meta.get("chunk_index") else None,
                    source=meta.get("source"),
                    markdown_path=meta.get("markdown_path"),
                    pages=meta.get("pages"),
                    batch=meta.get("batch"),
                    inclus=int(meta["inclus"]) if meta.get("inclus") is not None else 1,
                )
            )

        return PaginatedChunks(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=math.ceil(total / page_size) if total > 0 else 1,
        )
    finally:
        conn.close()


@router.get("/chunks/{chunk_id}", dependencies=[Depends(require_permission("page:bdd-vectorielle"))], response_model=ChunkItem, summary="Détail d'un chunk")
def get_chunk(chunk_id: int):
    conn = get_chroma_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT e.id, e.embedding_id, e.created_at FROM embeddings e JOIN segments s ON s.id = e.segment_id JOIN collections c ON c.id = s.collection WHERE e.id = ? AND c.name = ?", (chunk_id, get_active_index()[0])
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Chunk introuvable")

        cur.execute(
            "SELECT key, string_value, int_value, float_value FROM embedding_metadata WHERE id = ?",
            (chunk_id,),
        )
        meta = _build_metadata_dict(cur.fetchall())

        return ChunkItem(
            id=row["id"],
            embedding_id=row["embedding_id"],
            created_at=row["created_at"],
            document=meta.get("chroma:document"),
            chunk_index=int(meta["chunk_index"]) if meta.get("chunk_index") else None,
            source=meta.get("source"),
            markdown_path=meta.get("markdown_path"),
            pages=meta.get("pages"),
            batch=meta.get("batch"),
            inclus=int(meta["inclus"]) if meta.get("inclus") is not None else 1,
        )
    finally:
        conn.close()


@router.get("/sources", dependencies=[Depends(require_permission("page:bdd-vectorielle"))], summary="Liste des sources distinctes")
def get_sources():
    conn = get_chroma_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT string_value AS source, COUNT(*) AS chunk_count
            FROM embedding_metadata m
            JOIN embeddings e ON e.id = m.id
            JOIN segments s ON s.id = e.segment_id
            JOIN collections c ON c.id = s.collection
            WHERE m.key = 'source' AND c.name = ?
            GROUP BY m.string_value
            ORDER BY m.string_value
            """, (get_active_index()[0],)
        )
        return [{"source": r["source"], "chunk_count": r["chunk_count"]} for r in cur.fetchall()]
    finally:
        conn.close()

# ── Nouvelle exploration par texte juridique (source SQL = Lexical) ───────────
from sqlalchemy.orm import Session
from sqlalchemy import or_
from src.backend.db.database import get_db
from src.backend.models.texte import Texte
from src.backend.rag.active_collection import active_collection, chroma_client


import asyncio
import uuid
import json
import re
from src.backend.models import Document, Texte_Document, Categorie, Statut, Theme, Texte_Theme
from src.backend.services.model_config_service import get_model, get_provider
from src.backend.routes.reindex_route import _start_lock


def _current():
    try:
        return active_collection()
    except Exception as exc:
        if exc.__class__.__name__ != "NotFoundError":
            raise
        return None


def _group(meta, cid):
    return str(meta.get("document_id") or (f"texte-{meta['texte_id']}" if meta.get("texte_id") is not None else meta.get("source") or cid))


def _rows(collection, include_documents=True):
    if collection is None:
        return []
    data = collection.get(include=["documents", "metadatas"] if include_documents else ["metadatas"])
    return [(cid, doc, meta or {}) for cid, doc, meta in zip(data["ids"], data.get("documents") or [None] * len(data["ids"]), data["metadatas"])]


def delete_origin_copies(ids):
    collection = _current()
    if collection is not None:
        wanted = {str(i) for i in ids}
        selected = [cid for cid, _, m in _rows(collection) if str(m.get("origin_text_id", m.get("texte_id"))) in wanted]
        if selected:
            collection.delete(ids=selected)


def _real_title(value, key):
    title = str(value or "").strip()
    return title if title and title != key and not re.fullmatch(r"texte[-_ ]?\d+", title, re.IGNORECASE) else None


@router.post("/adapter-metadonnees", dependencies=[Depends(require_permission("page:bdd-vectorielle"))])
async def adapter_metadonnees(db: Session = Depends(get_db)):
    async with _start_lock:
        collection = _current()
        count = 0
        for cid, _, m in _rows(collection):
            key = _group(m, cid)
            if m.get("document_id") and _real_title(m.get("titre"), key):
                continue
            meta = {**m, "document_id": key, "titre": m.get("titre") or m.get("source") or key}
            origin = m.get("origin_text_id") or m.get("texte_id")
            if origin is None:
                match = re.fullmatch(r"texte[-_ ]?(\d+)", key, re.IGNORECASE)
                origin = match.group(1) if match else None
            if origin is not None and str(origin).isdigit():
                texte = db.get(Texte, int(origin))
                meta["origin_text_id"] = str(origin)
                if texte is not None:
                    meta["titre"] = texte.titre or meta["titre"]
                    meta["numero"] = texte.numero or ""
                    files = db.query(Document).join(Texte_Document, Texte_Document.document_id == Document.id).filter(Texte_Document.texte_id == texte.id).all()
                    meta["pdf_references"] = json.dumps([{"nom": f.nom, "reference": f.chemin_fichier} for f in files], ensure_ascii=False)
            collection.update(ids=[cid], metadatas=[meta])
            count += 1
        return {"updated": count}


@router.get("/textes-indexes", dependencies=[Depends(require_permission("page:bdd-vectorielle"))])
def get_textes_indexes(search: str = ""):
    groups = {}
    for cid, _, meta in _rows(_current(), include_documents=False):
        key = _group(meta, cid)
        row = groups.setdefault(key, {"document_id": key, "titre": "Sans titre", "chunks": 0, "origin_text_id": None})
        title = _real_title(meta.get("titre"), key) or _real_title(meta.get("source"), key)
        if title and row["titre"] == "Sans titre":
            row["titre"] = title
        origin = meta.get("origin_text_id") or meta.get("texte_id")
        if origin is None:
            match = re.fullmatch(r"texte[-_ ]?(\d+)", key, re.IGNORECASE)
            origin = match.group(1) if match else None
        if origin is not None and str(origin).isdigit():
            row["origin_text_id"] = str(int(origin))
        row["chunks"] += 1
    return {"items": [r for r in groups.values() if search.casefold() in r["titre"].casefold()]}


@router.get("/textes-indexes/{document_id}/chunks", dependencies=[Depends(require_permission("page:bdd-vectorielle"))])
def get_texte_index_chunks(document_id: str):
    collection = _current()
    ids = [cid for cid, _, m in _rows(collection, include_documents=False) if _group(m, cid) == document_id]
    if not ids:
        return []
    data = collection.get(ids=ids, include=["documents", "metadatas"])
    return [{"id": cid, "document": doc, "metadata": m or {}} for cid, doc, m in zip(data["ids"], data["documents"], data["metadatas"])]


@router.delete("/textes-indexes/{document_id}", dependencies=[Depends(require_permission("page:bdd-vectorielle"))])
async def desindexer(document_id: str):
    async with _start_lock:
        collection = _current()
        ids = [cid for cid, _, m in _rows(collection) if _group(m, cid) == document_id]
        if not ids:
            raise HTTPException(404, "Document vectoriel introuvable")
        collection.delete(ids=ids)
        return {"deleted": len(ids)}


@router.post("/initialiser-textes", dependencies=[Depends(require_permission("page:bdd-vectorielle"))])
def initialiser_collection_textes():
    collection = chroma_client().get_or_create_collection(name=get_active_index()[0])
    return {"collection": collection.name, "chunks": collection.count()}


@router.post("/textes-indexes/{texte_id}/index", dependencies=[Depends(require_permission("page:bdd-vectorielle")), Depends(require_permission("page:textes"))])
async def indexer_texte_individuellement(texte_id: int, db: Session = Depends(get_db)):
    from src.backend.routes.rag_route import _chunk_with_llm, _html_to_plain_text, _embed_texts_batched
    async with _start_lock:
        texte = db.get(Texte, texte_id)
        if texte is None:
            raise HTTPException(404, "Texte introuvable")
        plain = _html_to_plain_text(texte.contenu_html or "")
        if not plain.strip() or plain.strip().lower() == "vide":
            raise HTTPException(422, "Contenu vide")
        collection = chroma_client().get_or_create_collection(name=get_active_index()[0])
        old = [(cid, m) for cid, _, m in _rows(collection) if str(m.get("origin_text_id", m.get("texte_id"))) == str(texte_id)]
        key = _group(old[0][1], old[0][0]) if old else str(uuid.uuid4())
        files = db.query(Document).join(Texte_Document, Texte_Document.document_id == Document.id).filter(Texte_Document.texte_id == texte_id).all()
        cat = db.get(Categorie, texte.categorie_id)
        stat = db.get(Statut, texte.statut_id)
        themes = db.query(Theme.nom).join(Texte_Theme, Texte_Theme.theme_id == Theme.id).filter(Texte_Theme.texte_id == texte_id).all()
        meta = {"document_id": key, "origin_text_id": str(texte_id), "titre": texte.titre or "Sans titre", "numero": texte.numero or "", "categorie": cat.nom if cat else "", "statut": stat.nom if stat else "", "themes": json.dumps([t[0] for t in themes], ensure_ascii=False), "pdf_references": json.dumps([{"nom": f.nom, "reference": f.chemin_fichier} for f in files], ensure_ascii=False), "source_type": "lexical", "source": texte.titre or key, "embedding_model": get_model("embedding"), "embedding_provider": get_provider("embedding")}
        # Toutes les métadonnées sont déjà matérialisées.
        db.close()
        chunks = await _chunk_with_llm(plain)
        if not chunks:
            raise HTTPException(422, "Aucun chunk")
        embeddings = await _embed_texts_batched(chunks)
        ids = [str(uuid.uuid4()) for _ in chunks]
        try:
            collection.add(ids=ids, documents=chunks, embeddings=embeddings, metadatas=[{**meta, "chunk_index": i+1, "total_chunks": len(chunks)} for i in range(len(chunks))])
        except Exception:
            collection.delete(ids=ids)
            raise
        if old:
            collection.delete(ids=[cid for cid, _ in old])
        return {"document_id": key, "chunks_indexed": len(chunks)}


@router.get("/textes-catalogue", dependencies=[Depends(require_permission("page:bdd-vectorielle")), Depends(require_permission("page:textes"))])
def get_textes_catalogue(db: Session = Depends(get_db)):
    return [{"id": str(t.id), "titre": t.titre or "Sans titre"} for t in db.query(Texte.id, Texte.titre).order_by(Texte.id).all()]
