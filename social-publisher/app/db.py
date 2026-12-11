"""Stockage local (SQLite) : réglages et publications.

Cycle de vie d'une publication :
draft -> queued (attente de traitement) -> processing -> ready (aperçu à valider)
      -> scheduled -> publishing -> done | partial | error
                               +-> remote_scheduled (confiée à Upload-Post avec sa date) -> done | error
Autres statuts : process_error, cancelled.
"""
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
MEDIA_DIR = DATA_DIR / "media"
DB_PATH = DATA_DIR / "app.db"

_lock = threading.Lock()


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_utc_str(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _run(sql: str, params=(), fetch: str | None = None):
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute(sql, params)
            if fetch == "one":
                res = cur.fetchone()
            elif fetch == "all":
                res = cur.fetchall()
            else:
                res = cur.lastrowid
            conn.commit()
            return res
        finally:
            conn.close()


def init() -> None:
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        conn = _connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                CREATE TABLE IF NOT EXISTS posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    scheduled_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    format TEXT NOT NULL,
                    caption TEXT NOT NULL DEFAULT '',
                    targets TEXT NOT NULL,
                    files TEXT NOT NULL DEFAULT '[]',
                    options TEXT NOT NULL DEFAULT '{}',
                    results TEXT NOT NULL DEFAULT '{}'
                );
                """
            )
            # Une publication restée « en cours » signifie que l'app a été fermée
            # pendant l'envoi : on la marque en erreur pour éviter un double post.
            rows = conn.execute("SELECT id, results FROM posts WHERE status = 'publishing'").fetchall()
            for row in rows:
                results = json.loads(row["results"] or "{}")
                for r in results.values():
                    if r.get("status") == "publishing":
                        r["status"] = "error"
                        r["message"] = (
                            "Publication interrompue (application fermée). "
                            "Vérifiez sur le réseau avant de relancer."
                        )
                conn.execute(
                    "UPDATE posts SET status = 'error', results = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(results), now_utc(), row["id"]),
                )
            # Un traitement interrompu doit être relancé par l'utilisateur.
            conn.execute(
                "UPDATE posts SET status = 'process_error', updated_at = ? WHERE status = 'processing'",
                (now_utc(),),
            )
            conn.commit()
        finally:
            conn.close()


# ---------- Réglages ----------

def get_setting(key: str, default=None):
    row = _run("SELECT value FROM settings WHERE key = ?", (key,), fetch="one")
    if row is None or row["value"] is None:
        return default
    return json.loads(row["value"])


def set_setting(key: str, value) -> None:
    _run(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )


def delete_setting(key: str) -> None:
    _run("DELETE FROM settings WHERE key = ?", (key,))


# ---------- Publications ----------

def _row_to_post(row) -> dict | None:
    if row is None:
        return None
    post = dict(row)
    post["targets"] = json.loads(post["targets"])
    post["files"] = json.loads(post["files"])
    post["results"] = json.loads(post["results"])
    post["options"] = json.loads(post["options"])
    return post


def create_post(fmt: str, caption: str, targets: list[str], options: dict) -> int:
    """Crée un brouillon (statut 'draft' le temps d'enregistrer les fichiers)."""
    now = now_utc()
    return _run(
        "INSERT INTO posts (created_at, scheduled_at, updated_at, status, format, caption, targets, options) "
        "VALUES (?, ?, ?, 'draft', ?, ?, ?, ?)",
        (now, now, now, fmt, caption, json.dumps(targets), json.dumps(options)),
    )


def update_post(post_id: int, **fields) -> None:
    if not fields:
        return
    cols, vals = [], []
    for k, v in fields.items():
        if k in ("targets", "files", "results", "options"):
            v = json.dumps(v)
        cols.append(f"{k} = ?")
        vals.append(v)
    cols.append("updated_at = ?")
    vals.append(now_utc())
    vals.append(post_id)
    _run(f"UPDATE posts SET {', '.join(cols)} WHERE id = ?", tuple(vals))


def get_post(post_id: int) -> dict | None:
    return _row_to_post(_run("SELECT * FROM posts WHERE id = ?", (post_id,), fetch="one"))


def list_posts(limit: int = 200) -> list[dict]:
    rows = _run(
        "SELECT * FROM posts WHERE status != 'draft' ORDER BY scheduled_at DESC, id DESC LIMIT ?",
        (limit,),
        fetch="all",
    )
    return [_row_to_post(r) for r in rows]


def next_to_process() -> dict | None:
    return _row_to_post(
        _run("SELECT * FROM posts WHERE status = 'queued' ORDER BY id LIMIT 1", fetch="one")
    )


def posts_with_status(status: str) -> list[dict]:
    rows = _run("SELECT * FROM posts WHERE status = ? ORDER BY scheduled_at, id", (status,), fetch="all")
    return [_row_to_post(r) for r in rows]


def due_posts() -> list[dict]:
    rows = _run(
        "SELECT * FROM posts WHERE status = 'scheduled' AND scheduled_at <= ? ORDER BY scheduled_at, id",
        (now_utc(),),
        fetch="all",
    )
    return [_row_to_post(r) for r in rows]


def delete_post(post_id: int) -> None:
    _run("DELETE FROM posts WHERE id = ?", (post_id,))
