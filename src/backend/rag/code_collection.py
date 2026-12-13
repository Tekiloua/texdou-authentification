"""Collection autonome des articles du Code des douanes.
La collection Lexical active continue à être gérée via RagIndexState.
"""
import os
from src.backend.rag.active_collection import chroma_client

CODE_COLLECTION_NAME = os.getenv("CHROMA_CODE_COLLECTION", "codes_douanes")


def code_collection(*, create: bool = False):
    client = chroma_client()
    if create:
        return client.get_or_create_collection(name=CODE_COLLECTION_NAME)
    try:
        return client.get_collection(name=CODE_COLLECTION_NAME)
    except Exception as exc:
        # Ne pas faire apparaître une collection vide lors d'une simple lecture.
        if exc.__class__.__name__ == "NotFoundError":
            return None
        raise
