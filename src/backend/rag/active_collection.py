"""Point d'accès unique à la collection Chroma active, choisie depuis PostgreSQL."""
import chromadb
from src.backend.config import CHROMA_DIR
from src.backend.services.model_config_service import get_active_index

_client = chromadb.PersistentClient(path=str(CHROMA_DIR))


def active_collection():
    name, _ = get_active_index()
    # Ne jamais créer silencieusement une collection vide si le nom n'existe pas.
    return _client.get_collection(name=name)


def chroma_client():
    return _client
