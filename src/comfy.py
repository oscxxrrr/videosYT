"""Cliente mínimo de la API de ComfyUI (tu PC): subir imagen, encolar un workflow, esperar y descargar."""
from __future__ import annotations

import time
import uuid
from pathlib import Path

import requests

from .config import env

CLIENT_ID = uuid.uuid4().hex


def url(cfg_section: dict) -> str:
    return (env("COMFYUI_URL") or cfg_section.get("url", "http://127.0.0.1:8188")).rstrip("/")


def is_up(base: str) -> bool:
    try:
        requests.get(f"{base}/system_stats", timeout=3).raise_for_status()
        return True
    except Exception:
        return False


def check_models(base: str, needed: list[tuple[str, str | None]]) -> None:
    """needed = [(carpeta, archivo)]; lanza un error claro si falta alguno."""
    for folder, name in needed:
        if name and name not in requests.get(f"{base}/models/{folder}", timeout=10).json():
            raise RuntimeError(f"falta el modelo {name} en ComfyUI/models/{folder}")


def upload_image(base: str, path: Path) -> str:
    with open(path, "rb") as f:
        r = requests.post(f"{base}/upload/image", files={"image": (f"shortbot_{uuid.uuid4().hex[:8]}.png", f)},
                          data={"overwrite": "true"}, timeout=60)
    r.raise_for_status()
    info = r.json()
    return f"{info['subfolder']}/{info['name']}" if info.get("subfolder") else info["name"]


def run(base: str, workflow: dict, exts: tuple[str, ...], timeout: float) -> bytes:
    """Encola el workflow, espera al resultado y devuelve el primer archivo de salida con esas extensiones."""
    r = requests.post(f"{base}/prompt", json={"prompt": workflow, "client_id": CLIENT_ID}, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"ComfyUI rechazó el workflow: {r.text[:500]}")
    pid = r.json()["prompt_id"]
    item = _wait(base, pid, exts, timeout)
    v = requests.get(f"{base}/view", params={"filename": item["filename"], "subfolder": item.get("subfolder", ""),
                                             "type": item.get("type", "output")}, timeout=120)
    v.raise_for_status()
    return v.content


def _wait(base: str, pid: str, exts: tuple[str, ...], timeout: float) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(2)
        h = requests.get(f"{base}/history/{pid}", timeout=30).json().get(pid)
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
                        if isinstance(it, dict) and str(it.get("filename", "")).lower().endswith(exts):
                            return it
        if st.get("completed"):
            raise RuntimeError("ComfyUI terminó sin devolver el archivo")
    requests.post(f"{base}/interrupt", timeout=10)
    raise TimeoutError(f"ComfyUI tardó más de {timeout / 60:.0f} min")


def restart(base: str, wait_s: float = 600) -> bool:
    """Reinicia ComfyUI en Windows (desde WSL) para limpiar la VRAM cuando se queda colgado.
    Devuelve True si vuelve a responder. Sin powershell.exe (p. ej. en Actions) no hace nada."""
    import logging
    import os
    import shutil
    import subprocess

    log = logging.getLogger("comfy")
    ps = shutil.which("powershell.exe")
    win_dir = os.environ.get("COMFY_WIN", r"C:\ComfyUI-Zluda")
    if not ps:
        return False
    log.info("Reiniciando ComfyUI para liberar la gráfica...")
    kill = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*ComfyUI-Zluda*main.py*' -or "
            "$_.CommandLine -like '*main.py --use-quad-cross-attention*' } | "
            "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    subprocess.run([ps, "-NoProfile", "-Command", kill], cwd="/mnt/c", capture_output=True, timeout=120)
    time.sleep(5)
    start = (f"Start-Process -FilePath '{win_dir}\\comfyui-bot.bat' -WorkingDirectory '{win_dir}' "
             "-WindowStyle Minimized")
    subprocess.run([ps, "-NoProfile", "-Command", start], cwd="/mnt/c", capture_output=True, timeout=120)
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if is_up(base):
            log.info("ComfyUI listo de nuevo (%.0f s)", time.time() - t0)
            return True
        time.sleep(5)
    log.warning("ComfyUI no volvió a arrancar")
    return False


def free(base: str) -> None:
    """Descarga los modelos de la gráfica (VRAM)."""
    try:
        requests.post(f"{base}/free", json={"unload_models": True, "free_memory": True}, timeout=30)
    except Exception:
        pass
