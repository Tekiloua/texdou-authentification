from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# Charger les modèles liés avant l'import des routes RAG :
# certaines routes initialisent des requêtes SQLAlchemy dès leur import.
from src.backend.models.user import User  # noqa: F401
from src.backend.models.conversation import Conversation  # noqa: F401
from src.backend.models.message import Message  # noqa: F401
from src.backend.routes.routes import router
from src.backend.routes.categorie_route import router as categorie_router
from src.backend.routes.statut_route import router as statut_router
from src.backend.routes.texte_route import router as texte_router
from src.backend.routes.theme_route import router as theme_router
from src.backend.routes.user_route import router as user_router
from src.backend.routes.texte_document_route import router as texte_document_router
from src.backend.routes.conversation_route import router as conversation_router
from src.backend.routes.message_route import router as message_router
from src.backend.routes.texte_reference_route import router as texte_reference_router
from src.backend.routes.consommation_route import router as consommation_router
from src.backend.routes.document_route import router as document_router
from src.backend.routes.historique_route import router as historique_router
from src.backend.routes.rag_route import router as rag_router
from src.backend.routes.qualites_documents_route import router as qualites_documents_router
from src.backend.routes.chroma_route import router as chroma_router
from src.backend.routes.code_douane_route import router as code_douane_router
from src.backend.routes.access_route import router as access_router
from src.backend.routes.modele_route import router as modele_router
from src.backend.routes.reindex_route import router as reindex_router
from src.backend.routes.llm_quota_route import router as llm_quota_router
 
app = FastAPI()

@app.middleware("http")
async def ai_request_context(request, call_next):
    from src.backend.auth.auth import verify_token
    from src.backend.auth.current_user import COOKIE_NAME
    from src.backend.services.ai_quota_service import current_request_user
    token_value = request.cookies.get(COOKIE_NAME)
    payload = verify_token(token_value) if token_value else None
    numero = payload.get("sub") if isinstance(payload, dict) and isinstance(payload.get("sub"), str) else None
    token = current_request_user.set(numero)
    try:
        return await call_next(request)
    finally:
        current_request_user.reset(token)


# Les tables sont créées par Alembic (alembic upgrade head).

origins = [
    "http://localhost",
    "http://localhost:3000",   # React CRA
    "http://127.0.0.1:3000",
    "http://localhost:5173",   # Vite (dev)
    "http://127.0.0.1:5173",
    "http://192.168.123.15:5173",
    "http://192.168.123.15:3000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,   # indispensable pour que le cookie refresh_token passe
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(user_router, tags=["auth"])
app.include_router(router)
app.include_router(categorie_router)  
app.include_router(statut_router)  
app.include_router(texte_router)  
app.include_router(theme_router)  
app.include_router(texte_document_router)  
app.include_router(conversation_router)  
app.include_router(message_router)  
app.include_router(texte_reference_router)  
app.include_router(consommation_router)  
app.include_router(document_router)  
app.include_router(historique_router)  
app.include_router(qualites_documents_router) 
app.include_router(chroma_router) 
app.include_router(rag_router) 
app.include_router(code_douane_router) 
app.include_router(access_router)  # Ajout du routeur pour la gestion des accès
app.include_router(modele_router)
app.include_router(reindex_router)
app.include_router(llm_quota_router)
from src.backend.routes.prompt_route import router as prompt_router
app.include_router(prompt_router)
from src.backend.routes.reset_route import router as reset_router
app.include_router(reset_router)

# Conserve l’audit RBAC du correctif précédent : toutes les routes doivent être classées.
from src.backend.auth.route_audit import validate_route_security
validate_route_security(app)

@app.on_event("startup")
def initialize_expert_v2():
    from src.backend.services.expert_v2_bootstrap import ensure_expert_v2
    ensure_expert_v2()


@app.on_event("startup")
def recover_interrupted_reindex_jobs():
    from src.backend.db.database import SessionLocal
    from src.backend.models.modele import RagReindexJob
    from datetime import datetime, timezone
    with SessionLocal() as db:
        jobs = db.query(RagReindexJob).filter(RagReindexJob.status == "running").all()
        for job in jobs:
            job.status = "failed"
            job.error = "Processus interrompu ; relancez manuellement la réindexation."
            job.finished_at = datetime.now(timezone.utc)
        db.commit()


@app.on_event("shutdown")
async def close_shared_http_clients():
    from src.backend.services.model_transport import close_http_clients
    await close_http_clients()
