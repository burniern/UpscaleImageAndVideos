"""Tâches de fond : amélioration des fichiers, puis publication à l'heure prévue."""
import logging
import threading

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


def _publish_one() -> bool:
    due = db.due_posts()
    if not due:
        return False
    post = due[0]
    pid = post["id"]
    db.update_post(pid, status="publishing")
    results = publisher.publish(post, lambda r: db.update_post(pid, results=r))
    done = [t for t in post["targets"] if results.get(t, {}).get("status") == "done"]
    status = "done" if len(done) == len(post["targets"]) else ("partial" if done else "error")
    db.update_post(pid, status=status, results=results)
    return True


processing_loop = Loop("traitement", _process_one, 5)
publishing_loop = Loop("publication", _publish_one, 20)


def start() -> None:
    processing_loop.start()
    publishing_loop.start()
