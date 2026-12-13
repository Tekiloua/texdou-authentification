"""Réindexation MANUELLE des chunks existants sans OCR/chunking.
Un worker Uvicorn : tâches asyncio en mémoire, état PostgreSQL; après restart tâche échouée.
"""
import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from src.backend.auth.permissions import require_permission
from src.backend.db.database import SessionLocal, get_db
from src.backend.models.modele import RagIndexState, RagReindexJob
from src.backend.models.user import User
from src.backend.services.model_config_service import get_active_index, get_active_index_url, get_model, get_model_url, get_provider, get_active_index_provider, invalidate_index
from src.backend.rag.active_collection import chroma_client
from src.backend.services.model_transport import post_compatible, vectors

router = APIRouter(prefix="/rag/reindex", tags=["rag-reindex"])
_running: set[asyncio.Task] = set()
_start_lock = asyncio.Lock()


def _serialize(job):
    return {
        "id": job.id, "status": job.status, "total": job.total, "processed": job.processed,
        "source_collection": job.source_collection, "target_collection": job.target_collection,
        "target_model": job.target_model, "error": job.error,
    }


def _status(db):
    source_name, active_model = get_active_index()
    target_model = get_model("embedding")
    target_url = get_model_url("embedding")
    try:
        coll = chroma_client().get_collection(name=source_name)
    except Exception as exc:
        if exc.__class__.__name__ != "NotFoundError":
            raise
        coll = None
    latest = db.query(RagReindexJob).order_by(RagReindexJob.id.desc()).first()
    return {
        "active_collection": source_name,
        "indexed_embedding_model": active_model,
        "configured_embedding_model": target_model,
        "indexed_embedding_url": get_active_index_url(),
        "configured_embedding_url": target_url,
        "indexed_embedding_provider": get_active_index_provider(),
        "configured_embedding_provider": get_provider("embedding"),
        "needs_reindex": active_model != target_model or get_active_index_url() != target_url or get_active_index_provider() != get_provider("embedding"),
        "total_chunks": coll.count() if coll is not None else 0,
        "collection_exists": coll is not None,
        "latest_job": _serialize(latest) if latest else None,
    }


@router.get("/status")
def reindex_status(db: Session = Depends(get_db), _: User = Depends(require_permission("modeles:read"))):
    return _status(db)


def _fingerprint(collection):
    """Empreinte du texte + metadata + ids pour détecter les écritures concurrentes."""
    h = hashlib.sha256()
    offset = 0
    while True:
        data = collection.get(limit=100, offset=offset, include=["documents", "metadatas"])
        ids = data.get("ids", [])
        if not ids:
            break
        items = sorted(zip(ids, data["documents"], data["metadatas"]), key=lambda x: x[0])
        for item in items:
            h.update(json.dumps(item, sort_keys=True, ensure_ascii=False, default=str).encode())
        offset += len(ids)
    return h.hexdigest()


async def _vectors(texts: list[str], model: str, url: str, provider: str) -> list[list[float]]:
    data = await post_compatible(url, provider, {"model": model, "input": texts}, timeout=120)
    return vectors(data, len(texts))


def _lexical_fingerprint(db) -> str:
    """Détecte une modification SQL pendant le travail, avant basculement."""
    from src.backend.models.texte import Texte
    digest = hashlib.sha256()
    for item in db.query(Texte.id, Texte.contenu_html).order_by(Texte.id).all():
        digest.update(json.dumps([item.id, item.contenu_html], ensure_ascii=False).encode())
    return digest.hexdigest()


async def _run_job(job_id: int):
    """Reconstruction depuis PostgreSQL (contenu Lexical), jamais depuis les PDF ni les chunks hérités."""
    from src.backend.models.texte import Texte
    from src.backend.routes.rag_route import _chunk_with_llm, _html_to_plain_text
    client = chroma_client()
    try:
        with SessionLocal() as db:
            job = db.get(RagReindexJob, job_id)
            source_name = get_active_index()[0]
            if job.source_collection != source_name:
                raise RuntimeError("Collection active modifiée pendant le lancement")
            if (job.target_model != get_model("embedding") or
                job.target_url != get_model_url("embedding") or
                job.target_provider != get_provider("embedding")):
                raise RuntimeError("Configuration embeddings modifiée pendant le lancement")
            snapshot_hash = _lexical_fingerprint(db)
            sql_rows = db.query(Texte.id, Texte.contenu_html).order_by(Texte.id).all()
            texts = [(row.id, row.contenu_html) for row in sql_rows]
            job.total = len(texts)
            db.commit()
            target_name = job.target_collection

        try:
            source_collection = client.get_collection(name=source_name)
        except Exception as exc:
            if exc.__class__.__name__ != "NotFoundError":
                raise
            source_collection = None
        initial_source_hash = _fingerprint(source_collection) if source_collection is not None else None
        target = client.create_collection(name=target_name)
        for number, (texte_id, html_content) in enumerate(texts, start=1):
            previous = (source_collection.get(where={"texte_id": texte_id}, include=["metadatas"])
                        if source_collection is not None else {})
            old_metas = [m or {} for m in (previous.get("metadatas") or [])]
            old_inclus = 0 if old_metas and all(m.get("inclus", 1) == 0 for m in old_metas) else 1
            plain = _html_to_plain_text(html_content or "")
            if plain.strip() and plain.strip().lower() != "vide":
                chunks = await _chunk_with_llm(plain)
                if not chunks or not all(isinstance(chunk, str) and chunk.strip() for chunk in chunks):
                    raise RuntimeError(f"Chunking incomplet pour le texte {texte_id}")
                for offset in range(0, len(chunks), 30):
                    batch = chunks[offset:offset + 30]
                    embeddings = await _vectors(batch, job.target_model, job.target_url, job.target_provider)
                    indexes = range(offset, offset + len(batch))
                    target.upsert(
                        ids=[f"texte{texte_id}-lexical-chunk{i + 1}" for i in indexes],
                        embeddings=embeddings,
                        documents=batch,
                        metadatas=[{"texte_id": texte_id, "source": f"texte-{texte_id}",
                                    "source_type": "lexical", "chunk_index": i + 1, "inclus": old_inclus}
                                   for i in indexes],
                    )
            with SessionLocal() as db:
                active_job = db.get(RagReindexJob, job_id)
                active_job.processed = number
                db.commit()

        # L'index des textes ne doit jamais déplacer ni reconstruire les articles du Code.
        if source_collection is not None and _fingerprint(source_collection) != initial_source_hash:
            raise RuntimeError("Collection source modifiée pendant la reconstruction")

        # Basculer uniquement si la source SQL et la collection active sont inchangées.
        with SessionLocal() as db:
            row = db.query(RagIndexState).filter_by(id=1).with_for_update().one()
            from src.backend.models.modele import Modele
            config = db.query(Modele).filter_by(usage="embedding").with_for_update().one()
            job = db.get(RagReindexJob, job_id)
            if row.collection_name != source_name:
                raise RuntimeError("Collection active modifiée pendant la reconstruction")
            if (config.model_id != job.target_model or config.api_url != job.target_url or
                config.provider != job.target_provider):
                raise RuntimeError("Modèle d'embeddings modifié pendant la reconstruction")
            if _lexical_fingerprint(db) != snapshot_hash:
                raise RuntimeError("Contenu Lexical modifié pendant la reconstruction : basculement annulé")
            if source_collection is not None and _fingerprint(source_collection) != initial_source_hash:
                raise RuntimeError("Collection vectorielle active modifiée pendant la reconstruction")
            row.collection_name = target_name
            row.embedding_model = job.target_model
            row.embedding_url = job.target_url
            row.embedding_provider = job.target_provider
            job.status = "completed"
            job.finished_at = datetime.now(timezone.utc)
            db.commit()
            invalidate_index()
    except Exception as exc:
        with SessionLocal() as db:
            job = db.get(RagReindexJob, job_id)
            if job:
                job.status = "failed"
                job.error = str(exc)[:1000]
                job.finished_at = datetime.now(timezone.utc)
                db.commit()
        # L'ancienne collection reste active ; conserver la cible pour diagnostic.


@router.post("", status_code=202)
async def start_reindex(db: Session = Depends(get_db), user: User = Depends(require_permission("rag:reindex"))):
    async with _start_lock:
        active = db.query(RagReindexJob).filter(RagReindexJob.status == "running").first()
        if active:
            raise HTTPException(status_code=409, detail="Une réindexation est déjà en cours")
        source, active_model = get_active_index()
        target = get_model("embedding")
        job = RagReindexJob(status="running", source_collection=source,
            target_collection="textes_lexical_pending", target_model=target,
            target_url=get_model_url("embedding"), target_provider=get_provider("embedding"), created_by=user.id)
        db.add(job)
        db.flush()
        job.target_collection = f"textes_lexical_{job.id}"
        db.commit()
        task = asyncio.create_task(_run_job(job.id))
        _running.add(task)
        task.add_done_callback(_running.discard)
        return _serialize(job)


@router.get("/{job_id}")
def job_status(job_id: int, db: Session = Depends(get_db), _: User = Depends(require_permission("modeles:read"))):
    job = db.get(RagReindexJob, job_id)
    if job is None:
        raise HTTPException(404, "Travail introuvable")
    return _serialize(job)
