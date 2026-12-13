"""Clips animados con IA (imagen → vídeo).

Proveedores, en el orden de `animation.providers` (config.yaml):

* ``comfyui``  — ComfyUI en tu PC (Wan 2.2 TI2V 5B + LoRA Turbo, gratis). Anima TODAS las
  escenas mientras quede tiempo antes de `animation.comfyui.deadline`. Si ComfyUI no responde
  (p. ej. en GitHub Actions), se salta al siguiente proveedor en 3 segundos.
* ``hf_space`` — Space gratuito de Hugging Face (ZeroGPU): ~2 clips al día con la cuenta gratis.

Las escenas que ningún proveedor consiga animar se montan con imagen + efectos: el vídeo
se publica igual.
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from .config import env

log = logging.getLogger("animate")

MOTION = ("subtle natural character animation, characters talk and blink, hair and clothes move gently, "
          "smooth cinematic camera motion, 3D animated movie style, consistent faces")
NEGATIVE = ("static, frozen, still image, blurry, distorted face, deformed, extra limbs, flicker, "
            "text, watermark, subtitles, low quality")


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
    return picks


def _key_first(picks: list[int]) -> list[int]:
    """Orden de prioridad: primera escena, última, y luego el resto en orden."""
    if len(picks) <= 2:
        return picks
    return [picks[0], picks[-1]] + picks[1:-1]


def _motion_prompt(scene: dict) -> str:
    return f"{scene.get('prompt', '')[:600]}. {MOTION}"


def animate_scenes(image_paths: list[Path], scenes: list[dict], cfg: dict, out_dir: Path) -> dict[int, Path]:
    """Devuelve {índice_de_escena: ruta_del_clip} para las escenas que se pudieron animar."""
    a = cfg.get("animation", {})
    if not a.get("enabled", False):
        return {}
    n = min(len(image_paths), len(scenes))
    picks = _key_first(_pick_scenes(n, a))
    clips: dict[int, Path] = {}
    for i in picks:  # ya generados (reintento del mismo día)
        path = out_dir / f"clip_{i:02d}.mp4"
        if path.exists() and path.stat().st_size > 10_000:
            clips[i] = path

    for provider in a.get("providers", ["hf_space"]):
        todo = [i for i in picks if i not in clips]
        if not todo:
            break
        fn = {"comfyui": _comfyui, "hf_space": _hf_space}.get(provider)
        if fn is None:
            log.warning("Proveedor de animación desconocido: %s", provider)
            continue
        try:
            clips.update(fn(todo, image_paths, scenes, cfg, out_dir))
        except Exception as e:
            log.warning("Animación con %s falló: %s", provider, str(e)[:300])
    log.info("Escenas animadas con IA: %d de %d", len(clips), n)
    return clips


# ----------------------------------------------------------------------
#  ComfyUI (PC local)
# ----------------------------------------------------------------------
def comfyui_workflow(c: dict, image_name: str, prompt: str, seed: int) -> dict:
    """Workflow (formato API de ComfyUI) Wan 2.2 TI2V 5B imagen → vídeo."""
    model = ["1", 0]
    wf: dict = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": c["unet"], "weight_dtype": "default"}},
        "4": {"class_type": "CLIPLoader", "inputs": {"clip_name": c["text_encoder"], "type": "wan", "device": c.get("text_encoder_device", "cpu")}},
        "5": {"class_type": "VAELoader", "inputs": {"vae_name": c["vae"]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 0]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": c.get("negative", NEGATIVE), "clip": ["4", 0]}},
        "8": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "9": {"class_type": "Wan22ImageToVideoLatent", "inputs": {
            "vae": ["5", 0], "width": int(c.get("width", 480)), "height": int(c.get("height", 832)),
            "length": int(c.get("frames", 81)), "batch_size": 1, "start_image": ["8", 0]}},
        "11": ({"class_type": "VAEDecode", "inputs": {"samples": ["10", 0], "vae": ["14", 0]}} if c.get("decode_vae") else
               {"class_type": "VAEDecodeTiled", "inputs": {
                   "samples": ["10", 0], "vae": ["5", 0], "tile_size": int(c.get("vae_tile", 512)), "overlap": 64,
                   "temporal_size": 32, "temporal_overlap": 8}}),
        "12": {"class_type": "SaveWEBM", "inputs": {
            "images": ["11", 0], "filename_prefix": "shortbot/clip", "codec": "vp9",
            "fps": float(c.get("fps", 24)), "crf": 14.0}},
    }
    if c.get("decode_vae"):  # VAE ligero (lightx2v) solo para decodificar: muchísimo más rápido
        wf["14"] = {"class_type": "VAELoader", "inputs": {"vae_name": c["decode_vae"]}}
    if c.get("disable_cudnn", True):  # AMD/ZLUDA: cuDNN (MIOpen) falla con las conv3d del VAE de Wan
        wf["13"] = {"class_type": "CUDNNToggleAutoPassthrough", "inputs": {
            "image": ["8", 0], "enable_cudnn": False, "cudnn_benchmark": False}}
        wf["9"]["inputs"]["start_image"] = ["13", 4]
    if c.get("lora"):
        wf["2"] = {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": model, "lora_name": c["lora"], "strength_model": float(c.get("lora_strength", 1.0))}}
        model = ["2", 0]
    wf["3"] = {"class_type": "ModelSamplingSD3", "inputs": {"model": model, "shift": float(c.get("shift", 8.0))}}
    wf["10"] = {"class_type": "KSampler", "inputs": {
        "model": ["3", 0], "seed": seed, "steps": int(c.get("steps", 4)), "cfg": float(c.get("cfg", 1.0)),
        "sampler_name": c.get("sampler", "euler"), "scheduler": c.get("scheduler", "simple"),
        "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["9", 0], "denoise": 1.0}}
    return wf


def _deadline(c: dict, cfg: dict) -> datetime | None:
    hhmm = c.get("deadline")
    if not hhmm:
        return None
    tz = ZoneInfo(cfg.get("timezone", "Europe/Madrid"))
    h, m = (int(x) for x in str(hhmm).split(":"))
    return datetime.now(tz).replace(hour=h, minute=m, second=0, microsecond=0)


def _comfyui(todo: list[int], image_paths: list[Path], scenes: list[dict], cfg: dict, out_dir: Path) -> dict[int, Path]:
    c = cfg["animation"].get("comfyui", {})
    url = (env("COMFYUI_URL") or c.get("url", "http://127.0.0.1:8188")).rstrip("/")
    try:
        requests.get(f"{url}/system_stats", timeout=3).raise_for_status()
    except Exception:
        log.info("ComfyUI no está disponible en %s: se usa el siguiente proveedor", url)
        return {}

    # Comprobar que están los modelos (mensaje claro si falta alguno)
    for folder, name in (("diffusion_models", c["unet"]), ("text_encoders", c["text_encoder"]),
                         ("vae", c["vae"]), ("loras", c.get("lora")), ("vae_approx", c.get("decode_vae"))):
        if not name:
            continue
        have = requests.get(f"{url}/models/{folder}", timeout=10).json()
        if name not in have:
            raise RuntimeError(f"falta el modelo {name} en ComfyUI/models/{folder}")

    tz = ZoneInfo(cfg.get("timezone", "Europe/Madrid"))
    deadline = _deadline(c, cfg)
    per_clip_timeout = float(c.get("clip_timeout_min", 30)) * 60
    client_id = uuid.uuid4().hex
    clips: dict[int, Path] = {}
    durations: list[float] = []

    for i in todo:
        if deadline is not None:
            eta = (sum(durations) / len(durations)) if durations else 0
            if datetime.now(tz).timestamp() + eta > deadline.timestamp():
                log.warning("Hora límite %s: quedan %d escenas sin animar (irán con efectos o HF)",
                            c.get("deadline"), len([k for k in todo if k not in clips]))
                break
        t0 = time.time()
        try:
            with open(image_paths[i], "rb") as f:
                up = requests.post(f"{url}/upload/image", files={"image": (f"shortbot_{uuid.uuid4().hex[:8]}.png", f)},
                                   data={"overwrite": "true"}, timeout=60)
            up.raise_for_status()
            info = up.json()
            name = f"{info['subfolder']}/{info['name']}" if info.get("subfolder") else info["name"]
            wf = comfyui_workflow(c, name, _motion_prompt(scenes[i]), seed=int(c.get("seed", 1234)) + i)
            r = requests.post(f"{url}/prompt", json={"prompt": wf, "client_id": client_id}, timeout=60)
            if r.status_code != 200:
                raise RuntimeError(f"ComfyUI rechazó el workflow: {r.text[:500]}")
            pid = r.json()["prompt_id"]
            src = _wait_result(url, pid, per_clip_timeout)
            path = out_dir / f"clip_{i:02d}.mp4"
            _download_as_mp4(url, src, path)
            clips[i] = path
            durations.append(time.time() - t0)
            log.info("Escena %d animada en el PC (%.0f s)", i + 1, durations[-1])
        except TimeoutError as e:
            log.warning("Escena %d: %s; se cancela", i + 1, e)
            requests.post(f"{url}/interrupt", timeout=10)
            break
        except Exception as e:
            log.warning("No se pudo animar la escena %d en ComfyUI: %s", i + 1, str(e)[:300])
            if isinstance(e, requests.ConnectionError):
                break
    try:  # liberar la gráfica (VRAM) en cuanto acaba de animar
        requests.post(f"{url}/free", json={"unload_models": True, "free_memory": True}, timeout=30)
    except Exception:
        pass
    return clips


def _wait_result(url: str, pid: str, timeout: float) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(4)
        h = requests.get(f"{url}/history/{pid}", timeout=30).json().get(pid)
        if not h:
            continue
        st = h.get("status", {})
        if st.get("status_str") == "error":
            msgs = [m[1].get("exception_message", "") for m in st.get("messages", []) if m[0] == "execution_error"]
            raise RuntimeError("error en ComfyUI: " + " | ".join(msgs)[:400])
        for out in h.get("outputs", {}).values():
            for items in out.values():
                if isinstance(items, list):
                    for it in items:
                        if isinstance(it, dict) and str(it.get("filename", "")).endswith((".webm", ".mp4")):
                            return it
        if st.get("completed"):
            raise RuntimeError("ComfyUI terminó sin devolver vídeo")
    raise TimeoutError(f"el clip tardó más de {timeout / 60:.0f} min")


def _download_as_mp4(url: str, item: dict, path: Path) -> None:
    r = requests.get(f"{url}/view", params={"filename": item["filename"], "subfolder": item.get("subfolder", ""),
                                            "type": item.get("type", "output")}, timeout=120)
    r.raise_for_status()
    raw = path.with_suffix(Path(item["filename"]).suffix + ".part")
    raw.write_bytes(r.content)
    ffmpeg = shutil.which("ffmpeg") or str(Path(sys.executable).parent / "ffmpeg")
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(raw), "-an", "-c:v", "libx264",
                    "-crf", "14", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(path)], check=True)
    raw.unlink(missing_ok=True)


# ----------------------------------------------------------------------
#  Hugging Face Space (ZeroGPU, gratis ~2 clips/día)
# ----------------------------------------------------------------------
def _hf_space(todo: list[int], image_paths: list[Path], scenes: list[dict], cfg: dict, out_dir: Path) -> dict[int, Path]:
    a = cfg["animation"]
    h = a.get("hf_space", {})
    token = env("HF_TOKEN")
    if not token:
        log.info("Hugging Face: falta HF_TOKEN, se omite")
        return {}
    todo = todo[: int(h.get("max_clips", 2))]
    from gradio_client import Client, handle_file
    client = Client(h.get("space", "zerogpu-aoti/wan2-2-fp8da-aoti-faster"), token=token, verbose=False)
    clips: dict[int, Path] = {}
    for i in todo:
        try:
            res = client.predict(
                handle_file(str(image_paths[i])), _motion_prompt(scenes[i]), h.get("steps", 6), "",
                float(h.get("clip_seconds", 3.5)), 1, 1, 42 + i, False,
                api_name=h.get("api_name", "/generate_video"),
            )
            src = res[0]["video"] if isinstance(res[0], dict) else res[0]
            path = out_dir / f"clip_{i:02d}.mp4"
            shutil.copy(src, path)
            clips[i] = path
            log.info("Escena %d animada con Hugging Face (%s)", i + 1, path.name)
        except Exception as e:
            msg = str(e)
            if "quota" in msg.lower():
                log.warning("Cuota gratuita de GPU de Hugging Face agotada por hoy")
                break
            log.warning("No se pudo animar la escena %d en HF: %s", i + 1, msg[:200])
    return clips


if __name__ == "__main__":  # prueba rápida: python -m src.animate imagen.png "prompt"
    from .config import load_config, setup_logging
    setup_logging()
    cfg = load_config()
    img = Path(sys.argv[1])
    out = Path("output/_test_clip")
    out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("clip_*.mp4"):
        f.unlink()
    cfg["animation"]["providers"] = ["comfyui"]
    t = time.time()
    res = _comfyui([0], [img], [{"prompt": sys.argv[2] if len(sys.argv) > 2 else ""}], cfg, out)
    print(json.dumps({k: str(v) for k, v in res.items()}), f"{time.time() - t:.0f} s")
