"""TEXDOU : recherche ChromaDB dans les collections Lexical et Code, classement RRF.
Chaque collection est consultée indépendamment. Les versions techniques
anciennes de l'index Lexical ne sont jamais interrogées.
"""
import logging
from fastapi import HTTPException
from src.backend.services.model_transport import request_usage, vectors
from src.backend.rag.active_collection import active_collection
from src.backend.rag.code_collection import code_collection, CODE_COLLECTION_NAME

logger = logging.getLogger(__name__)
CANDIDATES_PER_COLLECTION = 3
FINAL_TOP_K = 6


async def _embed_query(query: str) -> list[float]:
    response = await request_usage("embedding", {"input": [query]}, timeout=60)
    return vectors(response, 1)[0]


def _retrieve_collection(collection, embedding, name: str, *, lexical_only: bool = False) -> list[dict]:
    if collection is None or collection.count() == 0:
        return []
    result = collection.query(query_embeddings=[embedding],
                              n_results=min(CANDIDATES_PER_COLLECTION, collection.count()),
                              **({} if lexical_only else {"where": {"inclus": 1}}),
                              include=["documents", "metadatas", "distances"])
    hits = []
    for rank, (cid, doc, meta, distance) in enumerate(zip(
        result["ids"][0], result["documents"][0],
        result["metadatas"][0], result["distances"][0]), 1):
        meta = meta or {}
        hits.append({"id": cid, "text": doc, "source": meta.get("citation") or meta.get("titre") or meta.get("source", "inconnu"),
                     "collection": name, "rank": rank, "distance": distance})
    return hits


def _rrf(candidates: list[dict]) -> list[dict]:
    # Classement RRF : ne compare jamais les distances entre collections.
    return sorted(candidates, key=lambda x: (1 / (60 + x["rank"]), -x["rank"]), reverse=True)


async def retrieve_context(query: str, n_results: int = FINAL_TOP_K) -> list[dict]:
    try:
        lexical = active_collection()
    except Exception as exc:
        if exc.__class__.__name__ != "NotFoundError":
            raise
        lexical = None
    code = code_collection()
    if lexical is None and code is None:
        raise HTTPException(status_code=503, detail="Base vectorielle non initialisée : initialise l'index Lexical ou celui du Code des douanes.")
    if lexical is None or code is None:
        logger.warning("RAG partiel : collection manquante (textes=%s, code=%s)", lexical is not None, code is not None)
    embedding = await _embed_query(query)
    chunks = []
    failed_collections: list[str] = []
    for collection, name, only_lexical in (
        (lexical, "textes_juridiques", True),
        (code, CODE_COLLECTION_NAME, False),
    ):
        try:
            chunks.extend(_retrieve_collection(collection, embedding, name, lexical_only=only_lexical))
        except Exception:
            logger.exception("Échec de recherche dans %s; poursuite dans l'autre collection", name)
            failed_collections.append(name)
    if not chunks and failed_collections:
        # Une défaillance de ChromaDB ne doit pas être présentée au chatbot
        # comme une absence de documents dans la base de connaissances.
        raise HTTPException(
            status_code=503,
            detail="Recherche documentaire indisponible pour : " + ", ".join(failed_collections) + ". Vérifiez ChromaDB et le modèle d'embedding.",
        )
    if not chunks and ((lexical is not None and lexical.count()) or (code is not None and code.count())):
        logger.warning("RAG: aucun candidat disponible dans les deux collections")
    if not chunks:
        return []
    ranked = _rrf(chunks)
    return ranked[:min(FINAL_TOP_K, max(1, n_results))]


async def build_context_block(query: str, n_results: int = FINAL_TOP_K) -> str:
    hits = await retrieve_context(query, n_results)
    return "\n\n---\n\n".join(
        f"[Source: {h['source']} | Collection: {h['collection']}]\n{h['text']}" for h in hits
    )
