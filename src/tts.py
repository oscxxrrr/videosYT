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


# ======================================================================
#  MODO DIÁLOGO: cada personaje con su voz, sin narrador
# ======================================================================
async def _synth_line(text: str, voice: str, rate: str, pitch: str, out_path: Path) -> list[dict]:
    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, boundary="WordBoundary")
    words: list[dict] = []
    with open(out_path, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7
                words.append({"text": chunk["text"], "start": start, "end": start + chunk["duration"] / 1e7})
    return words


def _decode_wav(src: Path, sr: int) -> "np.ndarray":
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(src), "-f", "s16le", "-ac", "1", "-ar", str(sr), "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.int16)


def _shift_rate(rate: str, extra: int) -> str:
    return f"{int(rate.rstrip('%')) + extra:+d}%"


def voice_for(character: dict, cfg: dict) -> dict:
    voices = cfg["tts"]["voices"]
    v = dict(voices.get(character.get("voice", ""), voices["hombre"]))
    v["pitch"] = f"{int(v['pitch'].rstrip('Hz')) + int(character.get('pitch_offset', 0)):+d}Hz"
    return v


def synthesize_dialogue(lines: list[dict], characters: list[dict], cfg: dict,
                        out_dir: Path) -> tuple[Path, list[dict], float, list[float]]:
    """Sintetiza cada línea con la voz de su personaje y las une con pausas naturales.

    Devuelve (ruta_wav, palabras_con_tiempos, duración, inicio_de_cada_línea).
    Si la duración total sale del rango, se acelera/frena todo con atempo (sin cambiar el tono).
    """
    import numpy as np
    import wave

    t = cfg["tts"]
    sr = 24000
    by_name = {c["name"].strip().lower(): c for c in characters}
    parts_dir = out_dir / "lines"
    parts_dir.mkdir(exist_ok=True)

    chunks: list[np.ndarray] = []
    words: list[dict] = []
    line_starts: list[float] = []
    pos = 0.0
    prev_speaker = None
    for i, ln in enumerate(lines):
        ch = by_name.get(str(ln["speaker"]).strip().lower(), {"name": ln["speaker"], "voice": "hombre"})
        v = voice_for(ch, cfg)
        mp3 = parts_dir / f"{i:03d}.mp3"
        for net_try in range(4):
            try:
                w = asyncio.run(_synth_line(ln["text"], v["voice"], _shift_rate(v["rate"], 0), v["pitch"], mp3))
                if not w:
                    raise RuntimeError("edge-tts no devolvió marcas de palabra")
                break
            except Exception as e:
                if net_try == 3:
                    raise
                log.warning("edge-tts falló en la línea %d (%s), reintento...", i, e)
                time.sleep(5 * (net_try + 1))
        if i > 0:
            gap = t.get("speaker_pause_s", 0.38) if ch["name"] != prev_speaker else t.get("line_pause_s", 0.22)
            chunks.append(np.zeros(int(gap * sr), dtype=np.int16))
            pos += gap
        audio = _decode_wav(mp3, sr)
        line_starts.append(pos)
        for x in w:
            words.append({"text": x["text"], "start": pos + x["start"], "end": pos + x["end"],
                          "line": i, "speaker": ch["name"]})
        chunks.append(audio)
        pos += len(audio) / sr
        prev_speaker = ch["name"]

    dur = pos
    raw = out_dir / "voice_raw.wav"
    with wave.open(str(raw), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(sr)
        f.writeframes(np.concatenate(chunks).tobytes())

    out_path = out_dir / "voice.wav"
    factor = 1.0
    if dur < t["min_seconds"]:  # solo lo justo para entrar en el rango: la voz conserva su ritmo natural
        factor = max(0.9, dur / t["min_seconds"])
    elif dur > t["max_seconds"]:
        factor = min(1.2, dur / t["max_seconds"])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-filter:a", f"atempo={factor:.4f}", str(out_path)],
                   check=True)
    if factor != 1.0:
        for x in words:
            x["start"] /= factor
            x["end"] /= factor
        line_starts = [s / factor for s in line_starts]
        dur /= factor
    log.info("Diálogo: %d líneas, %d personajes, %.1f s (tempo x%.2f)",
             len(lines), len({ln['speaker'] for ln in lines}), dur, factor)
    if not (t["min_seconds"] <= dur <= t["max_seconds"]):
        log.warning("Duración final %.1f s fuera del rango deseado (se acepta igualmente)", dur)
    (out_dir / "words.json").write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    return out_path, words, dur, line_starts
