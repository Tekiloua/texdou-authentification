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


@router.get("/textes-indexes", dependencies=[Depends(require_permission("page:bdd-vectorielle"))])
def get_textes_indexes(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str = Query("", max_length=200),
    indexation: str = Query("tous", pattern="^(tous|indexes|non_indexes)$"),
    inclusion: str = Query("tous", pattern="^(tous|inclus|exclus)$"),
    db: Session = Depends(get_db),
):
    """Liste paginée des textes SQL, filtrée par l'état réel de ChromaDB.

    Le filtrage est réalisé AVANT la pagination pour des compteurs cohérents.
    Les articles du Code des douanes (sans texte_id) ne sont pas confondus
    avec les textes Lexical.
    """
    query = db.query(Texte)
    if search.strip():
        needle = f"%{search.strip()}%"
        query = query.filter(or_(Texte.titre.ilike(needle), Texte.numero.ilike(needle)))

    try:
        collection = active_collection()
    except Exception as exc:
        if exc.__class__.__name__ != "NotFoundError":
            raise
        collection = None
    # Une seule lecture ChromaDB : évite une requête par ligne SQL.
    data = collection.get(include=["metadatas"]) if collection is not None else {}
    stats = {}
    for meta in data.get("metadatas") or []:
        if not meta or meta.get("source_type") != "lexical":
            continue
        try:
            texte_id = int(meta["texte_id"])
        except (KeyError, TypeError, ValueError):
            continue
        entry = stats.setdefault(texte_id, {"chunks": 0, "included": 0})
        entry["chunks"] += 1
        if meta.get("inclus", 1) not in (0, "0", False):
            entry["included"] += 1

    # On récupère les identifiants SQL correspondant à la recherche pour
    # appliquer les critères vectoriels AVANT offset/limit.
    matched_ids = [id_ for (id_,) in query.order_by(Texte.id.desc()).with_entities(Texte.id).all()]
    filtered_ids = []
    for texte_id in matched_ids:
        entry = stats.get(texte_id, {"chunks": 0, "included": 0})
        indexed = entry["chunks"] > 0
        included = entry["included"] > 0
        if indexation == "indexes" and not indexed:
            continue
        if indexation == "non_indexes" and indexed:
            continue
        # Une inclusion RAG n'a de sens que pour des textes indexés.
        if inclusion == "inclus" and not (indexed and included):
            continue
        if inclusion == "exclus" and not (indexed and not included):
            continue
        filtered_ids.append(texte_id)

    total = len(filtered_ids)
    page_ids = filtered_ids[(page - 1) * page_size:page * page_size]
    if page_ids:
        by_id = {texte.id: texte for texte in db.query(Texte).filter(Texte.id.in_(page_ids)).all()}
    else:
        by_id = {}
    rows = []
    for texte_id in page_ids:
        texte = by_id.get(texte_id)
        if texte is None:
            continue
        entry = stats.get(texte_id, {"chunks": 0, "included": 0})
        rows.append({
            "texte_id": texte_id,
            "titre": texte.titre,
            "numero": texte.numero,
            "chunks": entry["chunks"],
            "indexed": entry["chunks"] > 0,
            "inclus": entry["included"] > 0,
        })
    return {"items": rows, "total": total, "page": page, "page_size": page_size,
            "total_pages": max(1, math.ceil(total / page_size)), "collection": collection.name if collection is not None else get_active_index()[0],
            "collection_exists": collection is not None,
            "sql_total": db.query(Texte).count()}


@router.get("/textes-indexes/{texte_id}/chunks", dependencies=[Depends(require_permission("page:bdd-vectorielle"))])
def get_texte_index_chunks(texte_id: int, db: Session = Depends(get_db)):
    if db.get(Texte, texte_id) is None:
        raise HTTPException(status_code=404, detail="Texte introuvable")
    try:
        collection = active_collection()
    except Exception as exc:
        if exc.__class__.__name__ != "NotFoundError":
            raise
        return []
    data = collection.get(where={"texte_id": texte_id}, include=["documents", "metadatas"])
    rows = []
    for id_, content, meta in zip(data.get("ids") or [], data.get("documents") or [], data.get("metadatas") or []):
        meta = meta or {}
        if meta.get("source_type") != "lexical":
            continue
        rows.append({"id": id_, "document": content, "chunk_index": meta.get("chunk_index"),
                     "metadata": meta})
    return sorted(rows, key=lambda row: row.get("chunk_index") or 0)


@router.post("/initialiser-textes", dependencies=[Depends(require_permission("page:bdd-vectorielle"))])
def initialiser_collection_textes(db: Session = Depends(get_db)):
    """Initialisation manuelle vide, uniquement quand aucun texte SQL n'existe."""
    if db.query(Texte).count() > 0:
        raise HTTPException(409, "Des textes existent : indexe-les individuellement ou reconstruis l'index.")
    collection = chroma_client().get_or_create_collection(name=get_active_index()[0])
    return {"collection": collection.name, "chunks": collection.count()}


@router.post("/textes-indexes/{texte_id}/index", dependencies=[Depends(require_permission("page:bdd-vectorielle"))])
async def indexer_texte_individuellement(texte_id: int, db: Session = Depends(get_db)):
    """Restauration sélective après suppression Chroma, sans les PDF/images.
    Ne lance jamais l'indexation des autres textes PostgreSQL.
    """
    from src.backend.routes.rag_route import sync_texte_vectors, _snapshot_texte_vectors, _restore_texte_vectors
    texte = db.get(Texte, texte_id)
    if texte is None:
        raise HTTPException(404, "Texte introuvable")
    collection_name = get_active_index()[0]
    client = chroma_client()
    created = False
    try:
        collection = client.get_collection(name=collection_name)
    except Exception as exc:
        if exc.__class__.__name__ != "NotFoundError":
            raise
        collection = client.get_or_create_collection(name=collection_name)
        created = True
    snapshot = _snapshot_texte_vectors(texte_id)
    previous = snapshot.get("metadatas") or []
    inclus = 0 if previous and all((m or {}).get("inclus", 1) == 0 for m in previous) else 1
    try:
        result = await sync_texte_vectors(texte_id, texte.contenu_html, [], None,
                                          replace=True, inclus=inclus)
        return {"texte_id": texte_id, "chunks_indexed": result.get("chunks_indexed", 0),
                "collection_recreated": created}
    except Exception as exc:
        try:
            _restore_texte_vectors(texte_id, snapshot)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Impossible de restaurer les anciens vecteurs")
        raise HTTPException(502, f"Échec de l'indexation du texte {texte_id}: {exc}") from exc
