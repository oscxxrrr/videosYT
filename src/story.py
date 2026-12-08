"""Generación de la historia: biblia semanal, capítulos diarios, escenas y metadatos."""
from __future__ import annotations

import logging
import random
import re
from datetime import date

from .llm import LLM

log = logging.getLogger("story")

WORD_RE = re.compile(r"[\wáéíóúüñÁÉÍÓÚÜÑ]+(?:['’-][\wáéíóúüñ]+)*", re.UNICODE)


def count_words(text: str) -> int:
    return len(WORD_RE.findall(text))


# ======================================================================
#  1) BIBLIA DE LA HISTORIA (se crea el primer día del arco)
# ======================================================================
def create_bible(llm: LLM, cfg: dict, total_parts: int, past_titles: list[str], start: date) -> dict:
    s = cfg["story"]
    system = (
        "Eres un guionista profesional de series de animación y experto en retención en YouTube Shorts. "
        "Creas historias ORIGINALES (nunca basadas en obras, personajes o marcas existentes). "
        "Respondes SOLO con JSON válido."
    )
    avoid = "; ".join(past_titles) if past_titles else "ninguna"
    user = f"""
Crea una historia original de {s['genre']} para {s['audience']}, narrada en {s['language']},
que se publicará en {total_parts} capítulos diarios de ~2 minutos cada uno.
Requisitos:
- Protagonista carismático con un objetivo claro y un antagonista o amenaza potente.
- Máximo 4 personajes con nombre. Mundo visualmente espectacular.
- Cada capítulo debe avanzar la trama y (salvo el último) terminar en un cliffhanger fuerte.
- El último capítulo cierra TODAS las tramas con un final satisfactorio.
- No repitas ideas de estas historias anteriores: {avoid}

Devuelve este JSON:
{{
  "title": "título corto y llamativo en español (máx. 35 caracteres)",
  "logline": "premisa en una frase",
  "world": "descripción del mundo y tono (español, 2-3 frases)",
  "visual_world": "descripción VISUAL del mundo en INGLÉS para generar imágenes (paleta, arquitectura, paisaje, época)",
  "characters": [
    {{"name": "...", "role": "...", "personality": "...",
      "visual": "descripción visual FIJA en INGLÉS: especie, edad, complexión, pelo, ojos, ropa con colores concretos, rasgo distintivo"}}
  ],
  "outline": ["resumen de lo que pasa en el capítulo 1", "... uno por capítulo, exactamente {total_parts}"],
  "ending": "cómo termina la historia"
}}"""
    bible = llm.json(system, user)
    for key in ("title", "characters", "outline"):
        if key not in bible:
            raise ValueError(f"La biblia no contiene '{key}'")
    outline = list(bible["outline"])[:total_parts]
    while len(outline) < total_parts:
        outline.append("Continúa la trama de forma coherente hacia el final.")
    bible["outline"] = outline
    log.info("Nueva historia: «%s» (%d partes)", bible["title"], total_parts)
    return bible


def new_story(llm: LLM, cfg: dict, start: date, total_parts: int, past_titles: list[str]) -> dict:
    bible = create_bible(llm, cfg, total_parts, past_titles, start)
    return {
        "id": start.isoformat(),
        "title": bible["title"].strip(),
        "start_date": start.isoformat(),
        "total_parts": total_parts,
        "seed": random.randint(1, 2_000_000_000),
        "bible": bible,
        "chapters": {},
        "playlist_id": None,
    }


# ======================================================================
#  2) CAPÍTULO DEL DÍA
# ======================================================================
def _bible_text(story: dict) -> str:
    b = story["bible"]
    chars = "\n".join(f"- {c['name']} ({c.get('role', '')}): {c.get('personality', '')}" for c in b["characters"])
    plan = "\n".join(f"  Parte {i + 1}: {o}" for i, o in enumerate(b["outline"]))
    return (f"TÍTULO: {story['title']}\nPREMISA: {b.get('logline', '')}\nMUNDO: {b.get('world', '')}\n"
            f"PERSONAJES:\n{chars}\nPLAN DE CAPÍTULOS:\n{plan}\nFINAL PREVISTO: {b.get('ending', '')}")


def write_chapter(llm: LLM, cfg: dict, story: dict, part: int) -> dict:
    s = cfg["story"]
    total = story["total_parts"]
    lo, hi = s["min_words"], s["max_words"]
    prev = [story["chapters"][str(p)] for p in range(1, part) if str(p) in story["chapters"]]
    summaries = "\n".join(f"Parte {i + 1}: {c['summary']}" for i, c in enumerate(prev)) or "(es el primer capítulo)"
    last_text = prev[-1]["text"] if prev else ""

    if part == 1:
        role = ("Es el PRIMER capítulo: empieza con una frase gancho brutal en los primeros 3 segundos, "
                "presenta al protagonista y el conflicto rápido, y termina con un cliffhanger.")
    elif part == total:
        role = ("Es el ÚLTIMO capítulo: resuelve el clímax y cierra TODAS las tramas con un final "
                "satisfactorio y emotivo. Termina con una frase final memorable (sin cliffhanger).")
    else:
        role = ("Es un capítulo intermedio: empieza retomando el cliffhanger anterior con tensión, "
                "avanza la trama con un giro y termina con un cliffhanger que obligue a ver la siguiente parte.")

    system = (
        "Eres un narrador de historias para YouTube Shorts en español de España. Escribes textos para ser "
        "LEÍDOS EN VOZ ALTA: frases cortas y rítmicas, lenguaje visual, emoción, cero relleno. "
        "Respondes SOLO con JSON válido."
    )
    base_user = f"""
{_bible_text(story)}

RESUMEN DE LO OCURRIDO HASTA AHORA:
{summaries}

TEXTO COMPLETO DEL CAPÍTULO ANTERIOR:
{last_text or '(no hay)'}

TAREA: escribe la PARTE {part} de {total}. {role}
Sigue el plan de la parte {part}: {story['bible']['outline'][part - 1]}

REGLAS ESTRICTAS:
- Entre {lo} y {hi} palabras EXACTAMENTE (cuenta bien; es para ~1 minuto 50 segundos de voz).
- Narración en tercera persona, tiempo pasado, coherente con todo lo anterior (nombres, objetos, heridas, lugares).
- Solo texto narrable: sin título, sin "Parte X", sin acotaciones, sin emojis, sin guiones de diálogo
  (si hay diálogo, intégralo con comillas « »).
- No hagas resúmenes de capítulos anteriores al empezar; continúa la acción directamente.

Devuelve JSON: {{"text": "el capítulo", "summary": "3-4 frases con los hechos clave, objetos, revelaciones y cómo queda todo al final"}}"""

    best: dict | None = None
    user = base_user
    for attempt in range(4):
        result = llm.json(system, user)
        text = re.sub(r"\s+", " ", str(result.get("text", ""))).strip()
        n = count_words(text)
        log.info("Capítulo %d/%d intento %d: %d palabras", part, total, attempt + 1, n)
        cand = {"text": text, "summary": str(result.get("summary", "")).strip(), "words": n}
        if best is None or abs(n - (lo + hi) / 2) < abs(best["words"] - (lo + hi) / 2):
            best = cand
        if lo <= n <= hi:
            break
        action = "ALARGA" if n < lo else "ACORTA"
        user = (base_user + f"\n\nTu versión anterior tenía {n} palabras (fuera de rango). {action} el texto "
                f"para que tenga entre {lo} y {hi} palabras, manteniendo la historia:\n{text}")
    assert best is not None
    if not best["summary"]:
        best["summary"] = best["text"][:400]
    return best


# ======================================================================
#  3) ESCENAS (prompts de imagen) + METADATOS DE YOUTUBE
# ======================================================================
def plan_scenes(llm: LLM, cfg: dict, story: dict, part: int, text: str) -> dict:
    n = cfg["visual"]["scenes"]
    b = story["bible"]
    chars = "\n".join(f"- {c['name']}: {c['visual']}" for c in b["characters"])
    system = ("Eres director de arte de una película de animación 3D y experto en SEO de YouTube Shorts. "
              "Respondes SOLO con JSON válido.")
    user = f"""
Historia: «{story['title']}» — Parte {part} de {story['total_parts']}.
Mundo visual: {b.get('visual_world', '')}
Personajes (apariencia fija, cópiala LITERALMENTE cada vez que aparezcan):
{chars}

TEXTO DEL CAPÍTULO:
{text}

TAREA 1: divide el texto en exactamente {n} fragmentos CONSECUTIVOS que lo cubran entero, copiando el texto
literal (sin cambiar ni omitir palabras). Para cada fragmento escribe un prompt de imagen en INGLÉS que describa
UNA imagen vertical espectacular: quién aparece (con su descripción visual completa), qué hace, emoción,
lugar, iluminación y tipo de plano (close-up, wide shot, low angle...). Varía los planos. Nunca pidas texto escrito.

TAREA 2: metadatos para YouTube en español:
- "hook": frase gancho de máx. 45 caracteres para el título (sin el nombre de la historia, sin hashtags)
- "description": 2-3 frases intrigantes sobre esta parte (sin spoilers del final)
- "tags": 8 etiquetas cortas en español sin #

Devuelve JSON:
{{"scenes": [{{"narration": "fragmento literal", "prompt": "english image prompt"}}],
  "hook": "...", "description": "...", "tags": ["..."]}}"""
    data = llm.json(system, user, temperature=0.7)
    scenes = [s for s in data.get("scenes", []) if s.get("prompt")]
    if len(scenes) < 4:
        raise ValueError(f"El LLM devolvió solo {len(scenes)} escenas")
    for sc in scenes:
        sc["words"] = max(1, count_words(sc.get("narration", "")))
    return {
        "scenes": scenes,
        "hook": str(data.get("hook", "")).strip(),
        "description": str(data.get("description", "")).strip(),
        "tags": [str(t).strip().lstrip("#") for t in data.get("tags", []) if str(t).strip()][:10],
    }


def build_metadata(cfg: dict, story: dict, part: int, plan: dict, prev_url: str | None,
                   playlist_url: str | None) -> dict:
    yt = cfg["youtube"]
    total = story["total_parts"]
    suffix = f" | Parte {part}/{total}"
    head = story["title"]
    if plan.get("hook"):
        head = f"{story['title']}: {plan['hook']}"
    max_head = 100 - len(suffix) - len(" #Shorts")
    if len(head) > max_head:
        head = story["title"][:max_head]
    title = f"{head}{suffix} #Shorts"

    lines = [f"📖 {story['title']} — Parte {part} de {total}", "", plan.get("description", "")]
    if part < total:
        lines += ["", "⏭️ Nueva parte cada día. ¡Suscríbete para no perderte la continuación!"]
    else:
        lines += ["", "🏁 Final de la historia. ¡Mañana empieza una nueva!"]
    if prev_url:
        lines += [f"⏮️ Parte anterior: {prev_url}"]
    if playlist_url:
        lines += [f"📚 Historia completa: {playlist_url}"]
    lines += ["", "Historia original narrada e ilustrada con ayuda de IA.", "",
              " ".join(yt["hashtags"] + ["#" + re.sub(r"\W", "", story["title"])])]
    tags = list(dict.fromkeys(yt["base_tags"] + plan.get("tags", []) + [story["title"]]))
    while sum(len(t) + 2 for t in tags) > 480:
        tags.pop()
    return {"title": title, "description": "\n".join(lines).strip(), "tags": tags}
