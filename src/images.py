"""Generación de imágenes con IA (gratis): Pollinations -> Hugging Face (si hay HF_TOKEN).

Si un proveedor falla para una escena, se reintenta; si todo falla, se reutiliza
la imagen anterior (el vídeo sigue saliendo, con otro movimiento de cámara).
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from urllib.parse import quote

import cv2
import numpy as np
import requests

from .config import env

log = logging.getLogger("images")


def _decode(content: bytes) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_COLOR)
    if img is None or img.shape[0] < 256 or img.shape[1] < 256:
        raise RuntimeError("la respuesta no es una imagen válida")
    return img


class ImageGenerator:
    def __init__(self, cfg: dict):
        self.v = cfg["visual"]
        self._last_call = 0.0

    def build_prompt(self, story: dict, scene_prompt: str) -> str:
        world = story["bible"].get("visual_world", "")
        prompt = f"{self.v['style']}. {scene_prompt}. World: {world}"
        return prompt[:1400]

    # ---------------------------------------------------------------
    def _pollinations(self, prompt: str, seed: int) -> np.ndarray:
        wait = self.v.get("pollinations_min_interval_s", 16) - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        url = self.v["pollinations_url"].format(prompt=quote(prompt, safe=""))
        params = {
            "width": self.v["image_width"], "height": self.v["image_height"], "seed": seed,
            "model": self.v.get("pollinations_model", "flux"), "nologo": "true", "private": "true",
            "enhance": "false", "negative_prompt": self.v.get("negative", ""),
        }
        headers = {}
        token = env("POLLINATIONS_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            r = requests.get(url, params=params, headers=headers, timeout=240)
        finally:
            self._last_call = time.time()
        if not r.ok:
            raise RuntimeError(f"Pollinations HTTP {r.status_code}: {r.text[:200]}")
        return _decode(r.content)

    def _huggingface(self, prompt: str, seed: int) -> np.ndarray:
        token = env("HF_TOKEN")
        if not token:
            raise RuntimeError("sin HF_TOKEN")
        r = requests.post(
            self.v["huggingface_url"],
            headers={"Authorization": f"Bearer {token}", "Accept": "image/png"},
            json={"inputs": prompt, "parameters": {
                "width": self.v["image_width"], "height": self.v["image_height"], "seed": seed}},
            timeout=240,
        )
        if not r.ok:
            raise RuntimeError(f"HuggingFace HTTP {r.status_code}: {r.text[:200]}")
        return _decode(r.content)

    # ---------------------------------------------------------------
    def generate(self, story: dict, scenes: list[dict], out_dir: Path) -> list[Path]:
        paths: list[Path] = []
        for i, sc in enumerate(scenes):
            path = out_dir / f"scene_{i:02d}.png"
            if path.exists():
                paths.append(path)
                continue
            prompt = self.build_prompt(story, sc["prompt"])
            seed = (story["seed"] + i * 7919) % 2_000_000_000
            img = None
            for provider in self.v["providers"]:
                fn = getattr(self, f"_{provider}", None)
                if fn is None:
                    continue
                for attempt in range(3):
                    try:
                        img = fn(prompt, seed + attempt)
                        break
                    except Exception as e:
                        log.warning("Escena %d: %s intento %d falló: %s", i + 1, provider, attempt + 1, e)
                        if "sin HF_TOKEN" in str(e):
                            break
                        time.sleep(15 * (attempt + 1))
                if img is not None:
                    break
            if img is None:
                if not paths:
                    raise RuntimeError(f"No se pudo generar la imagen de la escena {i + 1}")
                log.error("Escena %d sin imagen: se reutiliza la anterior", i + 1)
                img = cv2.flip(cv2.imread(str(paths[-1])), 1)
            cv2.imwrite(str(path), img)
            log.info("Imagen %d/%d lista", i + 1, len(scenes))
            paths.append(path)
        return paths
