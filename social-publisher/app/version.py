"""Empreinte du code installé : permet de savoir si l'application déjà ouverte
est une ancienne version (après une mise à jour) et doit être redémarrée."""
import hashlib
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent


def code_version() -> str:
    h = hashlib.sha256()
    for p in sorted(APP_DIR.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix in (".py", ".html", ".js", ".css"):
            h.update(p.relative_to(APP_DIR).as_posix().encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:16]
