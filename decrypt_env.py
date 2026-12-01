import getpass, base64
from pathlib import Path
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

PATH = Path(r"C:\Users\mami\Desktop\backend_exe\backend.env")

raw = PATH.read_bytes()
salt, token = raw[:16], raw[16:]
pwd = getpass.getpass("Mot de passe: ").encode()
key = base64.urlsafe_b64encode(Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(pwd))
PATH.write_bytes(Fernet(key).decrypt(token))
print("Fichier déchiffré sur place.")