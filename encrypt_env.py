import os, getpass, base64
from pathlib import Path
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

PATH = Path(r"C:\Users\mami\Desktop\backend_exe\backend.env")

pwd = getpass.getpass("Mot de passe: ").encode()
if pwd != getpass.getpass("Confirmer: ").encode():
    raise SystemExit("Les mots de passe diffèrent.")

salt = os.urandom(16)
key = base64.urlsafe_b64encode(Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(pwd))
PATH.write_bytes(salt + Fernet(key).encrypt(PATH.read_bytes()))
print("Fichier chiffré sur place.")