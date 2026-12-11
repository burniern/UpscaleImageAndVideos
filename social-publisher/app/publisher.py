"""Publication sur Instagram et Facebook via Upload-Post, à partir des fichiers préparés.

Une demande par plateforme (les fichiers préparés pour Instagram et Facebook
ne sont pas les mêmes). Une publication programmée plus de quelques minutes à
l'avance est confiée à Upload-Post avec sa date : elle part même si ce PC est éteint.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import db
from .uploadpost import Client, UploadPostError, ids_of, outcome

log = logging.getLogger("publisher")

POLL_EVERY = 10          # secondes entre deux vérifications
POLL_TIMEOUT = 20 * 60   # Instagram peut mettre du temps à traiter une vidéo
REMOTE_MIN_DELAY = timedelta(minutes=5)  # en dessous, on attend l'heure sur ce PC
LABELS = {"instagram": "Instagram", "facebook": "Facebook"}


@dataclass
class Call:
    kind: str                      # "video" ou "photos"
    files: list[Path]
    fields: list[tuple[str, str]] = field(default_factory=list)
    label: str = ""
    caption: bool = False          # la légende accompagne cet envoi


def client() -> Client:
    return Client(db.get_setting("uploadpost_api_key") or "")


def _items(post: dict, platform: str) -> list[tuple[str, Path]]:
    post_dir = db.MEDIA_DIR / str(post["id"]) / "prepared"
    items = []
    for f in post["files"]:
        name = (f.get("prepared") or {}).get(platform)
        if not name:
            raise UploadPostError(f"Fichier « {f['original']} » non préparé pour {LABELS[platform]}.")
        items.append((f["kind"], post_dir / name))
    return items


# ======================================================================
# Ce qu'il faut envoyer, plateforme par plateforme
# ======================================================================

def plan_instagram(post: dict) -> list[Call]:
    items = _items(post, "instagram")
    fmt = post["format"]
    if fmt == "story":
        return [Call(kind, [p], [("media_type", "STORIES")], f"story {n}/{len(items)}")
                if kind == "video" else
                Call("photos", [p], [("media_type", "STORIES")], f"story {n}/{len(items)}")
                for n, (kind, p) in enumerate(items, 1)]
    if fmt == "reel" or (len(items) == 1 and items[0][0] == "video"):
        return [Call("video", [items[0][1]], [("media_type", "REELS"), ("share_to_feed", "true")],
                     "vidéo", caption=True)]
    if len(items) == 1:
        return [Call("photos", [items[0][1]], [("media_type", "IMAGE")], "photo", caption=True)]
    fields = [("media_type", "IMAGE")] if all(k == "image" for k, _ in items) else []
    return [Call("photos", [p for _, p in items], fields, "carrousel", caption=True)]


def plan_facebook(post: dict) -> list[Call]:
    items = _items(post, "facebook")
    fmt = post["format"]
    if fmt == "story":
        return [Call("video" if kind == "video" else "photos", [p], [("facebook_media_type", "STORIES")],
                     f"story {n}/{len(items)}") for n, (kind, p) in enumerate(items, 1)]
    if fmt == "reel":
        return [Call("video", [items[0][1]], [("facebook_media_type", "REELS"), ("video_state", "PUBLISHED")],
                     "Reel", caption=True)]
    images = [p for k, p in items if k == "image"]
    videos = [p for k, p in items if k == "video"]
    calls = []
    if images:
        calls.append(Call("photos", images, [("facebook_media_type", "POSTS")],
                          "photo" if len(images) == 1 else f"{len(images)} photos", caption=True))
    for n, p in enumerate(videos, 1):
        calls.append(Call("video", [p], [("facebook_media_type", "VIDEO")],
                          f"vidéo {n}/{len(videos)}" if len(videos) > 1 else "vidéo", caption=not calls))
    return calls


PLANS = {"instagram": plan_instagram, "facebook": plan_facebook}


def _fields(post: dict, platform: str, call: Call, scheduled: str | None) -> list[tuple[str, str]]:
    user = db.get_setting("uploadpost_user")
    if not user:
        raise UploadPostError("Aucun profil Upload-Post choisi (voir Paramètres).")
    fields = [("user", user), ("platform[]", platform), ("async_upload", "true")]
    caption = (post.get("caption") or "").strip()
    if call.caption and caption:
        fields.append(("title", caption))
        if platform == "instagram":
            fields.append(("instagram_description", caption))
    if platform == "facebook" and db.get_setting("facebook_page_id"):
        fields.append(("facebook_page_id", str(db.get_setting("facebook_page_id"))))
    if scheduled:
        fields += [("scheduled_date", scheduled), ("timezone", "UTC")]
    return fields + call.fields


# ======================================================================
# Envoi
# ======================================================================

def _wait(c: Client, request_id: str, platform: str, say: Callable[[str], None]) -> str | None:
    deadline = time.monotonic() + POLL_TIMEOUT
    while True:
        time.sleep(POLL_EVERY)
        try:
            body = c.status(request_id=request_id)
        except UploadPostError as e:
            if time.monotonic() > deadline:
                raise
            log.warning("Vérification impossible pour le moment : %s", e)
            continue
        state, url, msg = outcome(body, platform)
        if state == "done":
            return url
        if state == "error":
            raise UploadPostError(msg or "Échec de la publication.")
        if time.monotonic() > deadline:
            raise UploadPostError(f"{LABELS[platform]} n'a pas confirmé la publication après "
                                  f"{POLL_TIMEOUT // 60} min. Vérifiez sur le compte avant de relancer "
                                  "(elle est peut-être quand même en ligne).")
        say(f"{LABELS[platform]} traite la publication…")


def wants_remote_schedule(post: dict) -> bool:
    try:
        when = datetime.strptime(post["scheduled_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return False
    return when - datetime.now(timezone.utc) > REMOTE_MIN_DELAY


def publish(post: dict, save: Callable[[dict], None]) -> dict:
    """Envoie la publication. Résultat par plateforme :
    status 'done' | 'error' | 'scheduled' (confiée à Upload-Post avec sa date)."""
    results: dict = post.get("results") or {}
    remote = post["scheduled_at"] if wants_remote_schedule(post) else None
    try:
        c = client()
    except UploadPostError as e:
        for t in post["targets"]:
            if results.get(t, {}).get("status") != "done":
                results[t] = {"status": "error", "message": str(e)}
        save(results)
        return results

    for target in post["targets"]:
        prev = results.get(target) or {}
        if prev.get("status") in ("done", "scheduled"):
            continue  # déjà fait (ex. relance après une erreur partielle)
        done_calls: list[int] = list(prev.get("done_calls") or [])
        links: list[dict] = list(prev.get("links") or [])
        jobs: list[str] = list(prev.get("jobs") or [])

        def say(msg: str, target=target) -> None:
            results[target] = {"status": "publishing", "message": msg, "done_calls": done_calls,
                               "links": links, "jobs": jobs}
            save(results)

        say("Démarrage…")
        try:
            calls = PLANS[target](post)
            for i, call in enumerate(calls):
                if i in done_calls:
                    continue
                say(f"Envoi ({call.label}) vers Upload-Post…")
                fields = _fields(post, target, call, remote)
                body = c.upload_video(call.files[0], fields) if call.kind == "video" \
                    else c.upload_photos(call.files, fields)
                ids = ids_of(body)
                if remote:
                    job = ids.get("job_id") or ids.get("request_id")
                    if job:
                        jobs.append(job)
                elif ids.get("request_id"):
                    say(f"Envoyé ({call.label}), publication en cours…")
                    url = _wait(c, ids["request_id"], target, say)
                    links.append({"url": url, "label": call.label})
                else:
                    state, url, msg = outcome(body, target)
                    if state == "error":
                        raise UploadPostError(msg or "Échec de la publication.")
                    links.append({"url": url, "label": call.label})
                done_calls.append(i)
            if remote:
                results[target] = {"status": "scheduled", "message": "Programmé chez Upload-Post",
                                   "jobs": jobs, "done_calls": done_calls}
            else:
                results[target] = {"status": "done", "message": "Publié", "links": links}
        except Exception as e:  # noqa: BLE001
            log.exception("Échec de publication sur %s", target)
            results[target] = {"status": "error", "message": str(e), "done_calls": done_calls,
                               "links": links, "jobs": jobs}
        save(results)
    return results


# ======================================================================
# Publications programmées chez Upload-Post
# ======================================================================

def check_remote(post: dict) -> dict:
    """Après l'heure prévue : demande à Upload-Post si c'est bien parti."""
    results: dict = post.get("results") or {}
    c = client()
    for target, r in results.items():
        if r.get("status") != "scheduled":
            continue
        states, urls, msgs = [], [], []
        for job in r.get("jobs") or []:
            try:
                state, url, msg = outcome(c.status(job_id=job), target)
            except UploadPostError as e:
                state, url, msg = "running", None, str(e)
            states.append(state)
            urls.append(url)
            msgs.append(msg)
        if not states:  # aucun identifiant reçu : on ne peut pas vérifier
            results[target] = {"status": "done", "message": "Envoyé (confirmation non disponible)", "links": []}
        elif "error" in states:
            results[target] = {**r, "status": "error",
                               "message": next(m for s, m in zip(states, msgs) if s == "error") or "Échec"}
        elif all(s == "done" for s in states):
            results[target] = {"status": "done", "message": "Publié",
                               "links": [{"url": u} for u in urls]}
    return results


def cancel_remote(post: dict) -> None:
    c = client()
    for r in (post.get("results") or {}).values():
        for job in r.get("jobs") or []:
            c.cancel_scheduled(job)
