"""Point d'entrée TEXDOU : configuration graphique avant tout import FastAPI/RAG."""
import multiprocessing


def main() -> None:
    multiprocessing.freeze_support()
    from src.backend.config import StartupCancelled, initialize_config

    try:
        initialize_config()
    except StartupCancelled:
        print("Démarrage de TEXDOU annulé par l'utilisateur.")
        return

    import uvicorn
    from src.backend.main import app

    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")


if __name__ == "__main__":
    main()
