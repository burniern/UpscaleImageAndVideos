"""Amélioration de la qualité des images et vidéos avant publication.

Images : orientation + conversion sRGB -> (agrandissement IA Real-ESRGAN) ->
         (débruitage, tonalité, couleurs) -> redimensionnement exact aux formats
         Meta -> netteté -> JPEG haute qualité.
Vidéos : (conversion HDR -> SDR) -> (stabilisation) -> (débruitage) ->
         (agrandissement IA image par image) -> redimensionnement -> (netteté,
         contraste) -> H.264 haut débit optimisé pour Instagram / Facebook.
"""
from __future__ import annotations

import io
import json
import logging
import math
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

from PIL import Image, ImageCms, ImageEnhance, ImageFilter, ImageOps

from . import tools

try:  # Photos iPhone (HEIC)
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

log = logging.getLogger("enhance")

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic", ".heif", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm"}

# Dimensions cibles (recommandations Meta)
IG_FEED_W = 1080          # Instagram stocke les photos en 1080 px de large
IG_RATIO_MIN = 4 / 5      # portrait le plus haut accepté
IG_RATIO_MAX = 1.91       # paysage le plus large accepté
FB_FEED_LONG = 2048       # Facebook affiche les photos jusqu'à 2048 px
STORY_W, STORY_H = 1080, 1920
VIDEO_SHORT, VIDEO_LONG = 1080, 1920

AI_THRESHOLD = 1.10       # IA si le fichier doit être agrandi de plus de 10 %
AI_MODEL = "realesrgan-x4plus"
AI_SCALE = 4
AI_BATCH = 40             # images vidéo traitées par lot (limite l'espace disque)

ProgressFn = Callable[[float, str], None]


class EnhanceError(Exception):
    pass


def kind_of(filename: str) -> str | None:
    ext = Path(filename).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    return None


# ======================================================================
# Outils communs
# ======================================================================

def _even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def _fit(w: int, h: int, box_w: int, box_h: int) -> float:
    return min(box_w / w, box_h / h)


def _layouts(kind: str, fmt: str, targets: list[str], w: int, h: int) -> dict[str, dict]:
    """Pour chaque variante : taille du cadre (canvas) et facteur d'échelle du contenu.

    Retourne {clé_variante: {"canvas": (W, H), "scale": s, "platforms": [...]}}.
    """
    out: dict[str, dict] = {}
    if fmt in ("story", "reel"):
        s = _fit(w, h, STORY_W, STORY_H)
        out["vertical"] = {"canvas": (STORY_W, STORY_H), "scale": s, "platforms": list(targets)}
        return out
    if kind == "video":  # publication vidéo : on garde le ratio, sans bandes
        s = min(VIDEO_SHORT / min(w, h), VIDEO_LONG / max(w, h))
        out["video"] = {"canvas": (_even(w * s), _even(h * s)), "scale": s, "platforms": list(targets)}
        return out
    # Image du fil
    if "instagram" in targets:
        r = min(max(w / h, IG_RATIO_MIN), IG_RATIO_MAX)
        cw, ch = IG_FEED_W, int(round(IG_FEED_W / r))
        out["ig"] = {"canvas": (cw, ch), "scale": _fit(w, h, cw, ch), "platforms": ["instagram"]}
    if "facebook" in targets:
        s = FB_FEED_LONG / max(w, h)
        out["fb"] = {"canvas": None, "scale": s, "platforms": ["facebook"]}
    return out


# ======================================================================
# Real-ESRGAN
# ======================================================================

def _realesrgan(input_path: Path, output_path: Path, timeout: int | None = None) -> None:
    exe = tools.realesrgan_path()
    if not exe:
        raise EnhanceError("Real-ESRGAN n'est pas installé.")
    res = tools.run(
        [exe, "-i", input_path, "-o", output_path, "-n", AI_MODEL, "-s", str(AI_SCALE),
         "-f", "png", "-m", Path(exe).parent / "models"],
        timeout=timeout,
    )
    if res.returncode != 0 or not output_path.exists():
        msg = (res.stderr or res.stdout or "").strip().splitlines()
        raise EnhanceError("Real-ESRGAN a échoué : " + (msg[-1] if msg else f"code {res.returncode}"))


def _realesrgan_dir(input_dir: Path, output_dir: Path, on_tick: Callable[[int], None]) -> None:
    """Version dossier avec suivi : appelle on_tick(nb_images_terminées) toutes les 2 s."""
    exe = tools.realesrgan_path()
    if not exe:
        raise EnhanceError("Real-ESRGAN n'est pas installé.")
    cmd = [str(c) for c in (exe, "-i", input_dir, "-o", output_dir, "-n", AI_MODEL, "-s", str(AI_SCALE),
                            "-f", "png", "-m", Path(exe).parent / "models")]
    errlog = output_dir.parent / "realesrgan_err.log"
    with open(errlog, "w", encoding="utf-8", errors="replace") as ef:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=ef, creationflags=tools.NO_WINDOW)
        while proc.poll() is None:
            time.sleep(2)
            on_tick(sum(1 for _ in output_dir.glob("*.png")))
    if proc.returncode != 0:
        tail = errlog.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-2:]
        raise EnhanceError("Real-ESRGAN a échoué : " + " | ".join(tail))


def _ai_ready() -> tuple[bool, str]:
    return tools.ai_available()


# ======================================================================
# Images
# ======================================================================

def load_image(path: Path) -> Image.Image:
    """Ouvre une image, applique l'orientation EXIF et la convertit en sRGB."""
    img = Image.open(path)
    try:
        img.seek(0)  # GIF animé : première image
    except EOFError:
        pass
    img = ImageOps.exif_transpose(img)
    icc = img.info.get("icc_profile")
    if img.mode in ("RGBA", "LA", "P", "PA"):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, img)
    if icc:
        try:
            src_profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            img = ImageCms.profileToProfile(
                img if img.mode in ("RGB", "CMYK") else img.convert("RGB"),
                src_profile, ImageCms.createProfile("sRGB"), outputMode="RGB",
            )
        except Exception:  # noqa: BLE001 — profil illisible : on garde tel quel
            pass
    return img.convert("RGB")


def _denoise_image(img: Image.Image, work: Path) -> Image.Image:
    """Débruitage « non-local means » via FFmpeg (doux, préserve les détails)."""
    ff = tools.ffmpeg_path()
    if not ff:
        return img
    src, dst = work / "_dn_in.png", work / "_dn_out.png"
    img.save(src, compress_level=1)
    try:
        res = tools.run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", src,
                         "-vf", "nlmeans=s=2.0:p=7:r=15", dst], timeout=600)
        if res.returncode == 0 and dst.exists():
            with Image.open(dst) as out:
                return out.convert("RGB")
    finally:
        src.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)
    return img


def _retouch_image(img: Image.Image, denoise: bool, work: Path) -> Image.Image:
    if denoise:
        img = _denoise_image(img, work)
    # Tonalité : auto-contraste doux (mélangé à 35 %), puis couleurs un peu plus vives
    auto = ImageOps.autocontrast(img, cutoff=0.3, preserve_tone=True)
    img = Image.blend(img, auto, 0.35)
    img = ImageEnhance.Color(img).enhance(1.05)
    return img


def _blur_background(src: Image.Image, cw: int, ch: int) -> Image.Image:
    s = max(cw / src.width, ch / src.height)
    small = src.resize((max(1, int(src.width * s / 8)), max(1, int(src.height * s / 8))), Image.BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(4))
    bg = small.resize((int(math.ceil(src.width * s)), int(math.ceil(src.height * s))), Image.BICUBIC)
    left, top = (bg.width - cw) // 2, (bg.height - ch) // 2
    bg = bg.crop((left, top, left + cw, top + ch))
    return ImageEnhance.Brightness(bg).enhance(0.85)


def _render(master: Image.Image, canvas: tuple[int, int] | None, max_long: int | None,
            allow_upscale: bool, sharpen: bool) -> Image.Image:
    if canvas:
        cw, ch = canvas
        s = _fit(master.width, master.height, cw, ch)
    else:
        s = max_long / max(master.width, master.height)
        if not allow_upscale:
            s = min(s, 1.0)
    w, h = max(1, round(master.width * s)), max(1, round(master.height * s))
    content = master.resize((w, h), Image.LANCZOS) if (w, h) != master.size else master.copy()
    if sharpen:
        content = content.filter(ImageFilter.UnsharpMask(radius=1.0, percent=50, threshold=2))
    if not canvas or (w, h) == (cw, ch):
        return content
    if abs(w - cw) <= 2 and abs(h - ch) <= 2:
        return content.resize((cw, ch), Image.LANCZOS)
    out = _blur_background(master, cw, ch)
    out.paste(content, ((cw - w) // 2, (ch - h) // 2))
    return out


def _save_jpeg(img: Image.Image, path: Path, max_bytes: int = 8 * 1024 * 1024) -> None:
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for q in (95, 92, 90, 87, 85, 80):
        img.save(path, "JPEG", quality=q, subsampling=0, optimize=True, icc_profile=srgb)
        if path.stat().st_size <= max_bytes:
            return


def process_image(src: Path, work: Path, idx: int, fmt: str, targets: list[str],
                  opts: dict, progress: ProgressFn) -> dict:
    steps: list[str] = []
    warnings: list[str] = []
    progress(2, "Lecture de l'image")
    original = load_image(src)
    w, h = original.size
    layouts = _layouts("image", fmt, targets, w, h)
    need = max(l["scale"] for l in layouts.values())
    steps.append(f"Original : {w}×{h} px")

    master = original
    used_ai = False
    if opts.get("ai_upscale") and need > AI_THRESHOLD:
        ok, err = _ai_ready()
        if ok:
            tmp_in, tmp_out = work / f"{idx}_ai_in.png", work / f"{idx}_ai_out.png"
            # 2e passe si l'image reste trop petite après ×4 (images minuscules)
            passes = 2 if need > AI_SCALE * AI_THRESHOLD else 1
            try:
                for n in range(passes):
                    progress(10 + 25 * n, f"Agrandissement par IA (Real-ESRGAN), passe {n + 1}/{passes}…")
                    master.save(tmp_in)
                    _realesrgan(tmp_in, tmp_out)
                    master = Image.open(tmp_out).convert("RGB")
                    used_ai = True
                    steps.append(f"Agrandissement IA ×{AI_SCALE} → {master.width}×{master.height} px")
            except EnhanceError as e:
                warnings.append(f"{e} Agrandissement classique utilisé pour la suite.")
            finally:
                tmp_in.unlink(missing_ok=True)
                tmp_out.unlink(missing_ok=True)
        else:
            warnings.append(f"IA indisponible : {err} Agrandissement classique utilisé.")
    elif need > AI_THRESHOLD:
        steps.append("Agrandissement IA désactivé")
    else:
        steps.append("Résolution suffisante : pas besoin d'agrandissement")

    # Réduire d'abord une image très grande (traitements plus rapides, aucune perte utile)
    biggest = max(
        (l["canvas"][0] if l["canvas"] else FB_FEED_LONG) for l in layouts.values()
    )
    if max(master.size) > biggest * 1.5 and not used_ai:
        s = biggest * 1.5 / max(master.size)
        master = master.resize((round(master.width * s), round(master.height * s)), Image.LANCZOS)

    if opts.get("retouch"):
        progress(60, "Retouches (bruit, tonalité, couleurs)…")
        master = _retouch_image(master, denoise=not used_ai, work=work)
        steps.append("Retouches : " + ("" if used_ai else "débruitage, ") + "tonalité, couleurs")

    progress(80, "Export aux formats Instagram / Facebook…")
    prepared: dict[str, str] = {}
    preview_after = None
    for key, l in layouts.items():
        img = _render(master, l["canvas"], None if l["canvas"] else FB_FEED_LONG,
                      allow_upscale=True, sharpen=bool(opts.get("retouch")))
        out = work / f"{idx}_{key}.jpg"
        _save_jpeg(img, out)
        for p in l["platforms"]:
            prepared[p] = out.name
        label = {"ig": "Instagram", "fb": "Facebook", "vertical": "Story / Reel"}.get(key, key)
        steps.append(f"Export {label} : {img.width}×{img.height} px, JPEG qualité max")
        if preview_after is None:
            preview_after = out.name
            first = l

    # « Avant » : l'original, simplement mis au même format, sans amélioration
    before = _render(original, first["canvas"], None if first["canvas"] else FB_FEED_LONG,
                     allow_upscale=True, sharpen=False)
    before_name = f"{idx}_before.jpg"
    before.save(work / before_name, "JPEG", quality=92)

    progress(100, "Terminé")
    return {
        "prepared": prepared,
        "preview_before": before_name,
        "preview_after": preview_after,
        "steps": steps,
        "warnings": warnings,
        "info": {"width": w, "height": h},
    }


# ======================================================================
# Vidéos
# ======================================================================

def probe(path: Path) -> dict:
    ffprobe = tools.ffprobe_path()
    if not ffprobe:
        raise EnhanceError("FFmpeg/ffprobe n'est pas installé.")
    res = tools.run([ffprobe, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path])
    if res.returncode != 0:
        raise EnhanceError("Vidéo illisible : " + res.stderr.strip()[-300:])
    data = json.loads(res.stdout or "{}")
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise EnhanceError("Aucune piste vidéo trouvée dans ce fichier.")
    has_audio = any(s.get("codec_type") == "audio" for s in data.get("streams", []))
    w, h = int(v["width"]), int(v["height"])
    rotation = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(float(sd["rotation"]))
    if not rotation and v.get("tags", {}).get("rotate"):
        rotation = int(v["tags"]["rotate"])
    if abs(rotation) % 180 == 90:
        w, h = h, w

    def _rate(r: str | None) -> float:
        try:
            n, d = (r or "0/1").split("/")
            return float(n) / float(d) if float(d) else 0.0
        except (ValueError, ZeroDivisionError):
            return 0.0

    fps = _rate(v.get("avg_frame_rate")) or _rate(v.get("r_frame_rate")) or 30.0
    duration = float(v.get("duration") or data.get("format", {}).get("duration") or 0)
    return {
        "width": w, "height": h, "fps": fps, "duration": duration, "has_audio": has_audio,
        "pix_fmt": v.get("pix_fmt", ""), "transfer": v.get("color_transfer", ""),
        "codec": v.get("codec_name", ""),
    }


def _run_ffmpeg(args: list, cwd: Path, duration: float, progress: ProgressFn,
                p0: float, p1: float, label: str) -> None:
    ff = tools.ffmpeg_path()
    if not ff:
        raise EnhanceError("FFmpeg n'est pas installé.")
    errlog = cwd / "ffmpeg_err.log"
    cmd = [ff, "-y", "-hide_banner", "-nostats", "-progress", "pipe:1", *args]
    log.debug("ffmpeg %s", " ".join(map(str, cmd)))
    with open(errlog, "w", encoding="utf-8", errors="replace") as ef:
        proc = subprocess.Popen(
            [str(c) for c in cmd], cwd=cwd, stdout=subprocess.PIPE, stderr=ef,
            text=True, encoding="utf-8", errors="replace", creationflags=tools.NO_WINDOW,
        )
        last = 0.0
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.startswith(("out_time_us=", "out_time_ms=")) and duration > 0:
                try:
                    t = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                now = time.monotonic()
                if now - last > 1.5:
                    last = now
                    frac = min(1.0, t / duration)
                    progress(p0 + (p1 - p0) * frac, f"{label} {int(frac * 100)} %")
        proc.wait()
    if proc.returncode != 0:
        tail = errlog.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-5:]
        raise EnhanceError(f"FFmpeg a échoué ({label}) : " + " | ".join(tail))
    progress(p1, f"{label} terminé")


def _hdr_filter(info: dict) -> str | None:
    if info["transfer"] in ("arib-std-b67", "smpte2084") and tools.ffmpeg_has_filter("zscale") \
            and tools.ffmpeg_has_filter("tonemap"):
        return ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
    return None


ENCODE_ARGS = [
    "-c:v", "libx264", "-preset", "slow", "-crf", "17", "-profile:v", "high",
    "-pix_fmt", "yuv420p", "-maxrate", "20M", "-bufsize", "40M", "-bf", "2",
    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
    "-movflags", "+faststart",
]
AUDIO_ARGS = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]


def _compose(src_label: str, cw: int, ch: int, w: int, h: int, post: list[str], scale_needed: bool) -> str:
    """Graphe de filtres : mise à l'échelle + fond flouté si le cadre est plus grand."""
    post_s = ("," + ",".join(post)) if post else ""
    fg_scale = f"scale={w}:{h}:flags=lanczos" if scale_needed else "null"
    if (w, h) == (cw, ch) or (abs(w - cw) <= 4 and abs(h - ch) <= 4):
        return f"{src_label}{fg_scale},scale={cw}:{ch}:flags=lanczos,setsar=1{post_s}[v]"
    return (
        f"{src_label}split=2[a][b];"
        f"[a]scale={max(2, cw // 8)}:{max(2, ch // 8)}:force_original_aspect_ratio=increase,"
        f"crop={max(2, cw // 8)}:{max(2, ch // 8)},gblur=sigma=4,scale={cw}:{ch},eq=brightness=-0.06[bg];"
        f"[b]{fg_scale}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1{post_s}[v]"
    )


def process_video(src: Path, work: Path, idx: int, fmt: str, targets: list[str],
                  opts: dict, progress: ProgressFn) -> dict:
    steps: list[str] = []
    warnings: list[str] = []
    progress(1, "Analyse de la vidéo")
    info = probe(src)
    w, h, dur = info["width"], info["height"], info["duration"]
    fps = min(info["fps"], 60.0) if info["fps"] > 0 else 30.0
    fps_s = f"{fps:.3f}".rstrip("0").rstrip(".")
    steps.append(f"Original : {w}×{h} px, {fps_s} img/s, {dur:.1f} s ({info['codec']})")

    # Limites de durée des plateformes
    if fmt == "story" and dur > 60:
        warnings.append("Les stories vidéo sont limitées à 60 s : la publication risque d'être refusée.")
    if fmt == "reel" and "facebook" in targets and dur > 90:
        warnings.append("Les Reels Facebook sont limités à 90 s.")
    if fmt in ("reel", "feed") and "instagram" in targets and dur > 15 * 60:
        warnings.append("Les Reels Instagram sont limités à 15 minutes.")
    if dur and dur < 3:
        warnings.append("Vidéo de moins de 3 s : Instagram et Facebook risquent de la refuser.")

    layout = next(iter(_layouts("video", fmt, targets, w, h).values()))
    cw, ch = layout["canvas"]
    s = layout["scale"]
    cont_w, cont_h = _even(w * s), _even(h * s)
    if fmt in ("story", "reel"):
        cont_w, cont_h = min(cont_w, cw), min(cont_h, ch)

    work_v = work / f"{idx}_video_tmp"
    shutil.rmtree(work_v, ignore_errors=True)
    work_v.mkdir(parents=True)
    src_abs = src.resolve()

    pre: list[str] = []
    hdr = _hdr_filter(info)
    if hdr:
        pre.append(hdr)
        steps.append("Conversion HDR → SDR (couleurs fidèles sur tous les écrans)")
    elif info["transfer"] in ("arib-std-b67", "smpte2084"):
        warnings.append("Vidéo HDR : conversion indisponible dans cette version de FFmpeg.")

    # 1) Stabilisation
    if opts.get("stabilize"):
        if tools.ffmpeg_has_filter("vidstabdetect"):
            _run_ffmpeg(
                ["-i", src_abs, "-vf", ",".join(pre + ["format=yuv420p",
                 "vidstabdetect=shakiness=6:accuracy=15:result=transforms.trf"]), "-f", "null", "-"],
                work_v, dur, progress, 2, 15, "Analyse des tremblements",
            )
            pre.append("vidstabtransform=input=transforms.trf:smoothing=20:optzoom=1:zoomspeed=0.25:interpol=bicubic")
            steps.append("Stabilisation (vid.stab, 2 passes)")
        else:
            pre.append("deshake")
            steps.append("Stabilisation (deshake)")

    need_ai = bool(opts.get("ai_upscale")) and s > AI_THRESHOLD
    ai_ok = False
    if need_ai:
        ai_ok, err = _ai_ready()
        if not ai_ok:
            warnings.append(f"IA indisponible : {err} Agrandissement classique utilisé.")
    elif s > AI_THRESHOLD:
        steps.append("Agrandissement IA désactivé")
    else:
        steps.append("Résolution suffisante : pas besoin d'agrandissement")

    if opts.get("retouch") and not ai_ok:
        pre.append("hqdn3d=2:1.5:4:3")
    post: list[str] = []
    if opts.get("retouch"):
        post += ["unsharp=5:5:0.5:5:5:0.0", "eq=contrast=1.03:saturation=1.06"]
        steps.append("Retouches : " + ("" if ai_ok else "débruitage, ") + "netteté, contraste, couleurs")
    post.append("format=yuv420p")

    out_name = f"{idx}_final.mp4"
    out_path = (work / out_name).resolve()
    audio_map: list[str] = []

    if ai_ok:
        # 2) Extraction des images
        frames, upin, upout, final = (work_v / d for d in ("frames", "up_in", "up_out", "final"))
        for d in (frames, upin, upout, final):
            d.mkdir()
        pre_chain = ",".join(pre + ["format=rgb24"]) if pre else "format=rgb24"
        _run_ffmpeg(
            ["-i", src_abs, "-vf", pre_chain, "-r", fps_s, "-fps_mode", "cfr", "frames/%08d.png"],
            work_v, dur, progress, 15, 22, "Extraction des images",
        )
        all_frames = sorted(frames.glob("*.png"))
        total = len(all_frames)
        if not total:
            raise EnhanceError("Aucune image extraite de la vidéo.")
        # 3) IA par lots, puis réduction immédiate à la taille cible
        t0 = time.monotonic()
        for start in range(0, total, AI_BATCH):
            batch = all_frames[start:start + AI_BATCH]
            for f in batch:
                f.replace(upin / f.name)

            def tick(n_out: int, start=start) -> None:
                done_now = start + n_out
                if done_now:
                    rest = (time.monotonic() - t0) / done_now * (total - done_now)
                    progress(22 + 63 * done_now / total,
                             f"Agrandissement IA : image {done_now}/{total} (reste ~{_fmt_duration(rest)})")
                else:
                    progress(22 + 63 * start / total, f"Agrandissement IA : image {start}/{total}…")

            tick(0)
            _realesrgan_dir(upin, upout, tick)
            for f in batch:
                up = upout / f.name
                with Image.open(up) as im:
                    im.convert("RGB").resize((cont_w, cont_h), Image.LANCZOS).save(final / f.name, compress_level=1)
                up.unlink()
                (upin / f.name).unlink()
            done = min(total, start + AI_BATCH)
            elapsed = time.monotonic() - t0
            remaining = elapsed / done * (total - done)
            progress(22 + 63 * done / total,
                     f"Agrandissement IA : image {done}/{total} (reste ~{_fmt_duration(remaining)})")
        steps.append(f"Agrandissement IA ×{AI_SCALE} image par image ({total} images)")
        # 4) Encodage final
        inputs = ["-framerate", fps_s, "-i", "final/%08d.png", "-i", src_abs]
        graph = _compose("[0:v]", cw, ch, cont_w, cont_h, post, scale_needed=False)
        if info["has_audio"]:
            audio_map = ["-map", "1:a:0", *AUDIO_ARGS, "-shortest"]
        _run_ffmpeg(
            [*inputs, "-filter_complex", graph, "-map", "[v]", *audio_map, "-r", fps_s,
             "-g", str(int(round(fps * 2))), *ENCODE_ARGS, out_path],
            work_v, dur, progress, 85, 97, "Encodage final",
        )
    else:
        src_label = "[0:v]" + (",".join(pre) + "," if pre else "")
        graph = _compose(src_label, cw, ch, cont_w, cont_h, post, scale_needed=True)
        if info["has_audio"]:
            audio_map = ["-map", "0:a:0", *AUDIO_ARGS]
        _run_ffmpeg(
            ["-i", src_abs, "-filter_complex", graph, "-map", "[v]", *audio_map, "-r", fps_s,
             "-g", str(int(round(fps * 2))), *ENCODE_ARGS, out_path],
            work_v, dur, progress, 15, 95, "Traitement et encodage",
        )
    steps.append(f"Encodage H.264 haute qualité : {cw}×{ch} px, {fps_s} img/s, AAC 48 kHz")

    # Aperçu avant / après : même image, même cadrage
    progress(97, "Création de l'aperçu")
    t = max(0.0, min(dur / 2, dur - 0.1)) if dur else 0.0
    before_name, after_name = f"{idx}_before.jpg", f"{idx}_after.jpg"
    graph_before = _compose("[0:v]" + (hdr + "," if hdr else ""), cw, ch, cont_w, cont_h, [], True)
    _run_ffmpeg(["-ss", f"{t:.2f}", "-i", src_abs, "-filter_complex", graph_before, "-map", "[v]",
                 "-frames:v", "1", "-q:v", "2", (work / before_name).resolve()],
                work_v, 0, progress, 97, 98, "Aperçu")
    _run_ffmpeg(["-ss", f"{t:.2f}", "-i", out_path, "-frames:v", "1", "-q:v", "2",
                 (work / after_name).resolve()], work_v, 0, progress, 98, 99, "Aperçu")

    shutil.rmtree(work_v, ignore_errors=True)
    progress(100, "Terminé")
    return {
        "prepared": {p: out_name for p in targets},
        "preview_before": before_name,
        "preview_after": after_name,
        "preview_video": out_name,
        "steps": steps,
        "warnings": warnings,
        "info": {"width": w, "height": h, "duration": dur, "fps": fps},
    }


def _fmt_duration(sec: float) -> str:
    sec = int(sec)
    if sec < 60:
        return f"{sec} s"
    if sec < 3600:
        return f"{sec // 60} min {sec % 60:02d} s"
    return f"{sec // 3600} h {sec % 3600 // 60:02d} min"


# ======================================================================
# Traitement d'une publication complète
# ======================================================================

def process_post(post: dict, post_dir: Path, save: Callable[[list[dict]], None]) -> list[dict]:
    files = post["files"]
    opts = post["options"]
    work = post_dir / "prepared"
    work.mkdir(parents=True, exist_ok=True)
    n = len(files)
    for i, f in enumerate(files):
        last_save = [0.0]

        def progress(pct: float, msg: str, f=f, i=i) -> None:
            new_step = msg.split(" ")[0] != (f.get("stage") or "").split(" ")[0]
            f["progress"] = round(pct, 1)
            f["stage"] = msg
            now = time.monotonic()
            if new_step or now - last_save[0] > 1.0 or pct >= 100:
                last_save[0] = now
                save(files)

        f.pop("error", None)
        try:
            src = post_dir / f["name"]
            fn = process_image if f["kind"] == "image" else process_video
            f.update(fn(src, work, i, post["format"], post["targets"], opts, progress))
        except Exception as e:  # noqa: BLE001
            log.exception("Traitement du fichier %s/%s", i + 1, n)
            f["error"] = str(e)
            f["progress"] = 100
            f["stage"] = "Erreur"
        save(files)
    return files
