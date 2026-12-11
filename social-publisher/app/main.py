"""Serveur local : interface web + API."""
from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import threading
import urllib.parse
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import db, enhance, sync, tools, worker
from .meta_api import Graph, MetaError

PORT = int(os.environ.get("APP_PORT", "8000"))
REDIRECT_URI = f"http://localhost:{PORT}/auth/callback"
SCOPES = [
    "pages_show_list", "pages_read_engagement", "pages_manage_posts",
    "instagram_basic", "instagram_content_publish", "business_management",
]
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


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


def graph() -> Graph:
    return Graph(db.get_setting("graph_version") or None)


# ======================================================================
# État, réglages, connexion
# ======================================================================

@app.get("/api/status")
def status():
    ai_ok = tools._ai_ok  # None tant que le test n'est pas terminé
    return {
        "app_configured": bool(db.get_setting("app_id") and db.get_setting("app_secret")),
        "connected": bool(db.get_setting("page_token")),
        "page_name": db.get_setting("page_name"),
        "ig_username": db.get_setting("ig_username"),
        "has_instagram": bool(db.get_setting("ig_user_id")),
        "tools": tools.tools_status(),
        "ai": {"ok": ai_ok, "error": tools._ai_error},
        "sync": sync.state(),
    }


@app.get("/api/settings")
def get_settings():
    return {
        "app_id": db.get_setting("app_id", ""),
        "has_secret": bool(db.get_setting("app_secret")),
        "graph_version": db.get_setting("graph_version", "") or "",
        "redirect_uri": REDIRECT_URI,
    }


@app.post("/api/settings")
def save_settings(payload: dict = Body(...)):
    if "app_id" in payload:
        db.set_setting("app_id", str(payload["app_id"]).strip())
    if payload.get("app_secret"):
        db.set_setting("app_secret", str(payload["app_secret"]).strip())
    if "graph_version" in payload:
        v = str(payload["graph_version"]).strip()
        if v and not re.fullmatch(r"v\d+\.\d+", v):
            raise HTTPException(400, "Version invalide (format attendu : v23.0).")
        db.set_setting("graph_version", v)
    sync.save("Réglages de l'application Meta")
    return get_settings()


_oauth_states: set[str] = set()


@app.get("/auth/login")
def auth_login():
    app_id = db.get_setting("app_id")
    if not app_id:
        raise HTTPException(400, "Renseignez d'abord l'identifiant de l'application Meta.")
    state = secrets.token_urlsafe(16)
    _oauth_states.add(state)
    q = urllib.parse.urlencode({
        "client_id": app_id, "redirect_uri": REDIRECT_URI, "state": state,
        "scope": ",".join(SCOPES), "response_type": "code",
    })
    return RedirectResponse(f"https://www.facebook.com/{graph().version}/dialog/oauth?{q}")


@app.get("/auth/callback")
def auth_callback(code: str | None = None, state: str | None = None, error_description: str | None = None):
    if error_description:
        return RedirectResponse("/#settings?error=" + urllib.parse.quote(error_description))
    if not code or state not in _oauth_states:
        return RedirectResponse("/#settings?error=" + urllib.parse.quote("Réponse de connexion invalide."))
    _oauth_states.discard(state)
    try:
        res = graph().get("oauth/access_token", client_id=db.get_setting("app_id"),
                          client_secret=db.get_setting("app_secret"), redirect_uri=REDIRECT_URI, code=code)
        _store_user_token(res["access_token"])
    except MetaError as e:
        return RedirectResponse("/#settings?error=" + urllib.parse.quote(str(e)))
    return RedirectResponse("/#settings?ok=1")


@app.post("/api/token")
def manual_token(payload: dict = Body(...)):
    token = str(payload.get("token", "")).strip()
    if not token:
        raise HTTPException(400, "Jeton vide.")
    try:
        pages = _store_user_token(token)
    except MetaError as e:
        raise HTTPException(400, str(e))
    return {"pages": pages}


def _store_user_token(token: str) -> list[dict]:
    g = graph()
    app_id, secret = db.get_setting("app_id"), db.get_setting("app_secret")
    if app_id and secret:  # jeton longue durée -> jetons de Page sans expiration
        try:
            token = g.get("oauth/access_token", grant_type="fb_exchange_token", client_id=app_id,
                          client_secret=secret, fb_exchange_token=token)["access_token"]
        except MetaError as e:
            log.warning("Échange en jeton longue durée impossible : %s", e)
    res = g.get("me/accounts", token, fields="id,name,access_token,instagram_business_account{id,username}",
                limit=100)
    pages = res.get("data", [])
    if not pages:
        raise MetaError("Aucune Page Facebook trouvée pour ce compte (vérifiez les autorisations accordées).")
    db.set_setting("pages", pages)
    if len(pages) == 1:
        _select_page(pages[0]["id"])
    else:
        sync.save("Liste des Pages Facebook")
    return _public_pages(pages)


def _public_pages(pages: list[dict]) -> list[dict]:
    return [{
        "id": p["id"], "name": p.get("name"),
        "instagram": (p.get("instagram_business_account") or {}).get("username"),
    } for p in pages]


def _select_page(page_id: str) -> None:
    pages = db.get_setting("pages", [])
    page = next((p for p in pages if p["id"] == page_id), None)
    if not page:
        raise HTTPException(404, "Page inconnue.")
    ig = page.get("instagram_business_account") or {}
    db.set_setting("page_id", page["id"])
    db.set_setting("page_name", page.get("name"))
    db.set_setting("page_token", page["access_token"])
    db.set_setting("ig_user_id", ig.get("id"))
    db.set_setting("ig_username", ig.get("username"))
    sync.save(f"Connexion à la Page {page.get('name')}")


@app.get("/api/pages")
def list_pages():
    return {"pages": _public_pages(db.get_setting("pages", [])), "selected": db.get_setting("page_id")}


@app.post("/api/pages/select")
def select_page(payload: dict = Body(...)):
    _select_page(str(payload.get("page_id")))
    return status()


@app.post("/api/test")
def test_connection():
    token, page_id, ig = db.get_setting("page_token"), db.get_setting("page_id"), db.get_setting("ig_user_id")
    if not token:
        raise HTTPException(400, "Non connecté.")
    out = {}
    try:
        out["facebook"] = graph().get(page_id, token, fields="name")["name"]
        if ig:
            out["instagram"] = "@" + graph().get(ig, token, fields="username")["username"]
            lim = graph().get(f"{ig}/content_publishing_limit", token, fields="quota_usage,config")
            d = (lim.get("data") or [{}])[0]
            total = (d.get("config") or {}).get("quota_total")
            if total:
                out["quota"] = f"{d.get('quota_usage', 0)} / {total} publications Instagram sur 24 h"
    except MetaError as e:
        raise HTTPException(400, str(e))
    return out


@app.post("/api/disconnect")
def disconnect():
    for k in ("pages", "page_id", "page_name", "page_token", "ig_user_id", "ig_username"):
        db.delete_setting(k)
    sync.save("Déconnexion des comptes")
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
    if not db.get_setting("page_token"):
        raise HTTPException(400, "Connectez d'abord votre Page Facebook (onglet Paramètres).")
    if "instagram" in post["targets"] and not db.get_setting("ig_user_id"):
        raise HTTPException(400, "Aucun compte Instagram professionnel n'est lié à la Page choisie.")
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
    if post["status"] != "scheduled":
        raise HTTPException(400, "Seule une publication programmée peut être annulée.")
    db.update_post(pid, status="cancelled")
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
