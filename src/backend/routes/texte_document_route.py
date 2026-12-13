from src.backend.auth.permissions import require_permission, require_published_or_permission
from pathlib import Path, PureWindowsPath
import stat
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from src.backend.db.database import get_db
from src.backend.models.texte_document import Texte_Document
from src.backend.models.document import Document
from src.backend.models.qualites_documents import QualiteDocument
from src.backend.schemas.texte_document_schema import DocumentOut, TexteDocumentOut
from src.backend.config import UPLOAD_DIR
from src.backend.routes.rag_route import ingest_document, is_document_indexed

router = APIRouter(tags=["Textes Documents"])


@router.get("/textes-documents", dependencies=[Depends(require_permission("page:textes"))], response_model=List[TexteDocumentOut])
def get_textes_documents(db: Session = Depends(get_db)):
    """Retourne toutes les associations texte_id / document_id."""
    return db.query(Texte_Document).all()


@router.get("/textes/{texte_id}/documents", dependencies=[Depends(require_published_or_permission())], response_model=List[DocumentOut])
def get_documents_by_texte(texte_id: int, db: Session = Depends(get_db)):
    """Retourne tous les documents liés à un texte donné."""
    documents = (
        db.query(Document)
        .join(Texte_Document, Texte_Document.document_id == Document.id)
        .filter(Texte_Document.texte_id == texte_id)
        .all()
    )

    if documents is None:
        raise HTTPException(status_code=404, detail="Aucun document trouvé pour ce texte")

    return documents


def _document_file_path(document: Document) -> Path | None:
    """Même règle de localisation pour télécharger, vérifier et dissocier."""
    stored = document.chemin_fichier or document.nouveau_chemin
    if not stored:
        return None
    # Le stockage d'uploads utilise un nom de fichier dans UPLOAD_DIR.
    return UPLOAD_DIR / PureWindowsPath(stored).name.replace("/", "")


def _relative_document_path(document: Document) -> str | None:
    """Évite d'exposer par inadvertance un chemin absolu du serveur."""
    stored = document.chemin_fichier or document.nouveau_chemin
    if not stored:
        return None
    p = PureWindowsPath(stored)
    if p.is_absolute() or Path(stored).is_absolute():
        return f"uploads/{p.name}"
    return stored.replace("\\", "/")


def _confirmed_missing(path: Path | None) -> bool:
    if path is None:
        return True
    try:
        mode = path.stat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        # Réseau/disque/permissions : ne pas autoriser de suppression.
        raise HTTPException(status_code=503, detail="Impossible de vérifier l'existence du fichier")
    if not stat.S_ISREG(mode):
        raise HTTPException(status_code=503, detail="Chemin présent mais non accessible comme fichier")
    return False


@router.get(
    "/textes/{texte_id}/documents/manquants",
    dependencies=[Depends(require_permission("page:add-texte"))],
)
def list_missing_texte_documents(texte_id: int, db: Session = Depends(get_db)):
    """Liste uniquement les pièces jointes dont le fichier source est absent.

    Une erreur de permission/lecture du répertoire n'est PAS considérée
    comme une absence confirmée : l'API répond 503 dans ce cas.
    """
    documents = (
        db.query(Document)
        .join(Texte_Document, Texte_Document.document_id == Document.id)
        .filter(Texte_Document.texte_id == texte_id)
        .all()
    )
    missing = []
    for document in documents:
        path = _document_file_path(document)
        if not _confirmed_missing(path):
            continue
        missing.append({
            "id": document.id,
            "nom": document.nom,
            "chemin_relatif": _relative_document_path(document),
        })
    return missing


@router.delete(
    "/textes/{texte_id}/documents/{document_id}/dissocier-manquant",
    dependencies=[Depends(require_permission("page:add-texte"))],
)
def unlink_missing_texte_document(
    texte_id: int, document_id: int, db: Session = Depends(get_db)
):
    """Supprime exclusivement la relation SQL, si l'absence est confirmée."""
    association = (
        db.query(Texte_Document)
        .filter(Texte_Document.texte_id == texte_id,
                Texte_Document.document_id == document_id)
        .first()
    )
    if association is None:
        raise HTTPException(status_code=404, detail="Association introuvable")
    document = db.query(Document).filter(Document.id == document_id).first()
    if document is None:
        raise HTTPException(status_code=409, detail="Document SQL introuvable")
    path = _document_file_path(document)
    if not _confirmed_missing(path):
        raise HTTPException(status_code=409, detail="Le fichier existe encore : dissociation refusée")
    db.delete(association)
    db.commit()
    return {"dissocie": True, "document_id": document_id}


@router.get(
    "/textes/{texte_id}/documents/{document_id}/file",
    dependencies=[Depends(require_permission("page:add-texte"))],
)
def download_document_for_edit(texte_id: int, document_id: int, db: Session = Depends(get_db)):
    """Télécharge une pièce jointe uniquement si elle est liée au texte édité.

    Ne pas exposer UPLOAD_DIR comme répertoire statique public : les PDF
    douaniers peuvent contenir des données non publiques.
    """
    document = (
        db.query(Document)
        .join(Texte_Document, Texte_Document.document_id == Document.id)
        .filter(Texte_Document.texte_id == texte_id, Document.id == document_id)
        .first()
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Document non associé à ce texte")
    relative_path = document.chemin_fichier or document.nouveau_chemin
    if not relative_path:
        raise HTTPException(status_code=404, detail="Chemin du fichier indisponible")
    file_path = _document_file_path(document)
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Fichier source introuvable")
    return FileResponse(
        file_path,
        filename=document.nom or file_path.name,
        media_type=document.mime_type or "application/octet-stream",
    )


@router.get(
    "/textes/{texte_id}/documents/{document_id}/qualites",
    dependencies=[Depends(require_permission("page:add-texte"))],
)
def get_qualites_for_edited_document(texte_id: int, document_id: int, db: Session = Depends(get_db)):
    """Qualités du document associé, même sans permission settings:documents."""
    association = (
        db.query(Texte_Document)
        .filter(Texte_Document.texte_id == texte_id, Texte_Document.document_id == document_id)
        .first()
    )
    if association is None:
        raise HTTPException(status_code=404, detail="Document non associé à ce texte")
    rows = (
        db.query(QualiteDocument)
        .filter(QualiteDocument.document_id == document_id)
        .order_by(QualiteDocument.page)
        .all()
    )
    return [
        {
            "id": row.id,
            "document_id": row.document_id,
            "page": row.page,
            "blur": row.blur,
            "skew": row.skew,
            "noise_score": row.noise_score,
            "black_pixel_ratio": row.black_pixel_ratio,
            "entropy": row.entropy,
            "brightness": row.brightness,
            "score": row.score,
        }
        for row in rows
    ]


# ─── Statut RAG des documents d'un texte ────────────────────────────────────
# Un document est considéré "inclus dans le RAG" si un fichier Markdown
# correspondant existe déjà dans rag/markdowns/ (produit par l'indexation,
# que ce soit via /rag/upload ou via cette route). On ne stocke pas ce
# statut en BDD : le dossier markdowns/ fait foi.

class RagStatusOut(BaseModel):
    document_id: int
    inclus: bool


# ─── Statut RAG — bulk (tous les documents en un seul appel) ───────────────
# À privilégier côté frontend pour une liste de textes (ex: TextesTable) :
# évite le pattern N+1 où chaque ligne interroge /rag-status séparément.
@router.get("/documents/rag-status", dependencies=[Depends(require_permission("page:textes"))], response_model=List[RagStatusOut])
def get_rag_status_all(db: Session = Depends(get_db)):
    documents = db.query(Document).all()
    return [
        RagStatusOut(document_id=doc.id, inclus=False)
        for doc in documents
    ]


@router.get("/textes/{texte_id}/documents/rag-status", dependencies=[Depends(require_permission("page:textes"))], response_model=List[RagStatusOut])
def get_rag_status_by_texte(texte_id: int, db: Session = Depends(get_db)):
    documents = (
        db.query(Document)
        .join(Texte_Document, Texte_Document.document_id == Document.id)
        .filter(Texte_Document.texte_id == texte_id)
        .all()
    )
    return [
        RagStatusOut(document_id=doc.id, inclus=False)
        for doc in documents
    ]


# ─── Inclure un document dans le RAG ────────────────────────────────────────
# Indexe un document déjà uploadé (lié à un texte via /add-texte, stocké dans
# UPLOAD_DIR) en réutilisant le pipeline complet de rag_route.py (extraction
# VLM -> Markdown, chunking sémantique, embedding, stockage Chroma), sans
# dupliquer le fichier dans rag/uploads/.

@router.post("/documents/{document_id}/rag-include", dependencies=[Depends(require_permission("page:bdd-vectorielle"))])
async def include_document_in_rag(document_id: int, db: Session = Depends(get_db)):
    raise HTTPException(status_code=410, detail="Indexation PDF directe désactivée : insérez le contenu VLM dans l'éditeur Lexical puis indexez le texte.")

    document = db.query(Document).filter(Document.id == document_id).first()
    if not document:
        raise HTTPException(status_code=404, detail="Document introuvable")

    file_path = UPLOAD_DIR / Path(document.nouveau_chemin or document.chemin_fichier).name
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Fichier introuvable sur le disque")

    try:
        result = await ingest_document(file_path)
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))

    return result