"""Subida a YouTube con la API oficial (Data API v3) y listas de reproducción por historia."""
from __future__ import annotations

import json
import logging
import random
import time
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from .config import SECRETS_DIR, env

log = logging.getLogger("youtube")

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube"]
TOKEN_PATH = SECRETS_DIR / "token.json"
RETRIABLE_STATUS = {500, 502, 503, 504}


def get_credentials() -> Credentials:
    raw = env("YT_TOKEN_JSON")
    if raw:
        info = json.loads(raw)
    elif TOKEN_PATH.exists():
        info = json.loads(TOKEN_PATH.read_text())
    else:
        raise RuntimeError("No hay token de YouTube. Ejecuta: python -m src.auth_youtube")
    creds = Credentials.from_authorized_user_info(info, SCOPES)
    if not creds.valid:
        creds.refresh(Request())
    return creds


def client():
    return build("youtube", "v3", credentials=get_credentials(), cache_discovery=False)


def upload(video: Path, meta: dict, cfg: dict) -> str:
    yt_cfg = cfg["youtube"]
    yt = client()
    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": meta["description"][:4900],
            "tags": meta["tags"],
            "categoryId": yt_cfg["category_id"],
            "defaultLanguage": "es",
            "defaultAudioLanguage": "es",
        },
        "status": {
            "privacyStatus": yt_cfg["privacy"],
            "selfDeclaredMadeForKids": bool(yt_cfg["made_for_kids"]),
            "containsSyntheticMedia": bool(yt_cfg.get("synthetic_media", False)),
        },
    }
    media = MediaFileUpload(str(video), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    request = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    retry = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                log.info("Subiendo... %d%%", int(status.progress() * 100))
        except HttpError as e:
            if e.resp.status in RETRIABLE_STATUS and retry < 8:
                retry += 1
                time.sleep(min(60, 2 ** retry + random.random()))
                continue
            if b"quotaExceeded" in e.content or b"uploadLimitExceeded" in e.content:
                raise RuntimeError("Cuota diaria de YouTube agotada; se reintentará mañana") from e
            raise
        except (ConnectionError, TimeoutError, OSError) as e:
            if retry < 8:
                retry += 1
                log.warning("Error de red subiendo (%s), reintento %d", e, retry)
                time.sleep(min(60, 2 ** retry))
                continue
            raise
    video_id = response["id"]
    privacy = response.get("status", {}).get("privacyStatus")
    log.info("Vídeo subido: https://youtube.com/shorts/%s (visibilidad: %s)", video_id, privacy)
    if privacy != yt_cfg["privacy"]:
        log.warning("YouTube ha puesto el vídeo como '%s'. Probablemente el proyecto aún no ha pasado "
                    "la auditoría de la API.", privacy)
    return video_id


def ensure_playlist(story: dict, cfg: dict) -> str | None:
    if not cfg["youtube"].get("playlist_per_story"):
        return None
    if story.get("playlist_id"):
        return story["playlist_id"]
    try:
        res = client().playlists().insert(part="snippet,status", body={
            "snippet": {"title": f"{story['title']} (historia completa)"[:150],
                        "description": story["bible"].get("logline", ""), "defaultLanguage": "es"},
            "status": {"privacyStatus": cfg["youtube"]["privacy"]},
        }).execute()
        story["playlist_id"] = res["id"]
        return res["id"]
    except Exception as e:
        log.warning("No se pudo crear la lista de reproducción: %s", e)
        return None


def add_to_playlist(playlist_id: str, video_id: str) -> None:
    try:
        client().playlistItems().insert(part="snippet", body={"snippet": {
            "playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()
    except Exception as e:
        log.warning("No se pudo añadir el vídeo a la lista: %s", e)
