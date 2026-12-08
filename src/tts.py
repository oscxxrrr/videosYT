"""Voz en off con edge-tts (gratis) + marcas de tiempo por palabra para los subtítulos.

Ajusta la velocidad automáticamente para que el audio dure entre min_seconds y max_seconds.
"""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
from pathlib import Path

import edge_tts

log = logging.getLogger("tts")


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    )
    return float(out.stdout.strip())


async def _synth(text: str, voice: str, rate: str, out_path: Path) -> list[dict]:
    try:
        comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    except TypeError:  # versiones antiguas de edge-tts no tienen 'boundary'
        comm = edge_tts.Communicate(text, voice, rate=rate)
    words: list[dict] = []
    with open(out_path, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7
                words.append({"text": chunk["text"], "start": start, "end": start + chunk["duration"] / 1e7})
    return words


def synthesize(text: str, cfg: dict, out_dir: Path) -> tuple[Path, list[dict], float]:
    """Devuelve (ruta_mp3, palabras_con_tiempos, duración)."""
    t = cfg["tts"]
    out_path = out_dir / "voice.mp3"
    words_path = out_dir / "words.json"
    rate_pct = 0
    best = None
    for attempt in range(4):
        rate = f"{rate_pct:+d}%"
        for net_try in range(4):
            try:
                words = asyncio.run(_synth(text, t["voice"], rate, out_path))
                if not words:
                    raise RuntimeError("edge-tts no devolvió marcas de palabra")
                break
            except Exception as e:
                if net_try == 3:
                    raise
                log.warning("edge-tts falló (%s), reintento...", e)
                time.sleep(10 * (net_try + 1))
        dur = probe_duration(out_path)
        log.info("Voz con velocidad %s → %.1f s", rate, dur)
        best = (rate_pct, words, dur)
        if t["min_seconds"] <= dur <= t["max_seconds"]:
            break
        # duración ∝ 1/(1+rate). Calcula la velocidad necesaria para llegar al objetivo.
        factor = (1 + rate_pct / 100) * dur / t["target_seconds"]
        new_rate = int(round((factor - 1) * 100))
        new_rate = max(-25, min(35, new_rate))
        if new_rate == rate_pct:
            break
        rate_pct = new_rate
    assert best is not None
    rate_pct, words, dur = best
    if not (t["min_seconds"] <= dur <= t["max_seconds"]):
        log.warning("Duración final %.1f s fuera del rango deseado (se acepta igualmente)", dur)
    words_path.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    return out_path, words, dur
