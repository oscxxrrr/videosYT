"""Cliente LLM con respaldo: Gemini (gratis) -> Groq (gratis). Siempre devuelve JSON."""
from __future__ import annotations

import json
import logging
import re
import time

import requests

from .config import env

log = logging.getLogger("llm")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, cfg: dict):
        self.cfg = cfg["llm"]

    # ------------------------------------------------------------------
    def json(self, system: str, user: str, temperature: float | None = None) -> dict:
        """Pide una respuesta JSON. Prueba proveedores/modelos en orden con reintentos."""
        temperature = self.cfg.get("temperature", 0.9) if temperature is None else temperature
        errors: list[str] = []
        for provider in self.cfg["order"]:
            models = self.cfg.get(f"{provider}_models", [])
            key = env("GEMINI_API_KEY" if provider == "gemini" else "GROQ_API_KEY")
            if not key:
                errors.append(f"{provider}: sin API key")
                continue
            for model in models:
                for attempt in range(3):
                    try:
                        call = self._gemini if provider == "gemini" else self._groq
                        raw = call(key, model, system, user, temperature)
                        return _parse_json(raw)
                    except _Fatal as e:  # modelo inexistente, clave inválida...: pasar al siguiente
                        errors.append(f"{provider}/{model}: {e}")
                        log.warning("%s/%s no disponible: %s", provider, model, e)
                        break
                    except Exception as e:  # cuota, red, JSON roto: reintentar
                        errors.append(f"{provider}/{model}#{attempt + 1}: {e}")
                        if _overloaded(e):  # saturado o colgado: mejor probar el siguiente modelo ya
                            log.warning("%s/%s saturado (%s). Paso al siguiente modelo", provider, model,
                                        str(e)[:80])
                            break
                        wait = 15 * (attempt + 1)
                        log.warning("%s/%s falló (%s). Reintento en %ss", provider, model, e, wait)
                        time.sleep(wait)
        raise LLMError("Ningún proveedor LLM respondió:\n" + "\n".join(errors[-8:]))

    # ------------------------------------------------------------------
    def _gemini(self, key: str, model: str, system: str, user: str, temperature: float) -> str:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"},
        }
        r = requests.post(GEMINI_URL.format(model=model), json=body, timeout=180,
                          headers={"x-goog-api-key": key})
        _raise_for(r)
        data = r.json()
        try:
            return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError):
            raise RuntimeError(f"respuesta vacía/bloqueada: {str(data)[:300]}")

    def _groq(self, key: str, model: str, system: str, user: str, temperature: float) -> str:
        body = {
            "model": model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        r = requests.post(GROQ_URL, json=body, timeout=180, headers={"Authorization": f"Bearer {key}"})
        _raise_for(r)
        return r.json()["choices"][0]["message"]["content"]


class _Fatal(Exception):
    pass


def _overloaded(e: Exception) -> bool:
    msg = str(e)
    return isinstance(e, requests.Timeout) or "HTTP 503" in msg or "UNAVAILABLE" in msg


def _raise_for(r: requests.Response) -> None:
    if r.ok:
        return
    msg = f"HTTP {r.status_code}: {r.text[:300]}"
    if r.status_code in (400, 401, 403, 404):
        raise _Fatal(msg)
    raise RuntimeError(msg)


def _parse_json(raw: str) -> dict:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.S)
        if m:
            return json.loads(m.group(0))
        raise
