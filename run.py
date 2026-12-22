"""Point d'entrée TEXDOU : configuration avant tout import FastAPI/RAG."""
import multiprocessing


def main() -> None:
    multiprocessing.freeze_support()
    # config.py demande les chemins, déchiffre backend.env et configure l'environnement.
    from src.backend import config  # noqa: F401

    import uvicorn
    from src.backend.main import app

    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")


if __name__ == "__main__":
    main()
