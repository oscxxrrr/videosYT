"""Orquestador diario.

  python -m src.main run                 # hace lo que toque hoy (genera y sube)
  python -m src.main run --no-upload     # genera el vídeo pero NO lo sube (para probar)
  python -m src.main run --date 2026-12-14 --no-upload   # simula otro día
  python -m src.main run --new-story     # fuerza empezar una historia nueva hoy
  python -m src.main status              # muestra el estado actual

Es idempotente: si se ejecuta dos veces el mismo día no vuelve a subir el vídeo,
y el texto ya generado se reutiliza (queda guardado en data/state.json).
"""
from __future__ import annotations

import argparse
import fcntl
import logging
import shutil
import sys
import traceback
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import notify
from .config import DATA_DIR, OUTPUT_DIR, load_config, setup_logging
from .llm import LLM
from .state import State
from .story import assign_voices, build_metadata, count_words, new_story, plan_scenes, write_chapter

log = logging.getLogger("main")


def today_local(cfg: dict) -> date:
    return datetime.now(ZoneInfo(cfg["timezone"])).date()


# ----------------------------------------------------------------------
def ensure_story(state: State, llm: LLM, cfg: dict, today: date, force_new: bool) -> dict:
    monday = today - timedelta(days=today.weekday())
    story = state.current
    if force_new or story is None or date.fromisoformat(story["start_date"]) < monday:
        # Lunes → historia de 7 partes. Si se arranca a mitad de semana, la historia
        # tiene las partes que quedan hasta el domingo (así el lunes siempre empieza una nueva).
        total = cfg["story"]["parts_per_week"] - today.weekday()
        story = new_story(llm, cfg, today, total, state.past_titles())
        state.stories.append(story)
        state.save(f"Nueva historia: {story['title']}")
    return story


def ensure_text(state: State, llm: LLM, cfg: dict, story: dict, part: int, today: date) -> dict:
    ch = story["chapters"].setdefault(str(part), {"part": part})
    if cfg["story"].get("mode") == "dialogue" and any("voice" not in c for c in story["bible"]["characters"]):
        assign_voices(story["bible"]["characters"], cfg)  # historia empezada antes de activar el modo diálogo
    if "text" not in ch:
        res = write_chapter(llm, cfg, story, part)
        ch.update(res, written_on=today.isoformat())
        state.save(f"{story['title']}: texto parte {part}")
    if "plan" not in ch:
        ch["plan"] = plan_scenes(llm, cfg, story, part, ch["text"], ch.get("lines"))
        state.save(f"{story['title']}: escenas parte {part}")
    return ch


def wait_until(hhmm: str | None, cfg: dict) -> None:
    """Espera hasta la hora indicada (España) antes de subir. Si ya ha pasado, sigue sin esperar."""
    if not hhmm:
        return
    import time
    tz = ZoneInfo(cfg["timezone"])
    h, m = (int(x) for x in hhmm.split(":"))
    target = datetime.now(tz).replace(hour=h, minute=m, second=0, microsecond=0)
    secs = (target - datetime.now(tz)).total_seconds()
    if secs > 0:
        log.info("Vídeo listo: se subirá a las %s (faltan %d min)", hhmm, secs // 60)
        time.sleep(secs)


def produce(state: State, cfg: dict, story: dict, part: int, upload: bool, upload_at: str | None = None) -> str | None:
    # Imports pesados aquí para que `status` sea rápido
    from .depth import depth_maps
    from .images import ImageGenerator
    from .render import render_video, scene_timings, scene_timings_from_lines
    from .subtitles import build_ass
    from .tts import synthesize, synthesize_dialogue

    ch = story["chapters"][str(part)]
    total = story["total_parts"]
    title = story["title"]
    work = OUTPUT_DIR / f"{story['id']}_parte{part}"
    work.mkdir(parents=True, exist_ok=True)

    log.info("── Parte %d/%d de «%s» ──", part, total, title)
    scenes = ch["plan"]["scenes"]
    if ch.get("lines"):  # modo diálogo: cada personaje con su voz, sin narrador
        audio, words, dur, line_starts = synthesize_dialogue(ch["lines"], story["bible"]["characters"], cfg, work)
        starts = scene_timings_from_lines(scenes, line_starts, dur)
    else:
        prefix = f"{title}. Parte {part}. " if cfg["story"].get("spoken_intro", True) else ""
        audio, words, dur = synthesize(prefix + ch["text"], cfg, work)
        starts = scene_timings(scenes, words, dur, count_words(prefix))
    images = ImageGenerator(cfg).generate(story, scenes, work)
    from .animate import animate_scenes
    clips = animate_scenes(images, scenes, cfg, work)  # escenas clave animadas con IA (si hay cuota)
    depths = depth_maps(images, cfg)
    tail = cfg["video"].get("tail_s", 0.8)
    subs = build_ass(words, cfg, title, part, total, dur + tail, work / "subs.ass")
    video = render_video(images, depths, starts, audio, subs, dur, cfg, work / "video.mp4",
                         seed=story["seed"] + part, prompts=[sc.get("prompt", "") for sc in scenes],
                         fx_choices=[sc.get("fx") for sc in scenes], clips=clips)

    if not upload:
        log.info("Modo prueba: vídeo NO subido → %s", video)
        return None

    wait_until(upload_at, cfg)
    from . import youtube
    prev = story["chapters"].get(str(part - 1), {}).get("video_id")
    prev_url = f"https://youtube.com/shorts/{prev}" if prev else None
    playlist_id = youtube.ensure_playlist(story, cfg)
    if playlist_id:
        state.save(f"{title}: lista de reproducción")
    playlist_url = f"https://www.youtube.com/playlist?list={playlist_id}" if playlist_id else None
    meta = build_metadata(cfg, story, part, ch["plan"], prev_url, playlist_url)

    video_id = youtube.upload(video, meta, cfg)
    ch.update(video_id=video_id, yt_title=meta["title"], uploaded_at=datetime.now().isoformat(timespec="seconds"))
    state.save(f"{title}: parte {part} subida ({video_id})")
    if playlist_id:
        youtube.add_to_playlist(playlist_id, video_id)
    notify.send(f"✅ Subido: {meta['title']}\nhttps://youtube.com/shorts/{video_id}")
    publish_tiktok(state, cfg, story, part, video, meta)
    return video_id


def publish_tiktok(state: State, cfg: dict, story: dict, part: int, video, meta: dict) -> None:
    """Sube también a TikTok. Si falla, avisa pero no estropea la publicación en YouTube."""
    from . import tiktok
    if not cfg.get("tiktok", {}).get("enabled", False):
        return
    if not tiktok.configured():
        log.info("TikTok activado pero sin claves (TIKTOK_*): se omite")
        return
    ch = story["chapters"][str(part)]
    if ch.get("tiktok_publish_id"):
        return
    try:
        res = tiktok.upload(video, meta, cfg)
        ch.update(tiktok_publish_id=res["publish_id"], tiktok_status=res["status"])
        state.save(f"{story['title']}: parte {part} en TikTok")
        how = "como borrador en tu bandeja de TikTok" if res["mode"] == "inbox" else f"({res['privacy']})"
        notify.send(f"🎵 TikTok: parte {part} subida {how}")
    except Exception as e:
        log.error("No se pudo subir a TikTok: %s", e)
        notify.send(f"⚠️ YouTube OK, pero TikTok falló:\n{e}")


def cleanup_outputs(keep: int = 4) -> None:
    dirs = sorted((d for d in OUTPUT_DIR.glob("*_parte*") if d.is_dir()), key=lambda d: d.stat().st_mtime)
    for d in dirs[:-keep]:
        shutil.rmtree(d, ignore_errors=True)


# ----------------------------------------------------------------------
def cmd_run(args, cfg) -> None:
    # Las pruebas (--no-upload) usan un estado separado para no ensuciar el real
    state = State(DATA_DIR / "state_test.json") if args.no_upload else State()
    llm = LLM(cfg)
    today = date.fromisoformat(args.date) if args.date else today_local(cfg)
    story = ensure_story(state, llm, cfg, today, args.new_story)
    start = date.fromisoformat(story["start_date"])
    due = min(story["total_parts"], (today - start).days + 1)
    log.info("Hoy %s → «%s», parte %d/%d", today, story["title"], due, story["total_parts"])

    for p in range(1, due + 1):  # todos los textos hasta hoy (contexto coherente aunque falte un día)
        ensure_text(state, llm, cfg, story, p, today)

    pending = [p for p in range(1, due + 1) if not story["chapters"][str(p)].get("video_id")]
    if args.no_upload:
        pending = [due]
    to_do = pending[-(1 + cfg["story"].get("max_catchup", 1)):]
    if not to_do:
        log.info("La parte de hoy ya está publicada. Nada que hacer.")
        return
    for p in to_do:
        produce(state, cfg, story, p, upload=not args.no_upload, upload_at=args.upload_at)
    cleanup_outputs()


def cmd_status(args, cfg) -> None:
    state = State(DATA_DIR / "state_test.json") if args.test else State()
    s = state.current
    if not s:
        print("Todavía no hay ninguna historia.")
        return
    print(f"Historia actual: «{s['title']}» (desde {s['start_date']}, {s['total_parts']} partes)")
    print(f"Premisa: {s['bible'].get('logline', '')}")
    for p in range(1, s["total_parts"] + 1):
        ch = s["chapters"].get(str(p), {})
        st = (f"subida → https://youtube.com/shorts/{ch['video_id']}" if ch.get("video_id")
              else "texto listo" if ch.get("text") else "pendiente")
        print(f"  Parte {p}: {st}")
    print(f"Historias totales: {len(state.stories)}")


def main() -> None:
    setup_logging()
    parser = argparse.ArgumentParser(prog="python -m src.main")
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--date", help="simular fecha AAAA-MM-DD")
    r.add_argument("--no-upload", action="store_true", help="generar sin subir a YouTube")
    r.add_argument("--new-story", action="store_true", help="forzar historia nueva hoy")
    r.add_argument("--upload-at", help="HH:MM (España): generar ya pero no subir hasta esa hora")
    st = sub.add_parser("status")
    st.add_argument("--test", action="store_true", help="ver el estado de las pruebas")
    args = parser.parse_args()
    cfg = load_config()

    if args.cmd == "status":
        return cmd_status(args, cfg)

    DATA_DIR.mkdir(exist_ok=True)
    lock = open(DATA_DIR / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.error("Ya hay otra ejecución en marcha.")
        sys.exit(2)
    try:
        cmd_run(args, cfg)
    except Exception as e:
        log.error("La ejecución falló: %s", e)
        traceback.print_exc()
        notify.send(f"❌ Error generando el Short de hoy:\n{e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
