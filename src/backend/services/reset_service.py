"""Réinitialisations explicitement demandées par Expert V2.

Aucune route de lecture ne déclenche de suppression. L'exécution s'effectue sous
verrou PostgreSQL exclusif et émet des événements pendant la requête.
"""
from __future__ import annotations

from pathlib import Path
from sqlalchemy import text
from src.backend.config import UPLOAD_DIR
from src.backend.db.database import SessionLocal, engine
from src.backend.models.user import User, UserRole
from src.backend.models.texte import Texte
from src.backend.models.signataire import Signataire
from src.backend.models.texte_document import Texte_Document
from src.backend.models.texte_theme import Texte_Theme
from src.backend.models.texte_reference import Texte_Reference
from src.backend.models.document import Document
from src.backend.models.qualites_documents import QualiteDocument
from src.backend.models.lien_utile import Liens_Utile
from src.backend.models.historique import Historique
from src.backend.models.conversation import Conversation
from src.backend.models.message import Message
from src.backend.models.consommation import Consommation
from src.backend.models.modele import LlmUserQuota, RagReindexJob
from src.backend.models.code_douane import ArticleDouane
from src.backend.rag.code_collection import CODE_COLLECTION_NAME
from src.backend.rag.active_collection import chroma_client

_LOCK_KEY = 1274292105


def collections_info() -> list[dict]:
    collections = chroma_client().list_collections()
    result = []
    for item in collections:
        name = item if isinstance(item, str) else item.name
        collection = chroma_client().get_collection(name=name)
        result.append({"name": name, "count": collection.count()})
    return sorted(result, key=lambda x: x["name"])


def clear_collection(name: str) -> int:
    # La collection est obligatoirement récupérée : aucune création automatique.
    collection = chroma_client().get_collection(name=name)
    deleted = 0
    while True:
        batch = collection.get(limit=500, include=[]).get("ids", [])
        if not batch:
            break
        collection.delete(ids=batch)
        deleted += len(batch)
    return deleted


def clear_text_vectors(ids: list[int]):
    """Supprime seulement les vecteurs identifiés comme copies de textes.

    Ignore les chunks de documents et d'articles non identifiés explicitement.
    """
    wanted = {str(x) for x in ids}
    counts = {}
    for summary in collections_info():
        collection = chroma_client().get_collection(name=summary["name"])
        # Scanne par pages sans chargement des documents / embeddings.
        offset = 0
        deleted = 0
        while True:
            result = collection.get(limit=500, offset=offset, include=["metadatas"])
            batch_ids = result.get("ids", [])
            if not batch_ids:
                break
            metadata = result.get("metadatas") or []
            matches = [cid for cid, meta in zip(batch_ids, metadata)
                       if meta and str(meta.get("origin_text_id", meta.get("texte_id"))) in wanted]
            if matches:
                collection.delete(ids=matches)
                deleted += len(matches)
            offset += len(batch_ids) - len(matches)
        if deleted:
            counts[summary["name"]] = deleted
    return counts


def _delete_files(paths: list[str]) -> dict:
    root = Path(UPLOAD_DIR).resolve()
    removed = 0
    skipped = []
    for raw in set(p for p in paths if p):
        target = Path(raw)
        if not target.is_absolute():
            target = root / target
        target = target.resolve()
        # Ni traversée de répertoire, ni suppression d'un dossier.
        if root not in target.parents or not target.is_file():
            skipped.append(Path(raw).name)
            continue
        try:
            target.unlink()
            removed += 1
        except OSError:
            skipped.append(target.name)
    return {"files_deleted": removed, "files_skipped": skipped}


def _delete_textes(db):
    ids = [row[0] for row in db.query(Texte.id).all()]
    document_ids = [row[0] for row in db.query(Texte_Document.document_id).distinct().all()]
    documents = db.query(Document).filter(Document.id.in_(document_ids)).all() if document_ids else []
    paths = [p for d in documents for p in (d.chemin_fichier, d.nouveau_chemin) if p]
    # Suppression explicite dans l'ordre des références (FK sans CASCADE).
    db.query(Historique).filter(Historique.texte_id.in_(ids)).delete(synchronize_session=False)
    db.query(Signataire).filter(Signataire.texte_id.in_(ids)).delete(synchronize_session=False)
    db.query(Texte_Theme).filter(Texte_Theme.texte_id.in_(ids)).delete(synchronize_session=False)
    db.query(Texte_Document).filter(Texte_Document.texte_id.in_(ids)).delete(synchronize_session=False)
    db.query(Texte_Reference).filter(Texte_Reference.texte_id.in_(ids) | Texte_Reference.texte_lie_id.in_(ids)).delete(synchronize_session=False)
    db.query(Liens_Utile).filter(Liens_Utile.texte_id.in_(ids)).delete(synchronize_session=False)
    if document_ids:
        db.query(QualiteDocument).filter(QualiteDocument.document_id.in_(document_ids)).delete(synchronize_session=False)
        db.query(Document).filter(Document.id.in_(document_ids)).delete(synchronize_session=False)
    n = db.query(Texte).delete(synchronize_session=False)
    db.commit()
    return {"textes_deleted": n, "documents_deleted": len(document_ids)}, ids, paths


def _delete_conversations(db, user_ids=None):
    query = db.query(Conversation.id)
    if user_ids is not None:
        query = query.filter(Conversation.user_id.in_(user_ids))
    ids = [row[0] for row in query.all()]
    messages = db.query(Message).filter(Message.conversation_id.in_(ids)).delete(synchronize_session=False) if ids else 0
    conversations = db.query(Conversation).filter(Conversation.id.in_(ids)).delete(synchronize_session=False) if ids else 0
    return {"conversations_deleted": conversations, "messages_deleted": messages}


def run_reset(kind: str, *, collections: list[str] | None = None, delete_files: bool = False,
              history_categories: list[str] | None = None):
    """Générateur: chaque événement est un état serveur réel, jamais simulé."""
    db = SessionLocal()
    lock_connection = engine.connect()
    locked = False
    try:
        # Connexion DÉDIÉE : conserver le verrou pendant tous les commits SQL.
        locked = bool(lock_connection.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _LOCK_KEY}).scalar())
        if not locked:
            yield {"type": "error", "step": "verrou", "detail": "Une réinitialisation est déjà en cours."}
            return
        yield {"type": "progress", "step": "vérification", "detail": "Opération autorisée et verrou obtenus."}
        result = {}
        if kind in ("textes", "collections") and db.query(RagReindexJob.id).filter(RagReindexJob.status == "running").first():
            raise ValueError("Une réindexation est en cours : terminez-la avant de réinitialiser ChromaDB.")
        if kind == "textes":
            result, texte_ids, paths = _delete_textes(db)
            yield {"type": "progress", "step": "postgresql", "detail": "Textes et relations supprimés de PostgreSQL.", "counts": result}
            vectors = clear_text_vectors(texte_ids)
            result["vectors_deleted_by_collection"] = vectors
            yield {"type": "progress", "step": "chromadb", "detail": "Vecteurs associés aux textes nettoyés.", "counts": vectors}
            if delete_files:
                result.update(_delete_files(paths))
                yield {"type": "progress", "step": "fichiers", "detail": "Nettoyage des fichiers physiques terminé."}
        elif kind == "collections":
            if not collections:
                raise ValueError("Sélectionnez au moins une collection.")
            existing = {x["name"] for x in collections_info()}
            if any(name not in existing for name in collections):
                raise ValueError("Collection introuvable : actualisez la liste.")
            result["collections"] = {}
            for name in collections:
                count = clear_collection(name)
                result["collections"][name] = count
                if name == CODE_COLLECTION_NAME:
                    db.query(ArticleDouane).update({ArticleDouane.index_hash: None, ArticleDouane.indexed_at: None}, synchronize_session=False)
                    db.commit()
                yield {"type": "progress", "step": "chromadb", "detail": f"Collection {name} vidée ({count} éléments)."}
        elif kind == "utilisateurs":
            users = db.query(User).filter(User.role != UserRole.expert_v2).all()
            user_ids = [u.id for u in users]
            numeros = [u.numero for u in users]
            result.update(_delete_conversations(db, user_ids))
            result["consommations_deleted"] = db.query(Consommation).filter(Consommation.numero.in_(numeros)).delete(synchronize_session=False) if numeros else 0
            result["historiques_deleted"] = db.query(Historique).filter(Historique.numero_user.in_(numeros)).delete(synchronize_session=False) if numeros else 0
            if user_ids:
                db.query(LlmUserQuota).filter(LlmUserQuota.user_id.in_(user_ids)).delete(synchronize_session=False)
            # N'affecte jamais le compte expert_v2 ni la matrice RBAC.
            result["users_deleted"] = db.query(User).filter(User.role != UserRole.expert_v2).delete(synchronize_session=False)
            db.commit()
            yield {"type": "progress", "step": "postgresql", "detail": "Utilisateurs ordinaires et données dépendantes supprimés."}
        elif kind == "historiques":
            if history_categories != ["statuts_textes"]:
                raise ValueError("Sélection d'historique non reconnue.")
            result["historiques_deleted"] = db.query(Historique).delete(synchronize_session=False)
            db.commit()
            yield {"type": "progress", "step": "postgresql", "detail": "Historique des statuts supprimé."}
        elif kind == "consommations":
            result["consommations_deleted"] = db.query(Consommation).delete(synchronize_session=False)
            result["quotas_reset"] = db.query(LlmUserQuota).update({LlmUserQuota.tokens_used: 0, LlmUserQuota.generation: LlmUserQuota.generation + 1}, synchronize_session=False)
            db.commit()
            yield {"type": "progress", "step": "postgresql", "detail": "Consommations effacées et quotas réinitialisés."}
        elif kind == "conversations":
            result.update(_delete_conversations(db))
            db.commit()
            yield {"type": "progress", "step": "postgresql", "detail": "Conversations et messages supprimés."}
        else:
            raise ValueError("Opération inconnue.")
        yield {"type": "done", "step": "terminé", "detail": "Réinitialisation terminée.", "counts": result}
    except Exception as exc:
        db.rollback()
        # Une étape externe peut déjà avoir réussi; le compte-rendu ne promet pas de rollback Chroma/files.
        yield {"type": "error", "step": "échec", "detail": f"Réinitialisation interrompue ({type(exc).__name__}). Certaines étapes précédentes peuvent être irréversibles."}
    finally:
        if locked:
            try:
                lock_connection.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _LOCK_KEY})
            except Exception:
                pass
        db.close()
        lock_connection.close()
