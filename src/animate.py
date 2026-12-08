"""Clips animados con IA (imagen → vídeo) usando un Space gratuito de Hugging Face (ZeroGPU).

La cuenta gratuita de Hugging Face da ~3,5 min de GPU al día → unos 2 clips de 3,5 s.
Se animan solo las escenas clave (por defecto la primera y la última); el resto del vídeo
sigue con imágenes + efectos. Si el Space falla o no queda cuota, la escena se monta con
efectos como siempre: el vídeo se publica igual.

Con Hugging Face PRO (40 min/día) basta subir `animation.max_clips` en config.yaml.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

from .config import env

log = logging.getLogger("animate")

MOTION = ("subtle natural character animation, characters talk and blink, hair and clothes move gently, "
          "smooth cinematic camera motion, 3D animated movie style, consistent faces")


def _pick_scenes(n_scenes: int, cfg: dict) -> list[int]:
    picks: list[int] = []
    for s in cfg.get("scenes", ["first", "last"]):
        if s == "first":
            i = 0
        elif s == "last":
            i = n_scenes - 1
        elif s == "all":
            picks += [k for k in range(n_scenes) if k not in picks]
            continue
        else:
            i = int(s)
        if 0 <= i < n_scenes and i not in picks:
            picks.append(i)
    return picks[: int(cfg.get("max_clips", 2))]


def animate_scenes(image_paths: list[Path], scenes: list[dict], cfg: dict, out_dir: Path) -> dict[int, Path]:
    """Devuelve {índice_de_escena: ruta_del_clip} para las escenas que se pudieron animar."""
    a = cfg.get("animation", {})
    if not a.get("enabled", False):
        return {}
    token = env("HF_TOKEN")
    if not token:
        log.warning("Animación desactivada: falta HF_TOKEN")
        return {}
    picks = _pick_scenes(min(len(image_paths), len(scenes)), a)
    clips: dict[int, Path] = {}
    todo = []
    for i in picks:
        path = out_dir / f"clip_{i:02d}.mp4"
        if path.exists() and path.stat().st_size > 10_000:  # ya generado (reintento del mismo día)
            clips[i] = path
        else:
            todo.append(i)
    if not todo:
        return clips

    try:
        from gradio_client import Client, handle_file
        client = Client(a.get("space", "zerogpu-aoti/wan2-2-fp8da-aoti-faster"), token=token, verbose=False)
    except Exception as e:
        log.warning("Animación no disponible (no se pudo conectar con el Space): %s", str(e)[:200])
        return clips

    for i in todo:
        prompt = f"{scenes[i].get('prompt', '')[:600]}. {MOTION}"
        try:
            res = client.predict(
                handle_file(str(image_paths[i])), prompt, a.get("steps", 6), "",
                float(a.get("clip_seconds", 3.5)), 1, 1, 42 + i, False,
                api_name=a.get("api_name", "/generate_video"),
            )
            src = res[0]["video"] if isinstance(res[0], dict) else res[0]
            path = out_dir / f"clip_{i:02d}.mp4"
            shutil.copy(src, path)
            clips[i] = path
            log.info("Escena %d animada con IA (%s)", i + 1, path.name)
        except Exception as e:
            msg = str(e)
            if "quota" in msg.lower():
                log.warning("Cuota gratuita de GPU agotada por hoy: el resto de escenas van con efectos")
                break
            log.warning("No se pudo animar la escena %d: %s", i + 1, msg[:200])
    return clips
