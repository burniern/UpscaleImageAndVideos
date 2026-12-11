"""Tâches de fond : amélioration des fichiers, puis publication à l'heure prévue."""
import logging
import threading
import time
from datetime import datetime, timezone

from . import db, enhance, publisher

log = logging.getLogger("worker")


class Loop(threading.Thread):
    def __init__(self, name: str, step, interval: float):
        super().__init__(name=name, daemon=True)
        self.step = step
        self.interval = interval
        self.wake = threading.Event()

    def poke(self) -> None:
        self.wake.set()

    def run(self) -> None:
        while True:
            try:
                while self.step():
                    pass
            except Exception:  # noqa: BLE001
                log.exception("Erreur dans la tâche %s", self.name)
            self.wake.wait(self.interval)
            self.wake.clear()


def _process_one() -> bool:
    post = db.next_to_process()
    if not post:
        return False
    pid = post["id"]
    db.update_post(pid, status="processing")
    post_dir = db.MEDIA_DIR / str(pid)
    files = enhance.process_post(post, post_dir, lambda files: db.update_post(pid, files=files))
    status = "process_error" if any(f.get("error") for f in files) else "ready"
    db.update_post(pid, status=status, files=files)
    return True


def _final_status(post: dict, results: dict) -> str:
    states = [results.get(t, {}).get("status") for t in post["targets"]]
    if all(s == "done" for s in states):
        return "done"
    if all(s in ("done", "scheduled") for s in states):
        return "remote_scheduled"  # confiée à Upload-Post, partira même PC éteint
    if any(s in ("done", "scheduled") for s in states):
        return "partial"
    return "error"


def _next_to_publish() -> dict | None:
    """Les publications à l'heure, et celles programmées assez loin pour être
    confiées tout de suite à Upload-Post."""
    for post in db.posts_with_status("scheduled"):
        if post["scheduled_at"] <= db.now_utc() or publisher.wants_remote_schedule(post):
            return post
    return None


def _publish_one() -> bool:
    post = _next_to_publish()
    if not post:
        return False
    pid = post["id"]
    db.update_post(pid, status="publishing")
    results = publisher.publish(post, lambda r: db.update_post(pid, results=r))
    db.update_post(pid, status=_final_status(post, results), results=results)
    return True


_last_check: dict[int, float] = {}
CHECK_EVERY = 120          # secondes entre deux vérifications d'une même publication
GIVE_UP_AFTER = 24 * 3600  # sans confirmation au bout de 24 h, on arrête de demander


def _check_remote() -> bool:
    """Vérifie, après leur heure, les publications programmées chez Upload-Post."""
    now = time.time()
    for post in db.posts_with_status("remote_scheduled"):
        when = datetime.strptime(post["scheduled_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        late = now - when.timestamp()
        if late < 60 or now - _last_check.get(post["id"], 0) < CHECK_EVERY:
            continue
        _last_check[post["id"]] = now
        try:
            results = publisher.check_remote(post)
        except Exception as e:  # noqa: BLE001
            log.warning("Vérification de la publication %s impossible : %s", post["id"], e)
            continue
        if late > GIVE_UP_AFTER:
            for r in results.values():
                if r.get("status") == "scheduled":
                    r.update(status="error", message="Pas de confirmation d'Upload-Post : "
                                                     "vérifiez sur le compte.")
        status = _final_status(post, results)
        db.update_post(post["id"], results=results,
                       status=status)
    return False


def _publishing_step() -> bool:
    _check_remote()
    return _publish_one()


processing_loop = Loop("traitement", _process_one, 5)
publishing_loop = Loop("publication", _publishing_step, 20)


def start() -> None:
    processing_loop.start()
    publishing_loop.start()
