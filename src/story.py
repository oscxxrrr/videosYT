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
    voices = cfg["tts"]["voices"]
    voice_keys = ", ".join(voices)
    voice_help = "; ".join(f"{k} = {v['desc']}" for k, v in voices.items())
    user = f"""
Crea una historia original de {s['genre']} para {s['audience']}, narrada en {s['language']},
que se publicará en {total_parts} capítulos diarios de ~2 minutos cada uno.
Requisitos:
- Protagonista carismático con un objetivo claro y un antagonista o amenaza potente.
- Entre 3 y 5 personajes con nombre, de edades/tipos variados (que sus voces se distingan). Mundo visualmente espectacular.
- Cada personaje tiene un tipo de voz que encaje con su edad y sexo: {voice_help}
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
    {{"name": "...", "role": "...", "personality": "...", "voice": "uno de: {voice_keys}",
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
    assign_voices(bible["characters"], cfg)
    log.info("Nueva historia: «%s» (%d partes)", bible["title"], total_parts)
    return bible


def assign_voices(characters: list[dict], cfg: dict) -> None:
    """Valida el tipo de voz de cada personaje y desplaza el tono si dos comparten tipo."""
    voices = cfg["tts"]["voices"]
    used: dict[str, int] = {}
    for c in characters:
        v = str(c.get("voice", "")).strip().lower().replace("ñ", "n")
        if v not in voices:
            v = "hombre"
        c["voice"] = v
        n = used.get(v, 0)
        c["pitch_offset"] = [0, 12, -10, 20, -18][n % 5]  # misma voz base → tono distinto
        used[v] = n + 1
        log.info("Voz de %s: %s (%+d Hz)", c.get("name"), v, c["pitch_offset"])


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


def _chapter_context(story: dict, part: int) -> tuple[str, str, str]:
    total = story["total_parts"]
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
    return summaries, last_text, role


def write_dialogue_chapter(llm: LLM, cfg: dict, story: dict, part: int) -> dict:
    """Capítulo SOLO con diálogos de los personajes (sin narrador), como un radioteatro."""
    s = cfg["story"]
    total = story["total_parts"]
    lo, hi = s.get("dialogue_min_words", 215), s.get("dialogue_max_words", 245)
    summaries, last_text, role = _chapter_context(story, part)
    chars = story["bible"]["characters"]
    names = [c["name"] for c in chars]
    voices = cfg["tts"]["voices"]
    cast = "\n".join(f"- {c['name']} ({voices.get(c.get('voice'), {}).get('desc', '')}): {c.get('personality', '')}"
                     for c in chars)

    system = (
        "Eres guionista de radioteatro y de series de animación para YouTube Shorts, en español de España. "
        "Escribes escenas contadas SOLO con las voces de los personajes, sin narrador: el público debe entender "
        "todo (dónde están, qué pasa, qué sienten) únicamente por lo que dicen. Diálogos naturales, rápidos, "
        "con emoción y humor cuando encaje. Respondes SOLO con JSON válido."
    )
    base_user = f"""
{_bible_text(story)}

REPARTO (solo pueden hablar estos personajes, usa el nombre EXACTO):
{cast}

RESUMEN DE LO OCURRIDO HASTA AHORA:
{summaries}

GUION COMPLETO DEL CAPÍTULO ANTERIOR:
{last_text or '(no hay)'}

TAREA: escribe la PARTE {part} de {total} como diálogo. {role}
Sigue el plan de la parte {part}: {story['bible']['outline'][part - 1]}

REGLAS ESTRICTAS:
- SIN NARRADOR. Solo frases dichas en voz alta por los personajes del reparto.
- Los personajes describen lo que ven y hacen de forma natural ("¡Mira, el puente se está derrumbando!",
  "Agárrate a mi mano"), para que se entienda la acción sin verla.
- Entre {lo} y {hi} palabras EN TOTAL sumando todas las frases (cuenta bien; ~1 min 50 s de audio).
- Entre 18 y 32 intervenciones. Cada intervención: 1-3 frases cortas (máx. 30 palabras).
- Deben hablar al menos 2 personajes distintos; alterna para que sea dinámico.
- Coherente con todo lo anterior (nombres, objetos, heridas, lugares).
- Sin acotaciones entre paréntesis, sin efectos de sonido escritos, sin emojis, sin nombres dentro del texto
  hablado al principio de la línea.

Devuelve JSON:
{{"lines": [{{"speaker": "Nombre exacto", "text": "lo que dice"}}],
  "summary": "3-4 frases con los hechos clave, objetos, revelaciones y cómo queda todo al final"}}"""

    best: dict | None = None
    user = base_user
    lookup = {n.strip().lower(): n for n in names}
    for attempt in range(4):
        result = llm.json(system, user)
        lines = []
        for ln in result.get("lines", []):
            spk = lookup.get(str(ln.get("speaker", "")).strip().lower())
            txt = re.sub(r"\s+", " ", re.sub(r"\([^)]*\)|\[[^\]]*\]|\*", "", str(ln.get("text", "")))).strip()
            if spk and count_words(txt):
                lines.append({"speaker": spk, "text": txt})
        n = sum(count_words(ln["text"]) for ln in lines)
        log.info("Capítulo %d/%d (diálogo) intento %d: %d líneas, %d palabras", part, total, attempt + 1, len(lines), n)
        text = "\n".join(f"{ln['speaker']}: {ln['text']}" for ln in lines)
        cand = {"lines": lines, "text": text, "summary": str(result.get("summary", "")).strip(), "words": n}
        if len(lines) >= 6 and (best is None or abs(n - (lo + hi) / 2) < abs(best["words"] - (lo + hi) / 2)):
            best = cand
        if len(lines) >= 6 and lo <= n <= hi:
            break
        action = "ALARGA" if n < lo else "ACORTA"
        user = (base_user + f"\n\nTu versión anterior tenía {n} palabras en {len(lines)} intervenciones válidas "
                f"(fuera de rango o con hablantes que no están en el reparto). {action} el guion para que tenga "
                f"entre {lo} y {hi} palabras, manteniendo la historia:\n{text}")
    if best is None:
        raise ValueError("El LLM no devolvió un diálogo válido")
    if not best["summary"]:
        best["summary"] = best["text"][:400]
    return best


def write_chapter(llm: LLM, cfg: dict, story: dict, part: int) -> dict:
    if cfg["story"].get("mode") == "dialogue":
        return write_dialogue_chapter(llm, cfg, story, part)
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


_META_TASK = """TAREA 2: metadatos para YouTube en español:
- "hook": frase gancho de máx. 45 caracteres para el título (sin el nombre de la historia, sin hashtags)
- "description": 2-3 frases intrigantes sobre esta parte (sin spoilers del final)
- "tags": 8 etiquetas cortas en español sin #"""


def _plan_dialogue_scenes(llm: LLM, story: dict, part: int, lines: list[dict], n: int, chars: str) -> dict:
    b = story["bible"]
    n = min(n, len(lines))
    numbered = "\n".join(f"[{i}] {ln['speaker']}: {ln['text']}" for i, ln in enumerate(lines))
    system = ("Eres director de arte de una película de animación 3D y experto en SEO de YouTube Shorts. "
              "Respondes SOLO con JSON válido.")
    user = f"""
Historia: «{story['title']}» — Parte {part} de {story['total_parts']}.
Mundo visual: {b.get('visual_world', '')}
Personajes (apariencia fija, cópiala LITERALMENTE cada vez que aparezcan):
{chars}

GUION (diálogo numerado; no hay narrador):
{numbered}

TAREA 1: divide el guion en exactamente {n} planos CONSECUTIVOS. Cada plano empieza en una intervención:
indica en "line" el número de la intervención donde empieza (el primero es 0; números estrictamente crecientes;
el último menor que {len(lines)}). Para cada plano escribe un prompt de imagen en INGLÉS de UNA imagen vertical
espectacular de lo que ocurre en ese tramo: muestra al personaje que habla (con su descripción visual completa)
y con quién habla, su emoción y gesto, el lugar, la iluminación y el tipo de plano (close-up, medium shot, wide shot,
over-the-shoulder, low angle...). Varía los planos. Nunca pidas texto escrito.
Elige también los efectos animados del plano según lo que pasa en él (no según el pelo u ojos de los personajes):
- "particles": "embers" (fuego, lava, forja), "snow" (nieva), "rain" (llueve), "sparkles" (magia, cristales,
  estrellas), "dust" (cualquier otro caso)
- "fog": true si hay niebla, humo, bruma o es una cueva/pantano
- "action": true si hay lucha, persecución, explosión, derrumbe o un monstruo atacando (tiembla la cámara)
- "light": true si hay fuego, rayos o magia brillando (la luz parpadea)

{_META_TASK}

Devuelve JSON:
{{"scenes": [{{"line": 0, "prompt": "english image prompt", "particles": "dust", "fog": false, "action": false, "light": false}}],
  "hook": "...", "description": "...", "tags": ["..."]}}"""
    data = llm.json(system, user, temperature=0.7)
    raw = [sc for sc in data.get("scenes", []) if sc.get("prompt")]
    scenes, last = [], -1
    for sc in raw:
        try:
            ln = int(sc.get("line", -1))
        except (TypeError, ValueError):
            continue
        if last < ln < len(lines):
            scenes.append({"line": ln, "prompt": sc["prompt"],
                           "fx": {k: sc.get(k) for k in ("particles", "fog", "action", "light") if k in sc}})
            last = ln
    if len(scenes) < 4:
        raise ValueError(f"El LLM devolvió solo {len(scenes)} escenas válidas")
    scenes[0]["line"] = 0
    for i, sc in enumerate(scenes):
        end = scenes[i + 1]["line"] if i + 1 < len(scenes) else len(lines)
        sc["narration"] = " ".join(ln["text"] for ln in lines[sc["line"]:end])
        sc["words"] = max(1, count_words(sc["narration"]))
    return {
        "scenes": scenes,
        "hook": str(data.get("hook", "")).strip(),
        "description": str(data.get("description", "")).strip(),
        "tags": [str(t).strip().lstrip("#") for t in data.get("tags", []) if str(t).strip()][:10],
    }


# ======================================================================
#  3) ESCENAS (prompts de imagen) + METADATOS DE YOUTUBE
# ======================================================================
def plan_scenes(llm: LLM, cfg: dict, story: dict, part: int, text: str, lines: list[dict] | None = None) -> dict:
    n = cfg["visual"]["scenes"]
    b = story["bible"]
    chars = "\n".join(f"- {c['name']}: {c['visual']}" for c in b["characters"])
    if lines:
        return _plan_dialogue_scenes(llm, story, part, lines, n, chars)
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
