"""Subtítulos dinámicos estilo Shorts (.ASS): 1-3 palabras, palabra activa resaltada y efecto "pop".
Incluye el rótulo de título al inicio y la etiqueta fija "PARTE X/7" arriba.
"""
from __future__ import annotations

from pathlib import Path


# Colores (formato ASS &HBBGGRR&) para el nombre de cada personaje
SPEAKER_COLORS = ["&H00FFB347&", "&H009BFF7A&", "&H00B98CFF&", "&H007AC8FF&", "&H00E08BFF&", "&H00FFE27A&"]


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(word: str) -> str:
    return word.replace("{", "").replace("}", "").replace("\\", "").strip().upper()


def _group(words: list[dict], max_words: int) -> list[list[dict]]:
    groups: list[list[dict]] = []
    cur: list[dict] = []
    for i, w in enumerate(words):
        if cur and (len(cur) >= max_words or w["start"] - cur[-1]["end"] > 0.35
                    or w.get("line") != cur[-1].get("line")):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def build_ass(words: list[dict], cfg: dict, title: str, part: int, total: int,
              duration: float, out_path: Path) -> Path:
    s = cfg["subtitles"]
    W, H = cfg["video"]["width"], cfg["video"]["height"]
    font, size = s["font_name"], s["font_size"]
    hl = "&H" + s["highlight_color"].replace("&H", "").replace("&", "")[-6:] + "&"  # &HBBGGRR& para \\c
    y = s.get("y_position", 1280)

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,100,100,2,0,1,7,4,5,60,60,0,1
Style: Title,{font},104,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,100,100,2,0,1,8,5,5,70,70,0,1
Style: Badge,{font},56,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,100,100,3,0,1,5,3,8,40,40,0,1
Style: Speaker,{font},64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,100,100,2,0,1,5,3,5,40,40,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev: list[str] = []
    # Etiqueta fija arriba durante todo el vídeo
    ev.append(f"Dialogue: 2,{_ts(0)},{_ts(duration)},Badge,,0,0,0,,{{\\pos({W // 2},150)}}"
              f"PARTE {part}/{total}")
    # Rótulo grande del título al principio (2,6 s)
    ev.append(f"Dialogue: 3,{_ts(0)},{_ts(2.6)},Title,,0,0,0,,{{\\pos({W // 2},{H // 2 - 300})"
              f"\\fad(150,300)\\fscx70\\fscy70\\t(0,250,\\fscx100\\fscy100)}}{_clean(title)}\\N"
              f"{{\\c{hl}}}PARTE {part}")

    # Modo diálogo: nombre del personaje que habla, con un color propio, encima de los subtítulos
    if words and "speaker" in words[0]:
        colors: dict[str, str] = {}
        lines: list[list[dict]] = []
        for w in words:
            if lines and lines[-1][-1]["line"] == w["line"]:
                lines[-1].append(w)
            else:
                lines.append([w])
        for li, ln in enumerate(lines):
            spk = ln[0]["speaker"]
            col = colors.setdefault(spk, SPEAKER_COLORS[len(colors) % len(SPEAKER_COLORS)])
            end = lines[li + 1][0]["start"] if li + 1 < len(lines) else min(duration, ln[-1]["end"] + 0.6)
            ev.append(f"Dialogue: 1,{_ts(ln[0]['start'])},{_ts(end)},Speaker,,0,0,0,,"
                      f"{{\\pos({W // 2},{y - int(size * 1.05)})\\c{col}}}{_clean(spk)}")

    groups = _group(words, s.get("max_words_per_line", 3))
    for gi, g in enumerate(groups):
        g_end = groups[gi + 1][0]["start"] if gi + 1 < len(groups) else min(duration, g[-1]["end"] + 0.6)
        for wi, w in enumerate(g):
            start = w["start"]
            end = g[wi + 1]["start"] if wi + 1 < len(g) else g_end
            if end <= start:
                continue
            parts = []
            for k, other in enumerate(g):
                txt = _clean(other["text"])
                parts.append(f"{{\\c{hl}}}{txt}{{\\c&H00FFFFFF&}}" if k == wi else txt)
            pop = "\\fscx80\\fscy80\\t(0,90,\\fscx100\\fscy100)" if wi == 0 else ""
            ev.append(f"Dialogue: 1,{_ts(start)},{_ts(end)},Sub,,0,0,0,,{{\\pos({W // 2},{y}){pop}}}"
                      + " ".join(parts))
    out_path.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return out_path
