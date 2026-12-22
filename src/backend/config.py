"""Configuration de démarrage TEXDOU.

L'import du module est sans dialogue ni lecture du fichier chiffré.
Appeler ``initialize_config()`` AVANT l'import de FastAPI et des modules
qui importent UPLOAD_DIR / CHROMA_DIR.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import io
import os
import sys
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from dotenv import dotenv_values

ENV_FILE: Path
UPLOAD_DIR: Path
CHROMA_DIR: Path
_initialized = False


class StartupCancelled(Exception):
    """L'utilisateur a fermé la fenêtre de configuration."""


class WrongStartupPassword(ValueError):
    """Le mot de passe ne permet pas le déchiffrement du backend.env."""


def _base_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def _default_data_directory() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "TEXDOU"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "TEXDOU"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "texdou"


def _cli_options():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--env-file", dest="env_file")
    parser.add_argument("--upload-dir", dest="upload_dir")
    parser.add_argument("--chroma-dir", dest="chroma_dir")
    parser.add_argument("--no-gui", action="store_true", help="Configuration en console (environnement sans bureau)")
    return parser.parse_known_args()[0]


def suggested_paths() -> tuple[str, str, str]:
    opts = _cli_options()
    data = _default_data_directory()
    return (
        opts.env_file or os.environ.get("ENV_FILE") or str(_base_directory() / "backend.env"),
        opts.upload_dir or os.environ.get("UPLOAD_DIR") or str(data / "uploads"),
        opts.chroma_dir or os.environ.get("CHROMA_DIR") or str(data / "chromadb"),
    )


def require_absolute_path(value: str, *, kind: str) -> Path:
    raw = value.strip().strip('"').strip("'")
    if not raw:
        raise ValueError("Un chemin doit être renseigné.")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise ValueError("Un chemin absolu est obligatoire sur ce système.")
    path = candidate.resolve(strict=False)
    if kind == "file" and not path.is_file():
        raise ValueError("Ce fichier n'existe pas ou n'est pas un fichier.")
    if kind == "directory" and not path.is_dir():
        raise ValueError("Ce dossier n'existe pas ou n'est pas un répertoire.")
    if not os.access(path, os.R_OK):
        raise ValueError("Accès en lecture refusé.")
    if kind == "directory" and not os.access(path, os.W_OK | os.X_OK):
        raise ValueError("Ce dossier n'est pas accessible en écriture.")
    return path


def decrypt_env(path: Path, password: str) -> dict[str, str]:
    raw = path.read_bytes()
    if len(raw) <= 16:
        raise ValueError("backend.env invalide : contenu chiffré incomplet.")
    salt, token = raw[:16], raw[16:]
    key = base64.urlsafe_b64encode(
        Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode("utf-8"))
    )
    try:
        content = Fernet(key).decrypt(token).decode("utf-8")
    except InvalidToken as exc:
        raise WrongStartupPassword("Mot de passe incorrect. Réessayez.") from exc
    except UnicodeDecodeError as exc:
        raise ValueError("Le contenu du fichier déchiffré n'est pas du texte UTF-8.") from exc
    values = dotenv_values(stream=io.StringIO(content))
    return {k: v for k, v in values.items() if v is not None}


def validate_startup(env_file: str, password: str, upload_dir: str, chroma_dir: str):
    """Valide sans modifier le processus ; retourne (paths, variables, dossier_vide)."""
    env_path = require_absolute_path(env_file, kind="file")
    values = decrypt_env(env_path, password)
    upload_path = require_absolute_path(upload_dir, kind="directory")
    chroma_path = require_absolute_path(chroma_dir, kind="directory")
    try:
        empty = not any(chroma_path.iterdir())
    except OSError as exc:
        raise ValueError(f"Dossier ChromaDB inaccessible : {exc}") from exc
    return env_path, upload_path, chroma_path, values, empty


def _ask_path(label: str, suggested: str, *, kind: str) -> str:
    while True:
        print(f"\n{label}\nProposition : {suggested}")
        try:
            raw = input("Chemin absolu (Entrée = proposition) : ").strip() or suggested
        except EOFError as exc:
            raise RuntimeError("Terminal interactif requis pour le mode console.") from exc
        try:
            return str(require_absolute_path(raw, kind=kind))
        except (ValueError, OSError) as exc:
            print(f"[ERREUR] {exc}", file=sys.stderr)


def _console_configuration():
    proposed_env, proposed_upload, proposed_chroma = suggested_paths()
    print("\nTEXDOU — CONFIGURATION AU DÉMARRAGE (console)")
    env = _ask_path("Fichier backend.env chiffré", proposed_env, kind="file")
    while True:
        pwd = getpass.getpass("Mot de passe de démarrage : ")
        try:
            # Tester le mot de passe sans afficher ni stocker la valeur.
            decrypted = decrypt_env(Path(env), pwd)
            break
        except WrongStartupPassword as exc:
            print(f"[ERREUR] {exc}", file=sys.stderr)
    upload = _ask_path("Dossier de téléversements (UPLOAD_DIR)", decrypted.get("UPLOAD_DIR") or proposed_upload, kind="directory")
    while True:
        chroma = _ask_path("Base vectorielle (CHROMA_DIR)", decrypted.get("CHROMA_DIR") or proposed_chroma, kind="directory")
        if not any(Path(chroma).iterdir()):
            answer = input("ChromaDB est vide. Continuer ? [o/N] : ").strip().lower()
            if answer not in {"o", "oui", "y", "yes"}:
                continue
        break
    return env, pwd, upload, chroma


def initialize_config(*, use_gui: bool | None = None) -> None:
    """Ouvre la configuration une seule fois par processus, avant les imports backend."""
    global ENV_FILE, UPLOAD_DIR, CHROMA_DIR, _initialized
    if _initialized:
        return
    if use_gui is None:
        use_gui = not _cli_options().no_gui
    if use_gui:
        from src.backend.startup_gui import request_startup_configuration
        result = request_startup_configuration(suggested_paths())
        if result is None:
            raise StartupCancelled("Démarrage annulé.")
    else:
        result = _console_configuration()
    env, pwd, upload, chroma = result
    env_path, upload_path, chroma_path, decrypted, _ = validate_startup(env, pwd, upload, chroma)
    # Respecter la priorité des variables d'environnement déjà définies,
    # puis forcer les trois chemins choisis au démarrage.
    for name, value in decrypted.items():
        os.environ.setdefault(name, value)
    os.environ["ENV_FILE"] = str(env_path)
    os.environ["UPLOAD_DIR"] = str(upload_path)
    os.environ["CHROMA_DIR"] = str(chroma_path)
    ENV_FILE, UPLOAD_DIR, CHROMA_DIR = env_path, upload_path, chroma_path
    _initialized = True
    print("\n[OK] Configuration validée. Démarrage de FastAPI...\n")
