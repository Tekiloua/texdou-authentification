"""API de réinitialisation destructive, exclusivement Expert V2."""
import json
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from src.backend.auth.auth import verify_password
from src.backend.auth.permissions import require_expert_v2
from src.backend.models.user import User
from src.backend.services.reset_service import collections_info, run_reset

router = APIRouter(prefix="/reset", tags=["Réinitialisation"])


class ResetRequest(BaseModel):
    operation: Literal["textes", "collections", "utilisateurs", "historiques", "consommations", "conversations"]
    password: str = Field(min_length=1)
    confirmed: bool = False
    collections: list[str] = Field(default_factory=list)
    delete_files: bool = False
    history_categories: list[str] = Field(default_factory=list)


@router.get("/collections")
def list_reset_collections(caller: User = Depends(require_expert_v2())):
    return collections_info()


@router.post("/execute")
def execute_reset(payload: ResetRequest, caller: User = Depends(require_expert_v2())):
    if not payload.confirmed:
        raise HTTPException(status_code=400, detail="Confirmation explicite requise.")
    if not verify_password(payload.password, caller.hashed_password):
        raise HTTPException(status_code=403, detail="Mot de passe incorrect.")
    if payload.operation == "collections" and not payload.collections:
        raise HTTPException(status_code=422, detail="Choisissez au moins une collection.")
    if payload.operation == "historiques" and payload.history_categories != ["statuts_textes"]:
        raise HTTPException(status_code=422, detail="Choisissez la catégorie d'historique.")

    def events():
        for event in run_reset(payload.operation, collections=payload.collections,
                               delete_files=payload.delete_files, history_categories=payload.history_categories):
            yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
