"""Publication sur Instagram et Facebook à partir des fichiers préparés."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Callable

from . import db
from .meta_api import Graph, MetaError

log = logging.getLogger("publisher")

CONTAINER_TIMEOUT = 30 * 60  # Instagram peut mettre du temps à traiter une vidéo


class Ctx:
    def __init__(self):
        self.g = Graph(db.get_setting("graph_version") or None)
        self.page_id = db.get_setting("page_id")
        self.page_token = db.get_setting("page_token")
        self.ig_user_id = db.get_setting("ig_user_id")
        if not self.page_id or not self.page_token:
            raise MetaError("Aucune Page Facebook connectée (voir Paramètres).")


def _items(post: dict, platform: str) -> list[tuple[str, Path]]:
    post_dir = db.MEDIA_DIR / str(post["id"]) / "prepared"
    items = []
    for f in post["files"]:
        name = (f.get("prepared") or {}).get(platform)
        if not name:
            raise MetaError(f"Fichier « {f['original']} » non préparé pour {platform}.")
        items.append((f["kind"], post_dir / name))
    return items


# ======================================================================
# Instagram
# ======================================================================

def _stage_image(ctx: Ctx, path: Path, staged: list[str]) -> str:
    """Instagram exige une URL publique : on dépose l'image en photo NON publiée
    sur la Page Facebook, et on donne son adresse à Instagram. Supprimée ensuite."""
    with open(path, "rb") as fh:
        res = ctx.g.post(f"{ctx.page_id}/photos", ctx.page_token,
                         data={"published": "false"}, files={"source": (path.name, fh, "image/jpeg")})
    pid = res["id"]
    staged.append(pid)
    info = ctx.g.get(pid, ctx.page_token, fields="images")
    imgs = info.get("images") or []
    if not imgs:
        raise MetaError("Impossible d'obtenir l'adresse temporaire de l'image.")
    return max(imgs, key=lambda i: i.get("width", 0))["source"]


def _ig_container(ctx: Ctx, data: dict) -> str:
    return ctx.g.post(f"{ctx.ig_user_id}/media", ctx.page_token, data=data)["id"]


def _ig_video_container(ctx: Ctx, path: Path, data: dict) -> str:
    res = ctx.g.post(f"{ctx.ig_user_id}/media", ctx.page_token, data={**data, "upload_type": "resumable"})
    cid = res["id"]
    url = res.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{ctx.g.version}/{cid}"
    ctx.g.rupload(url, ctx.page_token, str(path))
    return cid


def _ig_wait(ctx: Ctx, cid: str, say: Callable[[str], None]) -> None:
    deadline = time.monotonic() + CONTAINER_TIMEOUT
    while True:
        d = ctx.g.get(cid, ctx.page_token, fields="status_code,status")
        sc = d.get("status_code")
        if sc in ("FINISHED", "PUBLISHED"):
            return
        if sc in ("ERROR", "EXPIRED"):
            raise MetaError(f"Instagram a refusé le média : {d.get('status') or sc}")
        if time.monotonic() > deadline:
            raise MetaError("Instagram n'a pas fini de traiter le média à temps.")
        say("Instagram traite le média…")
        time.sleep(5)


def _ig_publish(ctx: Ctx, cid: str) -> dict:
    mid = ctx.g.post(f"{ctx.ig_user_id}/media_publish", ctx.page_token, data={"creation_id": cid})["id"]
    url = None
    try:
        url = ctx.g.get(mid, ctx.page_token, fields="permalink").get("permalink")
    except MetaError:
        pass
    return {"id": mid, "url": url}


def publish_instagram(ctx: Ctx, post: dict, say: Callable[[str], None]) -> list[dict]:
    if not ctx.ig_user_id:
        raise MetaError("Aucun compte Instagram professionnel n'est lié à la Page Facebook choisie.")
    items = _items(post, "instagram")
    fmt, caption = post["format"], post["caption"]
    staged: list[str] = []
    published: list[dict] = []
    try:
        if fmt == "story":
            for n, (kind, path) in enumerate(items, 1):
                say(f"Envoi de la story {n}/{len(items)}…")
                if kind == "image":
                    cid = _ig_container(ctx, {"media_type": "STORIES", "image_url": _stage_image(ctx, path, staged)})
                else:
                    cid = _ig_video_container(ctx, path, {"media_type": "STORIES"})
                _ig_wait(ctx, cid, say)
                published.append(_ig_publish(ctx, cid))
            return published

        if fmt == "reel" or (len(items) == 1 and items[0][0] == "video"):
            say("Envoi de la vidéo…")
            cid = _ig_video_container(ctx, items[0][1], {
                "media_type": "REELS", "caption": caption, "share_to_feed": "true"})
        elif len(items) == 1:
            say("Envoi de l'image…")
            cid = _ig_container(ctx, {"image_url": _stage_image(ctx, items[0][1], staged), "caption": caption})
        else:
            children = []
            for n, (kind, path) in enumerate(items, 1):
                say(f"Envoi de l'élément {n}/{len(items)} du carrousel…")
                if kind == "image":
                    c = _ig_container(ctx, {"image_url": _stage_image(ctx, path, staged), "is_carousel_item": "true"})
                else:
                    c = _ig_video_container(ctx, path, {"media_type": "VIDEO", "is_carousel_item": "true"})
                children.append(c)
            for c in children:
                _ig_wait(ctx, c, say)
            say("Création du carrousel…")
            cid = _ig_container(ctx, {"media_type": "CAROUSEL", "children": ",".join(children), "caption": caption})
        _ig_wait(ctx, cid, say)
        say("Publication…")
        published.append(_ig_publish(ctx, cid))
        return published
    finally:
        for pid in staged:  # nettoyage des photos temporaires sur la Page
            try:
                ctx.g.delete(pid, ctx.page_token)
            except MetaError as e:
                log.warning("Photo temporaire %s non supprimée : %s", pid, e)


# ======================================================================
# Facebook
# ======================================================================

def _fb_upload_photo(ctx: Ctx, path: Path, published: bool, message: str | None = None) -> dict:
    fields = {"published": "true" if published else "false"}
    if message:
        fields["message"] = message
    return ctx.g.post_file(f"{ctx.page_id}/photos", ctx.page_token, fields, "source", str(path), "image/jpeg")


def _fb_video_post(ctx: Ctx, path: Path, description: str) -> dict:
    res = ctx.g.post_file(f"{ctx.page_id}/videos", ctx.page_token, {"description": description},
                          "source", str(path), "video/mp4", video=True)
    return {"id": res["id"], "url": f"https://www.facebook.com/{ctx.page_id}/videos/{res['id']}"}


def _fb_rupload_flow(ctx: Ctx, edge: str, path: Path, finish: dict) -> dict:
    start = ctx.g.post(f"{ctx.page_id}/{edge}", ctx.page_token, data={"upload_phase": "start"})
    vid = start["video_id"]
    url = start.get("upload_url") or f"https://rupload.facebook.com/video-upload/{ctx.g.version}/{vid}"
    ctx.g.rupload(url, ctx.page_token, str(path))
    res = ctx.g.post(f"{ctx.page_id}/{edge}", ctx.page_token,
                     data={"upload_phase": "finish", "video_id": vid, **finish})
    return {"video_id": vid, **(res if isinstance(res, dict) else {})}


def publish_facebook(ctx: Ctx, post: dict, say: Callable[[str], None]) -> list[dict]:
    items = _items(post, "facebook")
    fmt, caption = post["format"], post["caption"]
    out: list[dict] = []

    if fmt == "story":
        for n, (kind, path) in enumerate(items, 1):
            say(f"Envoi de la story {n}/{len(items)}…")
            if kind == "image":
                photo = _fb_upload_photo(ctx, path, published=False)
                res = ctx.g.post(f"{ctx.page_id}/photo_stories", ctx.page_token, data={"photo_id": photo["id"]})
            else:
                res = _fb_rupload_flow(ctx, "video_stories", path, {})
            pid = res.get("post_id")
            out.append({"id": pid, "url": f"https://www.facebook.com/{pid}" if pid else None})
        return out

    if fmt == "reel":
        say("Envoi du Reel…")
        res = _fb_rupload_flow(ctx, "video_reels", items[0][1],
                               {"video_state": "PUBLISHED", "description": caption})
        vid = res["video_id"]
        return [{"id": vid, "url": f"https://www.facebook.com/reel/{vid}"}]

    images = [p for k, p in items if k == "image"]
    videos = [p for k, p in items if k == "video"]
    caption_used = False
    if len(images) == 1 and not videos:
        say("Envoi de la photo…")
        res = _fb_upload_photo(ctx, images[0], published=True, message=caption)
        pid = res.get("post_id") or res["id"]
        return [{"id": pid, "url": f"https://www.facebook.com/{pid}"}]
    if images:
        ids = []
        for n, p in enumerate(images, 1):
            say(f"Envoi de la photo {n}/{len(images)}…")
            ids.append(_fb_upload_photo(ctx, p, published=False)["id"])
        data = {"message": caption}
        for i, pid in enumerate(ids):
            data[f"attached_media[{i}]"] = json.dumps({"media_fbid": pid})
        say("Création de la publication…")
        res = ctx.g.post(f"{ctx.page_id}/feed", ctx.page_token, data=data)
        out.append({"id": res["id"], "url": f"https://www.facebook.com/{res['id']}"})
        caption_used = True
    for n, p in enumerate(videos, 1):
        say(f"Envoi de la vidéo {n}/{len(videos)}…")
        out.append(_fb_video_post(ctx, p, "" if caption_used else caption))
        caption_used = True
    return out


# ======================================================================
# Orchestration
# ======================================================================

LABELS = {"instagram": "Instagram", "facebook": "Facebook"}


def publish(post: dict, save: Callable[[dict], None]) -> dict:
    results: dict = post.get("results") or {}
    try:
        ctx = Ctx()
    except MetaError as e:
        for t in post["targets"]:
            if results.get(t, {}).get("status") != "done":
                results[t] = {"status": "error", "message": str(e)}
        save(results)
        return results

    for target in post["targets"]:
        if results.get(target, {}).get("status") == "done":
            continue  # déjà publié (ex. relance après une erreur partielle)

        def say(msg: str, target=target) -> None:
            results[target] = {"status": "publishing", "message": msg}
            save(results)

        say("Démarrage…")
        try:
            fn = publish_instagram if target == "instagram" else publish_facebook
            links = fn(ctx, post, say)
            results[target] = {"status": "done", "message": "Publié", "links": links}
        except Exception as e:  # noqa: BLE001
            log.exception("Échec de publication sur %s", target)
            results[target] = {"status": "error", "message": str(e)}
        save(results)
    return results
