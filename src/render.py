"""Montaje del vídeo vertical 1080x1920.

Cada escena: zoom/paneo suave + parallax 3D usando el mapa de profundidad (los objetos
cercanos se mueven más que el fondo) + fundido entre escenas. Los fotogramas se generan
en Python (OpenCV) y se envían por tubería a FFmpeg, que añade viñeta, subtítulos, voz y música.
"""
from __future__ import annotations

import logging
import random
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np

from .config import ROOT

log = logging.getLogger("render")


def _ease(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return p * p * (3 - 2 * p)


# ----------------------------------------------------------------------
def scene_timings(scenes: list[dict], words: list[dict], duration: float, intro_words: int,
                  min_len: float = 2.0) -> list[float]:
    """Calcula el instante de inicio de cada escena alineándolo con la narración."""
    seg = [max(1, sc.get("words", 1)) for sc in scenes]
    total = sum(seg)
    n_words = max(1, len(words) - intro_words)
    starts = [0.0]
    cum = 0
    for w in seg[:-1]:
        cum += w
        idx = min(len(words) - 1, intro_words + round(cum / total * n_words))
        starts.append(words[idx]["start"] if words else duration * cum / total)
    for i in range(1, len(starts)):  # asegura escenas de duración mínima y orden creciente
        starts[i] = max(starts[i], starts[i - 1] + min_len)
    while len(starts) > 1 and starts[-1] > duration - min_len:
        starts.pop()
    return starts


def scene_timings_from_lines(scenes: list[dict], line_starts: list[float], duration: float,
                             min_len: float = 2.0) -> list[float]:
    """Modo diálogo: cada escena empieza cuando arranca su intervención."""
    starts = [0.0] + [line_starts[min(sc.get("line", 0), len(line_starts) - 1)] for sc in scenes[1:]]
    for i in range(1, len(starts)):
        starts[i] = max(starts[i], starts[i - 1] + min_len)
    while len(starts) > 1 and starts[-1] > duration - min_len:
        starts.pop()
    return starts


class SceneAnimator:
    def __init__(self, img: np.ndarray, depth: np.ndarray | None, W: int, H: int, rng: random.Random,
                 fx=None):
        self.W, self.H = W, H
        self.fx = fx
        margin = 1.18
        scale = max(W * margin / img.shape[1], H * margin / img.shape[0])
        self.src = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_LANCZOS4)
        sh, sw = self.src.shape[:2]
        self.sw, self.sh = sw, sh

        self.depth = None
        if depth is not None:
            d = cv2.resize(depth, (sw, sh), interpolation=cv2.INTER_LINEAR)
            d = cv2.GaussianBlur(d, (0, 0), 5)
            self.depth = (d - float(np.median(d))).astype(np.float32)  # >0 cerca, <0 lejos

        # Movimiento de cámara aleatorio (determinista por escena)
        kind = rng.choice(["zoom_in", "zoom_out", "pan_lr", "pan_rl", "pan_up", "zoom_in"])
        self.z0, self.z1 = {"zoom_in": (1.0, 1.13), "zoom_out": (1.13, 1.0)}.get(kind, (1.06, 1.08))
        mx = (sw - W) / 2 * 0.55
        my = (sh - H) / 2 * 0.55
        self.pan = {"pan_lr": ((-mx, 0), (mx, 0)), "pan_rl": ((mx, 0), (-mx, 0)),
                    "pan_up": ((0, my), (0, -my))}.get(kind, ((0, 0), (0, 0)))
        ang = rng.uniform(0, 2 * np.pi)
        amp = 34.0
        self.par = (amp * np.cos(ang), amp * 0.6 * np.sin(ang))
        self.dolly = 0.05 if kind != "zoom_out" else -0.04

        # Rejilla a media resolución (los mapas se escalan después: mucho más rápido)
        self.hw, self.hh = W // 2, H // 2
        gx = (np.arange(self.hw, dtype=np.float32) + 0.5) * 2 - W / 2
        gy = (np.arange(self.hh, dtype=np.float32) + 0.5) * 2 - H / 2
        self.gx, self.gy = np.meshgrid(gx, gy)

    def frame(self, p: float, t_abs: float = 0.0) -> np.ndarray:
        e = _ease(p)
        z = self.z0 + (self.z1 - self.z0) * e
        (px0, py0), (px1, py1) = self.pan
        cx = self.sw / 2 + px0 + (px1 - px0) * e
        cy = self.sh / 2 + py0 + (py1 - py0) * e
        if self.fx is not None:  # temblor de cámara en escenas de acción
            dx, dy = self.fx.shake_offset(t_abs)
            cx, cy = cx + dx, cy + dy
        mx = cx + self.gx / z
        my = cy + self.gy / z
        if self.depth is not None:
            d = cv2.remap(self.depth, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REFLECT)
            t = (e - 0.5) * 2  # -1 → 1
            mx = mx - d * (self.par[0] * t + self.dolly * e * self.gx / z)
            my = my - d * (self.par[1] * t + self.dolly * e * self.gy / z)
            if self.fx is not None:  # "respiración": lo cercano (personajes) se estira y encoge suavemente
                b = self.fx.breath(t_abs)
                if b:
                    near = np.clip(d, 0, None) * 2.0
                    my = my + near * b * (self.gy - self.H / 2) / z
                    mx = mx - near * b * 0.35 * self.gx / z
        # OpenCV 5 exige mapas float32 (los cálculos con la profundidad los suben a float64)
        mx = cv2.resize(mx.astype(np.float32), (self.W, self.H), interpolation=cv2.INTER_LINEAR)
        my = cv2.resize(my.astype(np.float32), (self.W, self.H), interpolation=cv2.INTER_LINEAR)
        out = cv2.remap(self.src, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        return self.fx.apply(out, t_abs) if self.fx is not None else out


# ----------------------------------------------------------------------
def render_video(image_paths: list[Path], depths: list, starts: list[float], audio: Path,
                 subs: Path, duration: float, cfg: dict, out_path: Path, seed: int,
                 prompts: list[str] | None = None, fx_choices: list[dict] | None = None) -> Path:
    from .effects import SceneFX
    v = cfg["video"]
    W, H, fps = v["width"], v["height"], v["fps"]
    xfade = v.get("crossfade_s", 0.45)
    total = duration + v.get("tail_s", 0.8)
    n_frames = int(round(total * fps))
    work = out_path.parent
    n_sc = len(starts)
    image_paths, depths = image_paths[:n_sc], depths[:n_sc]

    rng = random.Random(seed)
    prompts = (prompts or [])[:n_sc] + [""] * max(0, n_sc - len(prompts or []))
    fx_cfg = cfg.get("effects", {})
    animators = []
    for i, (p, d) in enumerate(zip(image_paths, depths)):
        choice = (fx_choices or [])[i] if i < len(fx_choices or []) else None
        fx = SceneFX(prompts[i], W, H, rng, fx_cfg, choice) if fx_cfg.get("enabled", True) else None
        if fx is not None:
            log.info("Escena %d: efectos %s", i + 1, ", ".join(fx.names))
        animators.append(SceneAnimator(cv2.imread(str(p)), d, W, H, rng, fx))
    ends = starts[1:] + [total]

    # Fuente para los subtítulos
    fonts = work / "fonts"
    fonts.mkdir(exist_ok=True)
    shutil.copy(ROOT / cfg["subtitles"]["font_file"], fonts)

    # Música opcional
    music_dir = ROOT / v.get("music_dir", "assets/music")
    tracks = sorted(music_dir.glob("*.mp3")) if music_dir.exists() else []
    music = rng.choice(tracks) if tracks else None

    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-stats",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
           "-i", str(audio.resolve())]
    vfilter = f"[0:v]vignette=angle=PI/5,ass={subs.name}:fontsdir=fonts,format=yuv420p[v]"
    voice = "[1:a]loudnorm=I=-14:TP=-1.5:LRA=11"
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music.resolve())]
        afilter = (f"{voice}[vo];[2:a]volume={v.get('music_volume', 0.1)},"
                   f"afade=t=out:st={max(0, total - 2.5):.2f}:d=2.5[m];"
                   f"[vo][m]amix=inputs=2:duration=first:normalize=0,apad[a]")
        log.info("Música de fondo: %s", music.name)
    else:
        afilter = f"{voice},apad[a]"
    cmd += ["-filter_complex", f"{vfilter};{afilter}", "-map", "[v]", "-map", "[a]",
            "-t", f"{total:.3f}", "-c:v", "libx264", "-preset", v.get("preset", "veryfast"),
            "-crf", str(v.get("crf", 21)), "-r", str(fps), "-c:a", "aac", "-b:a", "192k",
            "-ar", "48000", "-movflags", "+faststart", out_path.name]

    log.info("Renderizando %d fotogramas (%.1f s, %d escenas)...", n_frames, total, n_sc)
    proc = subprocess.Popen(cmd, cwd=work, stdin=subprocess.PIPE)
    try:
        s = 0
        for i in range(n_frames):
            t = i / fps
            while s + 1 < n_sc and t >= starts[s + 1]:
                s += 1
            span = ends[s] - starts[s] + (xfade if s + 1 < n_sc else 0)
            frame = animators[s].frame((t - starts[s]) / span, t)
            if s > 0 and t - starts[s] < xfade:
                prev_span = ends[s - 1] - starts[s - 1] + xfade
                prev = animators[s - 1].frame((t - starts[s - 1]) / prev_span, t)
                a = _ease((t - starts[s]) / xfade)
                frame = cv2.addWeighted(frame, a, prev, 1 - a, 0)
            proc.stdin.write(frame.tobytes())
            if i % (fps * 20) == 0:
                log.info("  %d%%", int(100 * i / n_frames))
        proc.stdin.close()
    except BrokenPipeError:
        pass
    if proc.wait() != 0:
        raise RuntimeError("FFmpeg falló al renderizar el vídeo")
    log.info("Vídeo listo: %s", out_path)
    return out_path
