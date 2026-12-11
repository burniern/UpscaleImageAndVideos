"""Outils externes : FFmpeg (vidéo) et Real-ESRGAN (agrandissement par IA).

Sous Windows, ils sont téléchargés automatiquement dans le dossier « tools »
au premier lancement. Sinon, on utilise ceux installés sur le système.
"""
import logging
import os
import platform
import shutil
import subprocess
import threading
import urllib.request
import zipfile
from pathlib import Path

from .db import ROOT_DIR

log = logging.getLogger("tools")

TOOLS_DIR = ROOT_DIR / "tools"
IS_WINDOWS = platform.system() == "Windows"
EXE = ".exe" if IS_WINDOWS else ""

FFMPEG_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"
REALESRGAN_URLS = {
    "Windows": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip",
    "Linux": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-ubuntu.zip",
    "Darwin": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-macos.zip",
}

# Sous Windows, ne pas ouvrir de fenêtre console pour chaque commande.
NO_WINDOW = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0


def _find_in(dirpath: Path, name: str) -> Path | None:
    if not dirpath.exists():
        return None
    for p in dirpath.rglob(name + EXE):
        if p.is_file():
            return p
    return None


def ffmpeg_path() -> str | None:
    p = _find_in(TOOLS_DIR / "ffmpeg", "ffmpeg")
    return str(p) if p else shutil.which("ffmpeg")


def ffprobe_path() -> str | None:
    p = _find_in(TOOLS_DIR / "ffmpeg", "ffprobe")
    return str(p) if p else shutil.which("ffprobe")


def realesrgan_path() -> str | None:
    p = _find_in(TOOLS_DIR / "realesrgan", "realesrgan-ncnn-vulkan")
    return str(p) if p else shutil.which("realesrgan-ncnn-vulkan")


def _download_zip(url: str, dest: Path, label: str) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    tmp = dest / "download.zip"
    print(f"  Téléchargement de {label}… (une seule fois)")

    last = [-1]

    def hook(blocks, bsize, total):
        if total > 0:
            pct = min(100, blocks * bsize * 100 // total)
            if pct != last[0]:
                last[0] = pct
                print(f"\r  {label} : {pct} %", end="", flush=True)

    urllib.request.urlretrieve(url, tmp, hook)
    print()
    with zipfile.ZipFile(tmp) as z:
        z.extractall(dest)
    tmp.unlink(missing_ok=True)
    if not IS_WINDOWS:
        for p in dest.rglob("*"):
            if p.is_file() and not p.suffix:
                p.chmod(p.stat().st_mode | 0o111)


def ensure_tools() -> None:
    """Télécharge les outils manquants (Windows : FFmpeg + Real-ESRGAN)."""
    if not ffmpeg_path():
        if IS_WINDOWS:
            try:
                _download_zip(FFMPEG_URL, TOOLS_DIR / "ffmpeg", "FFmpeg")
            except Exception as e:  # noqa: BLE001
                print(f"  ! Impossible de télécharger FFmpeg : {e}")
        else:
            print("  ! FFmpeg introuvable : installez-le (ex. apt install ffmpeg).")
    if not realesrgan_path():
        url = REALESRGAN_URLS.get(platform.system())
        if url:
            try:
                _download_zip(url, TOOLS_DIR / "realesrgan", "Real-ESRGAN (IA)")
            except Exception as e:  # noqa: BLE001
                print(f"  ! Impossible de télécharger Real-ESRGAN : {e}")


def run(cmd: list[str], cwd: str | Path | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:
    log.debug("Commande : %s", " ".join(map(str, cmd)))
    return subprocess.run(
        [str(c) for c in cmd],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=NO_WINDOW,
    )


_ffmpeg_filters: set[str] | None = None


def ffmpeg_has_filter(name: str) -> bool:
    global _ffmpeg_filters
    if _ffmpeg_filters is None:
        _ffmpeg_filters = set()
        ff = ffmpeg_path()
        if ff:
            out = run([ff, "-hide_banner", "-filters"]).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    _ffmpeg_filters.add(parts[1])
    return name in _ffmpeg_filters


_ai_ok: bool | None = None
_ai_error: str = ""
_ai_lock = threading.Lock()


def ai_available() -> tuple[bool, str]:
    """Teste une fois si Real-ESRGAN fonctionne (il faut une carte graphique compatible Vulkan)."""
    with _ai_lock:
        return _ai_test()


def _ai_test() -> tuple[bool, str]:
    global _ai_ok, _ai_error
    if _ai_ok is not None:
        return _ai_ok, _ai_error
    exe = realesrgan_path()
    if not exe:
        _ai_ok, _ai_error = False, "Real-ESRGAN n'est pas installé."
        return _ai_ok, _ai_error
    from PIL import Image

    test_dir = ROOT_DIR / "data" / "tmp_ai_test"
    test_dir.mkdir(parents=True, exist_ok=True)
    src, dst = test_dir / "in.png", test_dir / "out.png"
    Image.new("RGB", (32, 32), (128, 64, 32)).save(src)
    try:
        res = run(
            [exe, "-i", src, "-o", dst, "-n", "realesrgan-x4plus", "-s", "4",
             "-m", Path(exe).parent / "models"],
            timeout=300,
        )
        _ai_ok = dst.exists() and res.returncode == 0
        if not _ai_ok:
            _ai_error = "Real-ESRGAN ne démarre pas (carte graphique ou pilote Vulkan absent ?). " + (
                res.stderr.strip().splitlines()[-1] if res.stderr.strip() else ""
            )
    except Exception as e:  # noqa: BLE001
        _ai_ok, _ai_error = False, f"Real-ESRGAN a échoué : {e}"
    finally:
        shutil.rmtree(test_dir, ignore_errors=True)
    return _ai_ok, _ai_error


def tools_status() -> dict:
    return {
        "ffmpeg": bool(ffmpeg_path()),
        "realesrgan": bool(realesrgan_path()),
        "vidstab": ffmpeg_has_filter("vidstabdetect"),
        "hdr_tonemap": ffmpeg_has_filter("zscale") and ffmpeg_has_filter("tonemap"),
    }


if __name__ == "__main__":
    ensure_tools()
    print(tools_status())
    print("IA :", ai_available())
    os._exit(0)
