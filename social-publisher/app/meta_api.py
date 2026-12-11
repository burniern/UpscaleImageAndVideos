"""Client minimal pour l'API Graph de Meta (Facebook + Instagram)."""
import logging
import os

import requests
from requests_toolbelt.multipart.encoder import MultipartEncoder

log = logging.getLogger("meta")

TIMEOUT = 120
UPLOAD_TIMEOUT = 60 * 60
DEFAULT_VERSION = "v23.0"


class MetaError(Exception):
    pass


def _error_message(data, status: int, text: str) -> str:
    if isinstance(data, dict):
        e = data.get("error")
        if isinstance(e, dict):
            msg = e.get("error_user_msg") or e.get("message") or str(e)
            details = []
            if e.get("code") is not None:
                details.append(f"code {e['code']}")
            if e.get("error_subcode"):
                details.append(f"sous-code {e['error_subcode']}")
            return msg + (f" ({', '.join(details)})" if details else "")
        if e:
            return str(e)
        dbg = data.get("debug_info")
        if isinstance(dbg, dict) and dbg.get("message"):
            return f"{dbg.get('type', 'Erreur')} : {dbg['message']}"
    return f"Erreur HTTP {status} : {text[:300]}"


class Graph:
    def __init__(self, version: str = DEFAULT_VERSION):
        self.version = version or DEFAULT_VERSION
        self.base = f"https://graph.facebook.com/{self.version}"
        self.video_base = f"https://graph-video.facebook.com/{self.version}"

    @staticmethod
    def check(r: requests.Response):
        try:
            data = r.json()
        except ValueError:
            data = None
        if not r.ok or (isinstance(data, dict) and "error" in data):
            raise MetaError(_error_message(data, r.status_code, r.text))
        return data if data is not None else {}

    def get(self, path: str, token: str | None = None, **params):
        if token:
            params["access_token"] = token
        r = requests.get(f"{self.base}/{path}", params=params, timeout=TIMEOUT)
        return self.check(r)

    def post(self, path: str, token: str, data: dict | None = None, files=None, video: bool = False):
        payload = dict(data or {})
        payload["access_token"] = token
        base = self.video_base if video else self.base
        r = requests.post(f"{base}/{path}", data=payload, files=files,
                          timeout=UPLOAD_TIMEOUT if files else TIMEOUT)
        return self.check(r)

    def delete(self, path: str, token: str):
        r = requests.delete(f"{self.base}/{path}", params={"access_token": token}, timeout=TIMEOUT)
        return self.check(r)

    def post_file(self, path: str, token: str, fields: dict, file_field: str, file_path: str,
                  content_type: str, video: bool = False):
        """Envoi multipart en flux (pas de chargement du fichier entier en mémoire)."""
        base = self.video_base if video else self.base
        with open(file_path, "rb") as f:
            enc = MultipartEncoder(fields={
                **{k: str(v) for k, v in fields.items()},
                "access_token": token,
                file_field: (os.path.basename(file_path), f, content_type),
            })
            r = requests.post(f"{base}/{path}", data=enc, headers={"Content-Type": enc.content_type},
                              timeout=UPLOAD_TIMEOUT)
        return self.check(r)

    def rupload(self, url: str, token: str, file_path: str):
        """Envoi binaire « resumable » (rupload.facebook.com) utilisé pour les vidéos."""
        size = os.path.getsize(file_path)
        with open(file_path, "rb") as f:
            r = requests.post(url, data=f, timeout=UPLOAD_TIMEOUT, headers={
                "Authorization": f"OAuth {token}",
                "offset": "0",
                "file_size": str(size),
                "Content-Type": "application/octet-stream",
            })
        return self.check(r)
