"""Versioned prompt storage. SQL failures use safe deployed defaults for runtime requests."""
import logging
from sqlalchemy.exc import SQLAlchemyError
from src.backend.db.database import SessionLocal
from src.backend.models.prompt import Prompt, PromptVersion
from src.backend.services.prompt_defaults import PROMPT_DEFAULTS, PROMPT_LABELS, PROMPT_PLACEHOLDERS

log = logging.getLogger(__name__)


def validate_content(key: str, content: str) -> str:
    if key not in PROMPT_DEFAULTS:
        raise ValueError("Prompt inconnu")
    if not content.strip() or len(content) > 100_000:
        raise ValueError("Le prompt doit être non vide et contenir au maximum 100 000 caractères")
    for required in PROMPT_PLACEHOLDERS[key]:
        if "{" + required + "}" not in content:
            raise ValueError(f"Variable obligatoire manquante : {{{required}}}")
    # Reject unexpected fields and unescaped braces (e.g. JSON examples).
    from string import Formatter
    try:
        for _, name, _, _ in Formatter().parse(content):
            if name is not None and name not in PROMPT_PLACEHOLDERS[key]:
                raise ValueError(f"Variable inconnue : {name}. Échapper les accolades JSON avec {{ et }}.")
    except ValueError as exc:
        if str(exc).startswith("Variable inconnue"):
            raise
        raise ValueError(f"Accolades invalides : {exc}") from exc
    return content


def render_prompt(key: str, **variables: object) -> str:
    """Fetch fresh active version per call; fall back on any DB read failure."""
    template = PROMPT_DEFAULTS[key]
    try:
        with SessionLocal() as db:
            prompt = db.get(Prompt, key)
            if prompt is not None and prompt.active_version > 0:
                version = db.query(PromptVersion).filter_by(prompt_key=key, version=prompt.active_version).first()
                if version is not None:
                    template = version.content
    except SQLAlchemyError:
        log.exception("Prompt SQL indisponible pour %s; utilisation du défaut", key)
    try:
        return template.format(**variables)
    except (ValueError, KeyError, IndexError):
        log.exception("Format prompt invalide %s; utilisation du défaut", key)
        return PROMPT_DEFAULTS[key].format(**variables)


def current_and_history(db, key: str) -> list[dict]:
    if key not in PROMPT_DEFAULTS:
        raise ValueError("Prompt inconnu")
    prompt = db.get(Prompt, key)
    if prompt is None or not prompt.active_version:
        return [{"version": 0, "content": PROMPT_DEFAULTS[key], "created_at": None, "created_by": None, "is_active": True}]
    versions = db.query(PromptVersion).filter_by(prompt_key=key).order_by(PromptVersion.version.desc()).all()
    result = [{"version": v.version, "content": v.content, "created_at": v.created_at, "created_by": str(v.created_by) if v.created_by is not None else None, "is_active": v.version == prompt.active_version} for v in versions]
    # Allow reviewing/reusing the installed fallback, never confuse it with a saved SQL version.
    result.append({"version": 0, "content": PROMPT_DEFAULTS[key], "created_at": None, "created_by": None, "is_active": False})
    return result


def write_version(db, key: str, content: str, user_id: int) -> dict:
    validate_content(key, content)
    # Serialized by locking the parent prompt row. Postgres READ COMMITTED.
    prompt = db.query(Prompt).filter_by(key=key).with_for_update().first()
    if prompt is None:
        prompt = Prompt(key=key, label=PROMPT_LABELS[key], active_version=0)
        db.add(prompt)
        db.flush()
    highest = db.query(PromptVersion.version).filter_by(prompt_key=key).order_by(PromptVersion.version.desc()).first()
    next_version = (highest[0] if highest else 0) + 1
    db.add(PromptVersion(prompt_key=key, version=next_version, content=content, created_by=user_id))
    prompt.active_version = next_version
    db.commit()
    db.refresh(prompt)
    return {"version": next_version}
