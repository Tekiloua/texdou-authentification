import base64, getpass, io, os, sys
from pathlib import Path
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from dotenv import load_dotenv

if sys.platform == "win32":
    DEFAULT_ENV = Path(r"C:\Users\mami\Desktop\backend_exe\backend.env")
    DEFAULT_DATA = Path(r"C:\Users\mami\Desktop\backend_exe")
else:
    DEFAULT_ENV = Path("/etc/monbackend/backend.env")
    DEFAULT_DATA = Path("/var/lib/monbackend")

env_path = Path(os.getenv("ENV_FILE", str(DEFAULT_ENV)))
if not env_path.is_file():
    raise RuntimeError(f"Fichier introuvable : {env_path}")

raw = env_path.read_bytes()
salt, token = raw[:16], raw[16:]

pwd = getpass.getpass("Mot de passe de démarrage: ").encode()
key = base64.urlsafe_b64encode(Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(pwd))
try:
    content = Fernet(key).decrypt(token).decode()
except InvalidToken:
    raise SystemExit("Mot de passe incorrect.")

load_dotenv(stream=io.StringIO(content))

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", str(DEFAULT_DATA / "uploads")))
CHROMA_DIR = Path(os.getenv("CHROMA_DIR", str(DEFAULT_DATA / "chromadb")))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
CHROMA_DIR.mkdir(parents=True, exist_ok=True)