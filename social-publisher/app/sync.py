"""Synchronisation des comptes et réglages entre plusieurs PC via le dépôt Git.

- config/reglages.json : réglages non sensibles (groupes de hashtags, hashtags par défaut).
- config/comptes.enc   : identifiants Meta et jetons d'accès, CHIFFRÉS par mot de passe
                         (scrypt + Fernet/AES). Sans le mot de passe, le fichier est inutilisable.
- data/cle_locale      : clé dérivée du mot de passe, gardée sur ce PC seulement (non versionnée),
                         pour ne demander le mot de passe qu'une fois par PC.

Après chaque modification, les fichiers de config sont envoyés sur Git (commit + push)
en arrière-plan. start.bat récupère les modifications (git pull) à chaque lancement.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import threading

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import db, tools

log = logging.getLogger("sync")

CONFIG_DIR = db.ROOT_DIR / "config"
PLAIN_FILE = CONFIG_DIR / "reglages.json"
SECRET_FILE = CONFIG_DIR / "comptes.enc"
LOCAL_KEY = db.DATA_DIR / "cle_locale"

PLAIN_KEYS = ["hashtag_groups", "default_hashtags"]
# Chiffrés : la clé Upload-Post publie sur les comptes, et le dépôt est public.
SECRET_KEYS = ["uploadpost_api_key", "uploadpost_user", "uploadpost_accounts",
               "facebook_page_id", "facebook_page_name"]

_git_state = {"status": "idle", "message": ""}
_git_lock = threading.Lock()


# ---------------------------------------------------------------- chiffrement

KDF_N = 2 ** 17      # coût de scrypt (~128 Mo, ~0,5 s) : rend les essais de mots de passe très lents
MIN_PASSWORD = 12


def _derive(password: str, salt: bytes, n: int = KDF_N) -> bytes:
    kdf = Scrypt(salt=salt, length=32, n=n, r=8, p=1)
    return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))


def _read_local_key() -> tuple[bytes, bytes] | None:
    try:
        d = json.loads(LOCAL_KEY.read_text(encoding="utf-8"))
        return base64.b64decode(d["salt"]), d["key"].encode()
    except (OSError, ValueError, KeyError):
        return None


def _write_local_key(salt: bytes, key: bytes) -> None:
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOCAL_KEY.write_text(json.dumps({"salt": base64.b64encode(salt).decode(), "key": key.decode()}),
                         encoding="utf-8")


def _read_secret_file() -> dict | None:
    try:
        return json.loads(SECRET_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


_admin: bool | None = None


def admin_install() -> bool:
    global _admin
    if _admin is None:
        _admin = is_admin_install()
    return _admin


def state() -> dict:
    enc = _read_secret_file()
    local = _read_local_key()
    unlocked = bool(local and enc and base64.b64decode(enc["salt"]) == local[0]) or bool(local and not enc)
    return {
        "file_exists": enc is not None,
        "has_password": local is not None,
        "locked": enc is not None and not unlocked,
        "git": dict(_git_state),
        "admin": admin_install(),
    }


def set_password(password: str) -> None:
    """Première configuration sur ce PC (aucun fichier chiffré existant)."""
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Le mot de passe doit contenir au moins {MIN_PASSWORD} caractères "
                         "(le fichier chiffré est public : utilisez le bouton « Générer »).")
    if _read_secret_file():
        raise ValueError("Un fichier de comptes existe déjà : utilisez « Déverrouiller » avec son mot de passe.")
    salt = os.urandom(16)
    _write_local_key(salt, _derive(password, salt))
    save()


def unlock(password: str) -> None:
    enc = _read_secret_file()
    if not enc:
        raise ValueError("Aucun fichier de comptes à déverrouiller.")
    salt = base64.b64decode(enc["salt"])
    key = _derive(password, salt, int(enc.get("n", 2 ** 15)))
    try:
        Fernet(key).decrypt(enc["data"].encode())
    except InvalidToken:
        raise ValueError("Mot de passe incorrect.")
    _write_local_key(salt, key)
    load()


# ---------------------------------------------------------------- import / export

def load() -> None:
    """Charge config/ dans la base locale (au démarrage et après un déverrouillage)."""
    # Réglages partagés : appliqués seulement s'ils ont changé depuis le dernier chargement,
    # pour ne pas écraser ce qui a été modifié localement entre-temps.
    try:
        raw = PLAIN_FILE.read_text(encoding="utf-8")
        digest = hashlib.sha256(raw.encode()).hexdigest()
        if digest != db.get_setting("_reglages_hash"):
            plain = json.loads(raw)
            for k in PLAIN_KEYS:
                if k in plain:
                    db.set_setting(k, plain[k])
            db.set_setting("_reglages_hash", digest)
    except (OSError, ValueError):
        pass
    enc, local = _read_secret_file(), _read_local_key()
    if not enc or not local or base64.b64decode(enc["salt"]) != local[0]:
        return
    try:
        secrets = json.loads(Fernet(local[1]).decrypt(enc["data"].encode()))
    except InvalidToken:
        log.warning("Clé locale invalide pour comptes.enc : nouveau mot de passe requis.")
        LOCAL_KEY.unlink(missing_ok=True)
        return
    for k in SECRET_KEYS:
        if secrets.get(k) is None:
            db.delete_setting(k)
        else:
            db.set_setting(k, secrets[k])


def save(message: str = "Mise à jour des comptes et réglages") -> None:
    """Écrit config/ depuis la base locale puis l'envoie sur Git en arrière-plan."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    plain = {k: db.get_setting(k) for k in PLAIN_KEYS}
    raw = json.dumps(plain, ensure_ascii=False, indent=2)
    PLAIN_FILE.write_text(raw, encoding="utf-8")
    db.set_setting("_reglages_hash", hashlib.sha256(raw.encode()).hexdigest())
    local = _read_local_key()
    enc = _read_secret_file()
    if local and (not enc or base64.b64decode(enc["salt"]) == local[0]):
        secrets = {k: db.get_setting(k) for k in SECRET_KEYS}
        token = Fernet(local[1]).encrypt(json.dumps(secrets).encode()).decode()
        n = int(enc.get("n", 2 ** 15)) if enc else KDF_N
        SECRET_FILE.write_text(json.dumps({"v": 1, "n": n, "salt": base64.b64encode(local[0]).decode(),
                                           "data": token}, indent=1), encoding="utf-8")
    threading.Thread(target=_git_push, args=(message,), daemon=True).start()


# ---------------------------------------------------------------- Git

def is_admin_install() -> bool:
    """Installation « administrateur » = dossier issu d'un git clone (peut envoyer sur Git)."""
    import shutil

    return bool(shutil.which("git")) and _git("rev-parse", "--is-inside-work-tree").returncode == 0


def _git(*args: str):
    return tools.run(["git", "-C", db.ROOT_DIR, *args], timeout=120)


def _git_push(message: str) -> None:
    import shutil

    off_msg = ("Réglages enregistrés sur ce PC uniquement "
               "(seul l'administrateur partage les réglages avec tout le monde).")
    if not shutil.which("git"):
        _git_state.update(status="off", message=off_msg)
        return
    with _git_lock:
        if _git("rev-parse", "--is-inside-work-tree").returncode != 0:
            _git_state.update(status="off", message=off_msg)
            return
        _git_state.update(status="running", message="Envoi des réglages vers Git…")
        _git("add", "config")
        if _git("diff", "--cached", "--quiet", "--", "config").returncode == 0:
            _git_state.update(status="ok", message="Réglages déjà à jour sur Git.")
            return
        c = _git("commit", "-m", message, "--", "config")
        if c.returncode != 0:
            _git_state.update(status="error", message="Commit impossible : " + (c.stderr or c.stdout).strip()[-200:])
            return
        p = _git("push")
        if p.returncode != 0:
            _git("pull", "--rebase", "--autostash")
            p = _git("push")
        if p.returncode != 0:
            _git_state.update(status="error",
                              message="Réglages enregistrés sur ce PC mais pas envoyés sur Git : "
                                      + (p.stderr or p.stdout).strip()[-200:])
        else:
            _git_state.update(status="ok", message="Réglages synchronisés sur Git.")
