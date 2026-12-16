from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func
from urllib.parse import urlsplit
from src.backend.auth.permissions import require_permission
from src.backend.db.database import get_db
from src.backend.models.modele import Modele
from src.backend.models.user import User
from src.backend.schemas.modele_schemas import ModeleResponse, ModeleBatchUpdate, ModeleUpdate, Usage, ModeleTest, validate_usage_endpoint
from src.backend.services.model_config_service import invalidate_models

router = APIRouter(prefix="/modeles", tags=["modeles"])


@router.get("", response_model=list[ModeleResponse])
def list_modeles(db: Session = Depends(get_db), _: User = Depends(require_permission("modeles:read"))):
    return db.query(Modele).order_by(Modele.id).all()


def _apply_batch(changes, confirmed, db, user):
    # Transaction unique, sans commit intermédiaire.
    rows = {r.usage: r for r in db.query(Modele).order_by(Modele.id).with_for_update().all()}
    for usage, payload in changes.items():
        row = rows.get(usage)
        if row is None:
            raise HTTPException(404, f"Configuration {usage} introuvable")
        model_id = payload.model_id.strip()
        try:
            payload.validate_provider_url(payload.provider, payload.api_url)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        try:
            validate_usage_endpoint(usage, payload)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if usage == "embedding" and (row.model_id != model_id or row.api_url != payload.api_url or row.provider != payload.provider) and not confirmed:
            raise HTTPException(409, "Confirmez le changement immédiat d'embeddings (modèle, fournisseur ou URL). Les vecteurs existants restent inchangés ; réindexation manuelle recommandée.")
        if (row.model_id, row.api_url, row.provider) != (model_id, payload.api_url, payload.provider):
            row.model_id = model_id
            row.api_url = payload.api_url
            row.provider = payload.provider
            row.updated_by = user.id
            row.updated_at = func.now()
    db.commit()
    invalidate_models()
    return db.query(Modele).order_by(Modele.id).all()


@router.put("", response_model=list[ModeleResponse])
def update_all_modeles(payload: ModeleBatchUpdate, db: Session = Depends(get_db), user: User = Depends(require_permission("modeles:update"))):
    try:
        return _apply_batch(payload.changes, payload.confirm_embedding, db, user)
    except Exception:
        db.rollback()
        raise


@router.put("/{usage}", response_model=ModeleResponse)
def update_modele(usage: Usage, payload: ModeleUpdate, db: Session = Depends(get_db), user: User = Depends(require_permission("modeles:update"))):
    # Compatibilité avec les anciens clients : une modification individuelle.
    try:
        rows = _apply_batch({usage: payload}, payload.confirm_embedding, db, user)
        return next(r for r in rows if r.usage == usage)
    except Exception:
        db.rollback()
        raise


@router.post("/test")
async def test_modele(payload: ModeleTest, _: User = Depends(require_permission("modeles:update"))):
    import time
    import json
    import base64
    import struct
    import zlib
    import httpx
    from src.backend.services.model_transport import post_compatible, vectors
    try:
        validate_usage_endpoint(payload.usage, payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    started = time.monotonic()
    request = {"model": payload.model_id}
    if payload.usage == "embedding":
        request["input"] = ["Test TEXDOU"]
    else:
        content = "Réponds OK."
        if payload.usage == "chunking":
            content = 'Réponds uniquement avec ce JSON : {"ok": true}'
        if payload.usage == "vision":
            def chunk(kind, data):
                return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
            png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress((b"\x00" + b"\xff\x00\x00" * 32) * 32)) + chunk(b"IEND", b"")
            content = [{"type": "text", "text": "Quelle est la couleur de cette image ?"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}}]
        request["messages"] = [{"role": "user", "content": content}]
    try:
        data = await post_compatible(payload.api_url, payload.provider, request, timeout=20)
        dimensions = None
        if payload.usage == "embedding":
            dimensions = len(vectors(data, 1)[0])
        else:
            answer = data["choices"][0]["message"]["content"]
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("Réponse vide")
            if payload.usage == "chunking":
                if json.loads(answer.strip()).get("ok") is not True:
                    raise ValueError("JSON inattendu")
        return {"ok": True, "dimensions": dimensions, "elapsed_ms": round((time.monotonic()-started)*1000)}
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"Fournisseur IA : HTTP {exc.response.status_code}") from exc
    except httpx.TransportError as exc:
        raise HTTPException(502, "Connexion au fournisseur IA impossible ou délai dépassé") from exc
    except Exception as exc:
        raise HTTPException(502, "Réponse IA invalide ou configuration indisponible") from exc
