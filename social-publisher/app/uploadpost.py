"""Client minimal de l'API Upload-Post (https://www.upload-post.com).

Upload-Post est un service qui possède sa propre application Meta validée :
on y connecte une fois Instagram et la Page Facebook, puis on publie avec une
simple clé d'API. Champs et routes repris du SDK officiel (pip upload-post).
Les réponses sont lues avec prudence : leur forme exacte peut varier.
"""
from __future__ import annotations

import logging
import mimetypes
from pathlib import Path
from typing import Any

import requests
from requests_toolbelt import MultipartEncoder

BASE_URL = "https://api.upload-post.com/api"
DASHBOARD_URL = "https://app.upload-post.com/manage-users"

log = logging.getLogger("uploadpost")

RUNNING = {"pending", "queued", "processing", "in_progress", "uploading", "scheduled", "started"}
FAILED = {"failed", "error", "retryable", "rejected", "withdrawn", "expired", "not_found", "cancelled", "canceled"}
SUCCESS = {"completed", "success", "succeeded", "done", "published", "finished"}


class UploadPostError(Exception):
    pass


def _message(body: Any, default: str) -> str:
    if isinstance(body, dict):
        for k in ("message", "error", "detail", "msg"):
            v = body.get(k)
            if isinstance(v, str) and v:
                return v
            if isinstance(v, dict) and isinstance(v.get("message"), str):
                return v["message"]
    return default


class Client:
    def __init__(self, api_key: str, timeout: float = 60):
        if not api_key:
            raise UploadPostError("Aucune clé d'API Upload-Post n'est enregistrée (voir Paramètres).")
        self.api_key = api_key.strip()
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Apikey {self.api_key}",
                                     "User-Agent": "publieur-social/1.0"})

    # ------------------------------------------------------------------
    def _call(self, method: str, path: str, *, timeout=None, **kw) -> dict:
        try:
            r = self.session.request(method, BASE_URL + path, timeout=timeout or self.timeout, **kw)
        except requests.RequestException as e:
            raise UploadPostError(f"Upload-Post injoignable : {e}") from e
        try:
            body = r.json()
        except ValueError:
            body = {"message": r.text[:300]}
        if r.status_code == 401:
            raise UploadPostError("Clé d'API Upload-Post refusée (vérifiez-la dans Paramètres).")
        if r.status_code >= 400:
            raise UploadPostError(_message(body, f"Erreur Upload-Post (HTTP {r.status_code})."))
        if isinstance(body, dict) and body.get("success") is False:
            raise UploadPostError(_message(body, "Upload-Post a refusé la demande."))
        return body if isinstance(body, dict) else {"data": body}

    # ------------------------------------------------------------------
    # Compte, profils, pages
    # ------------------------------------------------------------------
    def me(self) -> dict:
        return self._call("GET", "/uploadposts/me")

    def profiles(self) -> list[dict]:
        """[{username, instagram: nom|None, facebook: nom|None, reconnect: [...]}]"""
        body = self._call("GET", "/uploadposts/users")
        out = []
        for p in body.get("profiles") or []:
            if not isinstance(p, dict):
                continue
            item = {"username": str(p.get("username") or ""), "instagram": None, "facebook": None,
                    "reconnect": []}
            for platform, value in (p.get("social_accounts") or {}).items():
                platform = str(platform).lower()
                if platform not in ("instagram", "facebook") or not value:
                    continue
                rec = value if isinstance(value, dict) else {}
                if isinstance(value, dict) and not value:
                    continue
                name = next((rec.get(k) for k in ("display_name", "handle", "username", "name")
                             if isinstance(rec.get(k), str) and rec.get(k)), None)
                item[platform] = name or "connecté"
                if rec.get("reauth_required") is True:
                    item["reconnect"].append(platform)
            if item["username"]:
                out.append(item)
        return out

    def facebook_pages(self, profile: str) -> list[dict]:
        try:
            body = self._call("GET", "/uploadposts/facebook/pages", params={"profile": profile})
        except UploadPostError as e:
            log.info("Pages Facebook indisponibles : %s", e)
            return []
        pages = body.get("pages") or body.get("data") or []
        out = []
        for p in pages if isinstance(pages, list) else []:
            if isinstance(p, dict):
                pid = p.get("page_id") or p.get("id")
                if pid:
                    out.append({"id": str(pid), "name": p.get("name") or p.get("page_name") or str(pid)})
        return out

    def connect_link(self, profile: str) -> str:
        """Lien (valable environ 48 h) pour connecter Instagram et Facebook au profil."""
        try:
            body = self._call("POST", "/uploadposts/users/generate-jwt", json={
                "username": profile, "platforms": ["instagram", "facebook"], "language": "fr"})
            url = body.get("access_url") or body.get("connect_url") or body.get("url")
            if isinstance(url, str) and url.startswith("http"):
                return url
        except UploadPostError as e:
            log.info("Lien de connexion direct indisponible : %s", e)
        return DASHBOARD_URL

    def create_profile(self, username: str) -> None:
        self._call("POST", "/uploadposts/users", json={"username": username})

    # ------------------------------------------------------------------
    # Publication
    # ------------------------------------------------------------------
    def _upload(self, path: str, fields: list[tuple[str, str]], file_field: str, files: list[Path]) -> dict:
        handles = []
        try:
            parts: list[tuple[str, Any]] = list(fields)
            for f in files:
                fh = open(f, "rb")
                handles.append(fh)
                mime = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                parts.append((file_field, (f.name, fh, mime)))
            enc = MultipartEncoder(fields=parts)
            # Gros fichiers : 30 s pour se connecter, 30 min pour envoyer.
            return self._call("POST", path, data=enc, headers={"Content-Type": enc.content_type},
                              timeout=(30, 1800))
        finally:
            for fh in handles:
                fh.close()

    def upload_video(self, video: Path, fields: list[tuple[str, str]]) -> dict:
        return self._upload("/upload", fields, "video", [video])

    def upload_photos(self, photos: list[Path], fields: list[tuple[str, str]]) -> dict:
        return self._upload("/upload_photos", fields, "photos[]", photos)

    def status(self, request_id: str | None = None, job_id: str | None = None) -> dict:
        params = {"request_id": request_id} if request_id else {"job_id": job_id}
        return self._call("GET", "/uploadposts/status", params=params)

    def cancel_scheduled(self, job_id: str) -> None:
        self._call("DELETE", f"/uploadposts/schedule/{requests.utils.quote(job_id, safe='')}")


# ======================================================================
# Lecture des réponses
# ======================================================================

def ids_of(body: dict) -> dict:
    """request_id / job_id d'une réponse d'envoi."""
    inner = body.get("data") if isinstance(body.get("data"), dict) else {}
    out = {}
    for k in ("request_id", "job_id"):
        v = body.get(k) or inner.get(k)
        if v:
            out[k] = str(v)
    return out


def _platform_results(body: dict) -> list[dict]:
    res = body.get("results")
    if res is None and isinstance(body.get("data"), dict):
        res = body["data"].get("results")
    if isinstance(res, dict):
        items = []
        for platform, v in res.items():
            if isinstance(v, dict):
                items.append({"platform": platform, **v})
            else:
                items.append({"platform": platform, "success": bool(v)})
        return items
    if isinstance(res, list):
        return [r for r in res if isinstance(r, dict)]
    return []


def _ok(entry: dict) -> bool | None:
    if entry.get("success") is True:
        return True
    if entry.get("success") is False or entry.get("error"):
        return False
    st = str(entry.get("status") or "").lower()
    if st in SUCCESS:
        return True
    if st in FAILED:
        return False
    return None


def _url(entry: dict) -> str | None:
    for k in ("post_url", "url", "permalink", "link", "postUrl"):
        v = entry.get(k)
        if isinstance(v, str) and v.startswith("http"):
            return v
    return None


def outcome(body: dict, platform: str) -> tuple[str, str | None, str | None]:
    """État d'un envoi pour une plateforme : ('running'|'done'|'error', url, message)."""
    st = str(body.get("status") or body.get("state") or "").lower()
    entries = [e for e in _platform_results(body)
               if str(e.get("platform") or platform).lower() in (platform, "")] or _platform_results(body)
    if entries:
        verdicts = [_ok(e) for e in entries]
        if any(v is False for v in verdicts):
            bad = next(e for e, v in zip(entries, verdicts) if v is False)
            return "error", None, _message(bad, "Refusé par " + platform.capitalize())
        if verdicts and all(v is True for v in verdicts) and st not in RUNNING:
            return "done", next((_url(e) for e in entries if _url(e)), None), None
    if st in RUNNING or (not st and not entries):
        return "running", None, None
    if st in FAILED:
        return "error", None, _message(body, f"Échec de la publication ({st}).")
    if st in SUCCESS or body.get("success") is True:
        return "done", next((_url(e) for e in entries if _url(e)), _url(body)), None
    return "running", None, None
