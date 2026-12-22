"""OpenRouter API key storage using Caesar +3 obfuscation.

WARNING: Caesar +3 is trivially reversible and provides no meaningful protection
for API credentials. This implementation is retained only by explicit request.
Previously saved Fernet values must be replaced from Settings > Modèles.
"""
import os
from sqlalchemy.orm import Session
from src.backend.db.database import SessionLocal
from src.backend.models.modele import ProviderCredential

_PREFIX = "caesar3:"
_SHIFT = 3


def _rotate(value: str, delta: int) -> str:
    """Rotate ASCII letters, leaving digits, hyphens and other symbols unchanged."""
    result = []
    for ch in value:
        if "a" <= ch <= "z":
            result.append(chr((ord(ch) - ord("a") + delta) % 26 + ord("a")))
        elif "A" <= ch <= "Z":
            result.append(chr((ord(ch) - ord("A") + delta) % 26 + ord("A")))
        else:
            result.append(ch)
    return "".join(result)


def save_openrouter_key(db: Session, secret: str) -> None:
    if not secret or not secret.strip():
        raise ValueError("La clé API ne peut pas être vide")
    encoded = _PREFIX + _rotate(secret.strip(), _SHIFT)
    row = db.get(ProviderCredential, "openrouter")
    if row is None:
        db.add(ProviderCredential(provider="openrouter", encrypted_key=encoded))
    else:
        row.encrypted_key = encoded
    db.commit()


def configured(db: Session) -> bool:
    row = db.get(ProviderCredential, "openrouter")
    if row is not None:
        return bool(row.encrypted_key and row.encrypted_key.startswith(_PREFIX))
    return bool(os.getenv("OPENROUTER_API_KEY"))


def openrouter_key() -> str:
    with SessionLocal() as db:
        row = db.get(ProviderCredential, "openrouter")
        if row is None:
            value = os.getenv("OPENROUTER_API_KEY")
            if not value:
                raise RuntimeError("Clé API OpenRouter absente")
            return value
        if not row.encrypted_key.startswith(_PREFIX):
            raise RuntimeError(
                "Ancienne clé OpenRouter au format Fernet : "
                "veuillez la saisir à nouveau dans Paramètres > Modèles."
            )
        return _rotate(row.encrypted_key[len(_PREFIX):], -_SHIFT)
