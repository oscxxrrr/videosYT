"""Generación de imágenes con IA (gratis): ComfyUI en tu PC (Z-Image Turbo) -> Pollinations -> Hugging Face.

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

from . import comfy
from .config import env

log = logging.getLogger("images")


def _decode(content: bytes) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_COLOR)
    if img is None or img.shape[0] < 256 or img.shape[1] < 256:
        raise RuntimeError("la respuesta no es una imagen válida")
    return img


def zimage_workflow(c: dict, prompt: str, negative: str, width: int, height: int, seed: int) -> dict:
    """Workflow (formato API) de Z-Image Turbo: texto → imagen en 8 pasos."""
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": c["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": float(c.get("shift", 3.0))}},
        "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": c["text_encoder"], "type": "lumina2",
                                                     "device": c.get("text_encoder_device", "cpu")}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["3", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["3", 0]}},
        "6": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "11": {"class_type": "CUDNNToggleAutoPassthrough", "inputs": {  # AMD/ZLUDA: cuDNN falla
            "model": ["2", 0], "enable_cudnn": False, "cudnn_benchmark": False}},
        "7": {"class_type": "KSampler", "inputs": {
            "model": ["11", 0], "seed": seed, "steps": int(c.get("steps", 8)), "cfg": float(c.get("cfg", 1.0)),
            "sampler_name": c.get("sampler", "res_multistep"), "scheduler": c.get("scheduler", "simple"),
            "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0], "denoise": 1.0}},
        "8": {"class_type": "VAELoader", "inputs": {"vae_name": c["vae"]}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["8", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": "shortbot/img"}},
    }


class ImageGenerator:
    def __init__(self, cfg: dict):
        self.v = cfg["visual"]
        self._last_call = 0.0
        self._comfy_ok: bool | None = None  # se comprueba una vez por ejecución
        self._comfy_count = 0  # imágenes hechas desde el último reinicio de ComfyUI

    # ---------------------------------------------------------------
    def _comfyui(self, prompt: str, seed: int) -> np.ndarray:
        c = self.v.get("comfyui", {})
        base = comfy.url(c)
        if self._comfy_ok is None:
            self._comfy_ok = comfy.is_up(base)
            if self._comfy_ok:
                try:
                    comfy.check_models(base, [("diffusion_models", c["unet"]), ("text_encoders", c["text_encoder"]),
                                              ("vae", c["vae"])])
                except Exception as e:
                    log.warning("Imágenes en ComfyUI no disponibles: %s", e)
                    self._comfy_ok = False
            else:
                log.info("ComfyUI no está disponible: imágenes con el siguiente proveedor")
        if not self._comfy_ok:
            raise RuntimeError("sin ComfyUI")
        w, h = int(c.get("width", self.v["image_width"])), int(c.get("height", self.v["image_height"]))
        wf = zimage_workflow(c, prompt, self.v.get("negative", ""), w // 16 * 16, h // 16 * 16, seed)
        # Tras varias imágenes seguidas la VRAM se fragmenta y ComfyUI-Zluda se cuelga: reinicio preventivo.
        every = int(c.get("restart_every", 4))
        if every and self._comfy_count >= every:
            comfy.restart(base)
            self._comfy_count = 0
        try:
            img = _decode(comfy.run(base, wf, (".png", ".jpg", ".webp"), float(c.get("timeout_min", 10)) * 60))
        except (TimeoutError, requests.RequestException):
            # colgado o caído: se reinicia y el bucle de reintentos vuelve a probar
            if not comfy.restart(base):
                self._comfy_ok = False
            self._comfy_count = 0
            raise
        self._comfy_count += 1
        return img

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
                        if "sin HF_TOKEN" in str(e) or "sin ComfyUI" in str(e):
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
        if self._comfy_ok:
            comfy.free(comfy.url(self.v.get("comfyui", {})))  # deja la VRAM libre para la animación
        return paths
