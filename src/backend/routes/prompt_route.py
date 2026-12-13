from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from src.backend.auth.permissions import require_permission
from src.backend.db.database import get_db
from src.backend.models.user import User
from src.backend.services.prompt_defaults import PROMPT_DEFAULTS, PROMPT_LABELS, PROMPT_PLACEHOLDERS
from src.backend.services.prompt_service import current_and_history, write_version

router = APIRouter(prefix="/prompts", tags=["prompts"])


class PromptUpdate(BaseModel):
    content: str = Field(min_length=1, max_length=100000)


def _known(key):
    if key not in PROMPT_DEFAULTS:
        raise HTTPException(404, "Prompt inconnu")


@router.get("")
def list_prompts(db: Session = Depends(get_db), _: User = Depends(require_permission("settings:prompt"))):
    return [{"key": key, "label": label, "required": list(PROMPT_PLACEHOLDERS[key]), "history": current_and_history(db, key)} for key, label in PROMPT_LABELS.items()]


@router.get("/{key}/history")
def history(key: str, db: Session = Depends(get_db), _: User = Depends(require_permission("settings:prompt"))):
    _known(key)
    return current_and_history(db, key)


@router.put("/{key}")
def save(key: str, payload: PromptUpdate, db: Session = Depends(get_db), user: User = Depends(require_permission("settings:prompt"))):
    _known(key)
    try:
        return write_version(db, key, payload.content, user.id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Enregistrement indisponible")


@router.post("/{key}/rollback/{version}")
def restore(key: str, version: int, db: Session = Depends(get_db), user: User = Depends(require_permission("settings:prompt"))):
    _known(key)
    from src.backend.models.prompt import PromptVersion
    try:
        v = db.query(PromptVersion).filter_by(prompt_key=key, version=version).first() if version > 0 else None
        if version == 0:
            content = PROMPT_DEFAULTS[key]
        elif v is not None:
            content = v.content
        else:
            raise HTTPException(404, "Version introuvable")
        return write_version(db, key, content, user.id)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Restauration indisponible")
