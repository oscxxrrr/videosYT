"""Mapas de profundidad (Depth Anything V2 Small, CPU) para el efecto 3D de parallax.

Si torch/transformers no están instalados o el modelo falla, devuelve None y el
vídeo se monta con zoom/paneo clásico (sin profundidad).
"""
from __future__ import annotations

import logging
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger("depth")
_pipe = None
_failed = False


def _get_pipe(model: str):
    global _pipe, _failed
    if _pipe is None and not _failed:
        try:
            from transformers import pipeline
            _pipe = pipeline("depth-estimation", model=model, device="cpu")
        except Exception as e:
            _failed = True
            log.warning("Parallax desactivado (no se pudo cargar el modelo de profundidad: %s)", e)
    return _pipe


def depth_maps(image_paths: list[Path], cfg: dict) -> list[np.ndarray | None]:
    if not cfg["visual"].get("parallax", True):
        return [None] * len(image_paths)
    pipe = _get_pipe(cfg["visual"]["depth_model"])
    if pipe is None:
        return [None] * len(image_paths)
    from PIL import Image

    out: list[np.ndarray | None] = []
    for p in image_paths:
        cache = p.with_suffix(".depth.png")
        if cache.exists():
            out.append(cv2.imread(str(cache), cv2.IMREAD_GRAYSCALE).astype(np.float32) / 255.0)
            continue
        try:
            res = pipe(Image.open(p).convert("RGB"))
            d = np.array(res["depth"], dtype=np.float32)  # claro = cerca
            d = (d - d.min()) / max(1e-6, d.max() - d.min())
            cv2.imwrite(str(cache), (d * 255).astype(np.uint8))
            out.append(d)
        except Exception as e:
            log.warning("Profundidad falló en %s: %s", p.name, e)
            out.append(None)
    return out
