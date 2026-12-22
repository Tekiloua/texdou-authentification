"""Configuration de démarrage TEXDOU : backend.env chiffré et dossiers existants.

Les trois chemins sont confirmés à chaque démarrage interactif, avant FastAPI.
Compatible Python et PyInstaller sous Windows, Linux et macOS.
"""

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


def _base_directory() -> Path:
    # Ne jamais placer les données persistantes dans sys._MEIPASS.
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def _default_data_directory() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        return root / "TEXDOU"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "TEXDOU"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "texdou"


def _cli_options():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--env-file", dest="env_file")
    parser.add_argument("--upload-dir", dest="upload_dir")
    parser.add_argument("--chroma-dir", dest="chroma_dir")
    return parser.parse_known_args()[0]


def _require_absolute_path(value: str, *, kind: str) -> Path:
    candidate = Path(value.strip().strip('"').strip("'")).expanduser()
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


def _ask_path(label: str, suggested: str, *, kind: str, confirm_empty=False) -> Path:
    while True:
        print(f"\n{label}")
        print(f"Proposition : {suggested}")
        try:
            entered = input("Chemin absolu (Entrée = proposition) : ").strip()
        except EOFError as exc:
            raise RuntimeError("Saisie interactive indisponible : terminal requis.") from exc
        raw = entered or suggested
        try:
            path = _require_absolute_path(raw, kind=kind)
        except (ValueError, OSError) as exc:
            print(f"[ERREUR] {exc} Réessayez.", file=sys.stderr)
            continue
        if confirm_empty:
            try:
                is_empty = not any(path.iterdir())
            except OSError as exc:
                print(f"[ERREUR] Dossier inaccessible : {exc}", file=sys.stderr)
                continue
            if is_empty:
                print("[ATTENTION] Le dossier ChromaDB est vide : aucune base existante n'y a été détectée.")
                try:
                    answer = input("Utiliser malgré tout ce dossier vide ? [o/N] : ").strip().lower()
                except EOFError as exc:
                    raise RuntimeError("Confirmation interactive indisponible.") from exc
                if answer not in ("o", "oui", "y", "yes"):
                    print("Veuillez choisir un autre répertoire ChromaDB.")
                    continue
        return path


def _decrypt_env(path: Path) -> dict[str, str]:
    raw = path.read_bytes()
    if len(raw) <= 16:
        raise RuntimeError("backend.env invalide : contenu chiffré incomplet.")
    salt, token = raw[:16], raw[16:]
    while True:
        try:
            password = getpass.getpass("Mot de passe de démarrage : ").encode("utf-8")
        except EOFError as exc:
            raise RuntimeError("Impossible de lire le mot de passe depuis ce terminal.") from exc
        key = base64.urlsafe_b64encode(
            Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password)
        )
        try:
            content = Fernet(key).decrypt(token).decode("utf-8")
        except InvalidToken:
            print("[ERREUR] Mot de passe incorrect. Réessayez.", file=sys.stderr)
            continue
        values = dotenv_values(stream=io.StringIO(content))
        return {k: v for k, v in values.items() if v is not None}


print("\n" + "=" * 48)
print(" TEXDOU - CONFIGURATION AU DÉMARRAGE")
print("=" * 48)
options = _cli_options()
DEFAULT_DATA = _default_data_directory()
DEFAULT_ENV = _base_directory() / "backend.env"
ENV_FILE = _ask_path(
    "[1/3] Fichier backend.env chiffré (ENV_FILE)",
    options.env_file or os.environ.get("ENV_FILE") or str(DEFAULT_ENV),
    kind="file",
)
# Conserver les valeurs d'environnement du processus comme prioritaires sur le fichier chiffré.
# Les chemins choisis interactivement sont appliqués après chargement.
decrypted_values = _decrypt_env(ENV_FILE)
for name, value in decrypted_values.items():
    os.environ.setdefault(name, value)
os.environ["ENV_FILE"] = str(ENV_FILE)

UPLOAD_DIR = _ask_path(
    "[2/3] Dossier de téléversements (UPLOAD_DIR)",
    options.upload_dir or os.environ.get("UPLOAD_DIR") or str(DEFAULT_DATA / "uploads"),
    kind="directory",
)
CHROMA_DIR = _ask_path(
    "[3/3] Base vectorielle (CHROMA_DIR)",
    options.chroma_dir or os.environ.get("CHROMA_DIR") or str(DEFAULT_DATA / "chromadb"),
    kind="directory", confirm_empty=True,
)
os.environ["UPLOAD_DIR"] = str(UPLOAD_DIR)
os.environ["CHROMA_DIR"] = str(CHROMA_DIR)
print("\n[OK] Configuration validée. Démarrage de FastAPI...\n")
