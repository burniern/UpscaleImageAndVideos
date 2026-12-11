"""Serveur local : interface web + API."""
from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db, enhance, sync, tools, worker
from .version import code_version
from .publisher import cancel_remote
from .uploadpost import Client, UploadPostError

STATIC_DIR = Path(__file__).resolve().parent / "static"
FORMATS = {"feed", "reel", "story"}
TARGETS = {"instagram", "facebook"}

log = logging.getLogger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    sync.load()  # comptes et réglages synchronisés (dossier config/)
    worker.start()
    threading.Thread(target=tools.ai_available, daemon=True).start()  # test IA en arrière-plan
    yield


app = FastAPI(title="Publieur Instagram & Facebook", lifespan=lifespan)
db.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/media", StaticFiles(directory=db.MEDIA_DIR), name="media")


VERSION = code_version()


@app.middleware("http")
async def no_stale_pages(request, call_next):
    """Après une mise à jour, le navigateur doit recharger la page et ses scripts."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/version")
def version():
    return {"version": VERSION}


@app.post("/api/quit")
def quit_app():
    """Demandé par run.py quand une nouvelle version vient d'être installée."""
    threading.Thread(target=lambda: (time.sleep(0.5), os._exit(0)), daemon=True).start()
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


# ======================================================================
# État et compte Upload-Post
# ======================================================================

def _accounts() -> dict:
    return db.get_setting("uploadpost_accounts") or {}


@app.get("/api/status")
def status():
    ai_ok = tools._ai_ok  # None tant que le test n'est pas terminé
    acc = _accounts()
    return {
        "has_key": bool(db.get_setting("uploadpost_api_key")),
        "connected": bool(db.get_setting("uploadpost_api_key") and db.get_setting("uploadpost_user")),
        "profile": db.get_setting("uploadpost_user"),
        "instagram": acc.get("instagram"),
        "facebook": acc.get("facebook"),
        "page_name": db.get_setting("facebook_page_name"),
        "reconnect": acc.get("reconnect") or [],
        "tools": tools.tools_status(),
        "ai": {"ok": ai_ok, "error": tools._ai_error},
        "sync": sync.state(),
    }


def _client(key: str | None = None) -> Client:
    try:
        return Client(key or db.get_setting("uploadpost_api_key") or "")
    except UploadPostError as e:
        raise HTTPException(400, str(e))


def _profiles(c: Client) -> list[dict]:
    try:
        return c.profiles()
    except UploadPostError as e:
        raise HTTPException(400, str(e))


def _store_profile(p: dict) -> None:
    db.set_setting("uploadpost_user", p["username"])
    db.set_setting("uploadpost_accounts", {"instagram": p.get("instagram"), "facebook": p.get("facebook"),
                                           "reconnect": p.get("reconnect") or []})


def _account_view(profiles: list[dict] | None = None) -> dict:
    key = db.get_setting("uploadpost_api_key") or ""
    return {
        "has_key": bool(key),
        "key_hint": ("…" + key[-4:]) if len(key) >= 8 else "",
        "profile": db.get_setting("uploadpost_user"),
        "profiles": profiles,
        "page_id": db.get_setting("facebook_page_id"),
        "page_name": db.get_setting("facebook_page_name"),
        "status": status(),
    }


@app.get("/api/account")
def get_account():
    return _account_view()


@app.post("/api/account/key")
def save_key(payload: dict = Body(...)):
    key = str(payload.get("api_key", "")).strip()
    if len(key) < 10:
        raise HTTPException(400, "Collez la clé d'API complète (Upload-Post → API Keys).")
    profiles = _profiles(_client(key))  # vérifie la clé avant de l'enregistrer
    db.set_setting("uploadpost_api_key", key)
    current = db.get_setting("uploadpost_user")
    if not any(p["username"] == current for p in profiles):
        db.delete_setting("uploadpost_user")
        db.delete_setting("uploadpost_accounts")
        if len(profiles) == 1:
            _store_profile(profiles[0])
            _auto_page()
    sync.save("Clé Upload-Post")
    return _account_view(profiles)


@app.get("/api/account/profiles")
def list_profiles():
    profiles = _profiles(_client())
    current = next((p for p in profiles if p["username"] == db.get_setting("uploadpost_user")), None)
    if current:
        before = _accounts()
        _store_profile(current)
        if _accounts() != before:
            sync.save("Comptes connectés à Upload-Post")
    return _account_view(profiles)


@app.post("/api/account/profile")
def select_profile(payload: dict = Body(...)):
    name = str(payload.get("username", "")).strip()
    profiles = _profiles(_client())
    p = next((p for p in profiles if p["username"] == name), None)
    if not p:
        raise HTTPException(404, "Profil inconnu.")
    if p["username"] != db.get_setting("uploadpost_user"):
        db.delete_setting("facebook_page_id")
        db.delete_setting("facebook_page_name")
    _store_profile(p)
    _auto_page()
    sync.save(f"Profil Upload-Post {name}")
    return _account_view(profiles)


@app.post("/api/account/create-profile")
def create_profile(payload: dict = Body(...)):
    name = str(payload.get("username", "")).strip()
    if not re.fullmatch(r"[\w\-]{2,40}", name):
        raise HTTPException(400, "Nom de profil : 2 à 40 lettres, chiffres, - ou _ (sans espace).")
    c = _client()
    try:
        c.create_profile(name)
    except UploadPostError as e:
        raise HTTPException(400, str(e))
    return select_profile({"username": name})


def _auto_page() -> None:
    """Une seule Page Facebook gérée : on la choisit d'office."""
    if db.get_setting("facebook_page_id") or not (_accounts().get("facebook")):
        return
    try:
        pages = _client().facebook_pages(db.get_setting("uploadpost_user"))
    except HTTPException:
        return
    if len(pages) == 1:
        db.set_setting("facebook_page_id", pages[0]["id"])
        db.set_setting("facebook_page_name", pages[0]["name"])


@app.get("/api/account/pages")
def list_pages():
    user = db.get_setting("uploadpost_user")
    if not user:
        raise HTTPException(400, "Choisissez d'abord un profil.")
    return {"pages": _client().facebook_pages(user), "selected": db.get_setting("facebook_page_id")}


@app.post("/api/account/page")
def select_page(payload: dict = Body(...)):
    pid = str(payload.get("page_id") or "").strip()
    if pid:
        db.set_setting("facebook_page_id", pid)
        db.set_setting("facebook_page_name", str(payload.get("name") or pid))
    else:  # page par défaut du profil
        db.delete_setting("facebook_page_id")
        db.delete_setting("facebook_page_name")
    sync.save("Page Facebook")
    return _account_view()


@app.get("/api/account/connect-link")
def connect_link():
    user = db.get_setting("uploadpost_user")
    if not user:
        raise HTTPException(400, "Choisissez d'abord un profil.")
    return {"url": _client().connect_link(user)}


@app.post("/api/test")
def test_connection():
    c = _client()
    profiles = _profiles(c)
    p = next((p for p in profiles if p["username"] == db.get_setting("uploadpost_user")), None)
    if not p:
        raise HTTPException(400, "Le profil choisi n'existe plus chez Upload-Post.")
    _store_profile(p)
    out = {"instagram": p.get("instagram"), "facebook": p.get("facebook"), "reconnect": p.get("reconnect")}
    try:
        me = c.me()
        info = me.get("user") if isinstance(me.get("user"), dict) else me
        plan = info.get("plan") or info.get("subscription") or info.get("plan_name")
        if isinstance(plan, dict):
            plan = plan.get("name") or plan.get("id")
        if plan:
            out["plan"] = str(plan)
    except UploadPostError:
        pass
    return out


@app.post("/api/disconnect")
def disconnect():
    for k in sync.SECRET_KEYS:
        db.delete_setting(k)
    sync.save("Déconnexion d'Upload-Post")
    return status()


# ======================================================================
# Publications
# ======================================================================

def _validate(fmt: str, targets: list[str], kinds: list[str], caption: str) -> None:
    if fmt not in FORMATS:
        raise HTTPException(400, "Format inconnu.")
    if not targets or not set(targets) <= TARGETS:
        raise HTTPException(400, "Choisissez Instagram et/ou Facebook.")
    if not kinds:
        raise HTTPException(400, "Ajoutez au moins un fichier.")
    if None in kinds:
        raise HTTPException(400, "Type de fichier non pris en charge (images JPG/PNG/HEIC/WebP, vidéos MP4/MOV).")
    if len(kinds) > 10:
        raise HTTPException(400, "10 fichiers au maximum.")
    if fmt == "reel" and (len(kinds) != 1 or kinds[0] != "video"):
        raise HTTPException(400, "Un Reel doit contenir exactement une vidéo.")
    if "instagram" in targets:
        if len(caption) > 2200:
            raise HTTPException(400, "Instagram limite la légende à 2200 caractères.")
        if len(re.findall(r"#\w+", caption)) > 30:
            raise HTTPException(400, "Instagram limite à 30 hashtags.")


def _safe_name(name: str) -> str:
    base = re.sub(r"[^\w.\-]+", "_", Path(name).name)[-80:]
    return base or "fichier"


@app.post("/api/posts")
async def create_post(
    files: list[UploadFile] = File(...),
    format: str = Form(...),
    targets: str = Form(...),
    caption: str = Form(""),
    ai_upscale: bool = Form(True),
    retouch: bool = Form(True),
    stabilize: bool = Form(True),
):
    tlist = [t for t in targets.split(",") if t]
    kinds = [enhance.kind_of(f.filename or "") for f in files]
    _validate(format, tlist, kinds, caption)
    options = {"ai_upscale": ai_upscale, "retouch": retouch, "stabilize": stabilize}
    if not caption.strip() and format != "story":
        default = (db.get_setting("default_hashtags") or "").strip()
        caption = f"\n\n{default}" if default else ""
    pid = db.create_post(format, caption, tlist, options)
    post_dir = db.MEDIA_DIR / str(pid)
    post_dir.mkdir(parents=True, exist_ok=True)
    stored = []
    try:
        for i, (f, kind) in enumerate(zip(files, kinds)):
            name = f"{i:02d}_{_safe_name(f.filename or 'fichier')}"
            with open(post_dir / name, "wb") as out:
                shutil.copyfileobj(f.file, out, length=4 * 1024 * 1024)
            stored.append({"name": name, "original": f.filename, "kind": kind, "progress": 0,
                           "stage": "En attente de traitement"})
    except Exception:
        shutil.rmtree(post_dir, ignore_errors=True)
        db.delete_post(pid)
        raise
    db.update_post(pid, files=stored, status="queued")
    worker.processing_loop.poke()
    return db.get_post(pid)


@app.get("/api/posts")
def list_posts():
    return db.list_posts()


def _get(pid: int) -> dict:
    post = db.get_post(pid)
    if not post:
        raise HTTPException(404, "Publication introuvable.")
    return post


@app.get("/api/posts/{pid}")
def get_post(pid: int):
    return _get(pid)


def _parse_when(value: str | None) -> str:
    if not value:
        return db.now_utc()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, "Date de programmation invalide.")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(db.to_utc_str(dt), db.now_utc())


@app.post("/api/posts/{pid}/publish")
def publish_post(pid: int, payload: dict = Body(...)):
    post = _get(pid)
    if post["status"] not in ("ready", "cancelled"):
        raise HTTPException(400, "Cette publication n'est pas prête.")
    caption = str(payload.get("caption", post["caption"]))
    _validate(post["format"], post["targets"], [f["kind"] for f in post["files"]], caption)
    if post["format"] != "story" and not re.sub(r"#\w+", "", caption).strip():
        raise HTTPException(400, "La légende est obligatoire : écrivez le texte de la publication.")
    if not (db.get_setting("uploadpost_api_key") and db.get_setting("uploadpost_user")):
        raise HTTPException(400, "Connectez d'abord Upload-Post (onglet Paramètres).")
    try:  # comptes à jour (connectés / à reconnecter)
        p = next((p for p in _client().profiles() if p["username"] == db.get_setting("uploadpost_user")), None)
        if p:
            _store_profile(p)
    except UploadPostError:
        pass
    acc = _accounts()
    for t in post["targets"]:
        name = "Instagram" if t == "instagram" else "Facebook"
        if not acc.get(t):
            raise HTTPException(400, f"{name} n'est pas connecté au profil Upload-Post (Paramètres → Connecter).")
        if t in (acc.get("reconnect") or []):
            raise HTTPException(400, f"{name} doit être reconnecté dans Upload-Post (Paramètres → Connecter).")
    db.update_post(pid, caption=caption, scheduled_at=_parse_when(payload.get("scheduled_at")),
                   status="scheduled", results={})
    worker.publishing_loop.poke()
    return db.get_post(pid)


@app.post("/api/posts/{pid}/reprocess")
def reprocess(pid: int, payload: dict = Body(default={})):
    post = _get(pid)
    if post["status"] not in ("ready", "process_error", "cancelled"):
        raise HTTPException(400, "Impossible de relancer le traitement maintenant.")
    options = {**post["options"], **{k: bool(v) for k, v in payload.items()
                                     if k in ("ai_upscale", "retouch", "stabilize")}}
    shutil.rmtree(db.MEDIA_DIR / str(pid) / "prepared", ignore_errors=True)
    files = [{"name": f["name"], "original": f["original"], "kind": f["kind"], "progress": 0,
              "stage": "En attente de traitement"} for f in post["files"]]
    db.update_post(pid, files=files, options=options, status="queued")
    worker.processing_loop.poke()
    return db.get_post(pid)


@app.post("/api/posts/{pid}/retry")
def retry(pid: int):
    post = _get(pid)
    if post["status"] not in ("error", "partial"):
        raise HTTPException(400, "Rien à relancer.")
    db.update_post(pid, status="scheduled", scheduled_at=db.now_utc())
    worker.publishing_loop.poke()
    return db.get_post(pid)


@app.post("/api/posts/{pid}/cancel")
def cancel(pid: int):
    post = _get(pid)
    if post["status"] == "remote_scheduled":
        try:
            cancel_remote(post)
        except UploadPostError as e:
            raise HTTPException(400, f"Annulation refusée par Upload-Post : {e}")
    elif post["status"] != "scheduled":
        raise HTTPException(400, "Seule une publication programmée peut être annulée.")
    db.update_post(pid, status="cancelled", results={})
    return db.get_post(pid)


@app.delete("/api/posts/{pid}")
def delete(pid: int):
    post = _get(pid)
    if post["status"] in ("processing", "publishing"):
        raise HTTPException(400, "Traitement ou publication en cours : patientez.")
    db.delete_post(pid)
    shutil.rmtree(db.MEDIA_DIR / str(pid), ignore_errors=True)
    return {"ok": True}


# ======================================================================
# Hashtags
# ======================================================================

def _clean_tags(text: str) -> str:
    """Normalise une liste de hashtags : '#' ajouté, doublons retirés, un espace entre chaque."""
    seen, out = set(), []
    for raw in re.split(r"[\s,;]+", text or ""):
        tag = raw.strip().lstrip("#")
        if not tag:
            continue
        if not re.fullmatch(r"[\w]+", tag):
            raise HTTPException(400, f"Hashtag invalide : « {raw} » (lettres, chiffres et _ uniquement).")
        if tag.lower() not in seen:
            seen.add(tag.lower())
            out.append("#" + tag)
    if len(out) > 30:
        raise HTTPException(400, "Instagram limite à 30 hashtags par publication.")
    return " ".join(out)


@app.get("/api/hashtags")
def get_hashtags():
    return {"groups": db.get_setting("hashtag_groups", []) or [],
            "default": db.get_setting("default_hashtags", "") or ""}


@app.post("/api/hashtags")
def save_hashtags(payload: dict = Body(...)):
    groups = []
    for g in payload.get("groups", []):
        name = str(g.get("name", "")).strip()
        if not name:
            raise HTTPException(400, "Chaque groupe doit avoir un nom.")
        groups.append({"name": name[:60], "tags": _clean_tags(str(g.get("tags", "")))})
    db.set_setting("hashtag_groups", groups)
    db.set_setting("default_hashtags", _clean_tags(str(payload.get("default", ""))))
    sync.save("Hashtags")
    return get_hashtags()


# ======================================================================
# Synchronisation entre PC
# ======================================================================

@app.post("/api/sync/password")
def sync_password(payload: dict = Body(...)):
    try:
        sync.set_password(str(payload.get("password", "")))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return status()


@app.post("/api/sync/unlock")
def sync_unlock(payload: dict = Body(...)):
    try:
        sync.unlock(str(payload.get("password", "")))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return status()
