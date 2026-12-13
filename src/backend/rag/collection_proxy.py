from src.backend.rag.active_collection import active_collection


class ActiveCollectionProxy:
    """Délègue chaque appel à la collection active (permet bascule sans redémarrage)."""
    def __getattr__(self, key):
        return getattr(active_collection(), key)
