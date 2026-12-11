"""Mise à jour automatique des installations faites avec install.ps1 (sans Git).

Au lancement : télécharge la dernière version publiée sur GitHub, remplace le code
et les réglages partagés (config/), sans toucher aux données locales (data/, tools/).
N'utilise que la bibliothèque standard : s'exécute avant le reste de l'application.
"""
import hashlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MARKER = ROOT / ".installation"
REPLACED_DIRS = ["app", "config"]
REPLACED_FILES = ["run.py", "updater.py", "requirements.txt", "README.md"]


def _hash(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


def update() -> None:
    if not MARKER.exists() or (ROOT.parent / ".git").exists():
        return  # installation administrateur (git clone) : mise à jour par git pull
    url = MARKER.read_text(encoding="utf-8").strip()
    print("Recherche de mises à jour…")
    tmp = Path(tempfile.mkdtemp(prefix="publieur-maj-"))
    try:
        zpath = tmp / "code.zip"
        with urllib.request.urlopen(url, timeout=60) as r, open(zpath, "wb") as f:
            shutil.copyfileobj(r, f)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(tmp / "x")
        src = next((p for p in (tmp / "x").glob("*/social-publisher") if p.is_dir()), None)
        if not src:
            raise RuntimeError("archive inattendue")
        old_req = _hash(ROOT / "requirements.txt")
        for d in REPLACED_DIRS:
            if (src / d).exists():
                shutil.rmtree(ROOT / d, ignore_errors=True)
                shutil.copytree(src / d, ROOT / d, dirs_exist_ok=True)
        for f in REPLACED_FILES:
            if (src / f).exists():
                shutil.copy2(src / f, ROOT / f)
        if _hash(ROOT / "requirements.txt") != old_req:
            print("Installation des nouveaux composants…")
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-warn-script-location",
                            "-r", str(ROOT / "requirements.txt")], check=False)
        print("Application à jour.")
    except Exception as e:  # noqa: BLE001 — pas d'internet, GitHub indisponible…
        print(f"Mise à jour impossible ({e}) : on continue avec la version actuelle.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    update()
