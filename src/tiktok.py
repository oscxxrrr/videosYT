"""Subida a TikTok con la API oficial (Content Posting API).

Dos modos (config.yaml → tiktok.mode):
  direct → se publica directamente. Mientras TikTok no haya auditado la app, solo puede
           publicarse como PRIVADO (SELF_ONLY); tras la auditoría, público.
  inbox  → llega a tu app de TikTok como borrador (notificación en la bandeja) y lo publicas
           tú con un par de toques (ahí puedes ponerlo público y añadirle un sonido).

Claves: TIKTOK_CLIENT_KEY y TIKTOK_CLIENT_SECRET (en .env) + secrets/tiktok_token.json
(se obtiene una vez con:  python -m src.auth_tiktok).

TikTok entrega un refresh token NUEVO cada vez que se renueva el permiso y el anterior deja de
valer. Por eso solo sube a TikTok el PC, que guarda el nuevo en secrets/tiktok_token.json en cada
renovación. GitHub Actions no puede reescribir sus secretos: si usara TIKTOK_REFRESH_TOKEN,
invalidaría el token del PC y al día siguiente fallaría (es lo que pasaba).
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

import requests

from .config import SECRETS_DIR, env

log = logging.getLogger("tiktok")

API = "https://open.tiktokapis.com/v2"
TOKEN_PATH = SECRETS_DIR / "tiktok_token.json"
SINGLE_CHUNK_MAX = 64 * 1024 * 1024
CHUNK = 10 * 1024 * 1024


class TikTokError(RuntimeError):
    pass


def configured() -> bool:
    return bool(env("TIKTOK_CLIENT_KEY") and env("TIKTOK_CLIENT_SECRET") and _refresh_token())


def _refresh_token() -> str | None:
    # El archivo local va primero: es el que se actualiza en cada renovación.
    if TOKEN_PATH.exists():
        tok = json.loads(TOKEN_PATH.read_text()).get("refresh_token")
        if tok:
            return tok
    return env("TIKTOK_REFRESH_TOKEN")


def _check(r: requests.Response) -> dict:
    try:
        body = r.json()
    except ValueError:
        raise TikTokError(f"HTTP {r.status_code}: {r.text[:300]}")
    err = body.get("error") or {}
    if r.status_code >= 400 or (err.get("code") not in (None, "ok")):
        raise TikTokError(f"{err.get('code', r.status_code)}: {err.get('message', '')} (log_id {err.get('log_id', '-')})")
    return body.get("data") or {}


def access_token() -> str:
    refresh = _refresh_token()
    if not refresh:
        raise TikTokError("Falta el permiso de TikTok. Ejecuta: python -m src.auth_tiktok")
    r = requests.post(f"{API}/oauth/token/", timeout=30, data={
        "client_key": env("TIKTOK_CLIENT_KEY"),
        "client_secret": env("TIKTOK_CLIENT_SECRET"),
        "grant_type": "refresh_token",
        "refresh_token": refresh,
    })
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if "access_token" not in body:
        raise TikTokError(f"No se pudo renovar el permiso de TikTok ({body.get('error', r.status_code)}: "
                          f"{body.get('error_description', '')}). Vuelve a ejecutar: python -m src.auth_tiktok")
    body.setdefault("refresh_token", refresh)
    if TOKEN_PATH.parent.exists():  # guardar SIEMPRE el vigente: el anterior puede haber dejado de valer
        tmp = TOKEN_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(body))
        tmp.chmod(0o600)
        tmp.replace(TOKEN_PATH)
    elif body["refresh_token"] != refresh:
        log.error("TikTok ha emitido un refresh token nuevo y aquí no se puede guardar: "
                  "el permiso dejará de funcionar. Sube a TikTok solo desde el PC.")
    days = int(body.get("refresh_expires_in", 0)) // 86400
    if 0 < days < 30:
        log.warning("El permiso de TikTok caduca en %d días: repite python -m src.auth_tiktok", days)
    return body["access_token"]


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"}


def caption(meta: dict, cfg: dict) -> str:
    t = cfg.get("tiktok", {})
    title = re.sub(r"\s*#Shorts\b", "", meta["title"]).strip()
    tags = " ".join(t.get("hashtags", []))
    return f"{title}\n\n{tags}".strip()[:2000]


def _source_info(size: int) -> tuple[dict, int]:
    if size <= SINGLE_CHUNK_MAX:
        return {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": size, "total_chunk_count": 1}, size
    count = size // CHUNK  # el último trozo se lleva el resto
    return {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": CHUNK, "total_chunk_count": count}, CHUNK


def _put_file(upload_url: str, video: Path, size: int, chunk: int, count: int) -> None:
    with open(video, "rb") as f:
        for k in range(count):
            start = k * chunk
            end = size - 1 if k == count - 1 else start + chunk - 1
            f.seek(start)
            data = f.read(end - start + 1)
            for attempt in range(5):
                try:
                    r = requests.put(upload_url, data=data, timeout=300, headers={
                        "Content-Type": "video/mp4",
                        "Content-Length": str(len(data)),
                        "Content-Range": f"bytes {start}-{end}/{size}",
                    })
                    if r.status_code in (200, 201, 206):
                        break
                    raise TikTokError(f"subida del vídeo: HTTP {r.status_code} {r.text[:200]}")
                except (requests.ConnectionError, requests.Timeout, TikTokError) as e:
                    if attempt == 4:
                        raise
                    log.warning("Reintentando trozo %d/%d: %s", k + 1, count, str(e)[:150])
                    time.sleep(5 * (attempt + 1))
            log.info("TikTok: subido %d%%", int((end + 1) * 100 / size))


def _wait(token: str, publish_id: str, timeout_s: int = 600) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        d = _check(requests.post(f"{API}/post/publish/status/fetch/", headers=_headers(token),
                                 json={"publish_id": publish_id}, timeout=30))
        status = d.get("status", "")
        if status in ("PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"):
            return d
        if status == "FAILED":
            raise TikTokError(f"TikTok rechazó el vídeo: {d.get('fail_reason', 'sin motivo')}")
        time.sleep(10)
    log.warning("TikTok sigue procesando el vídeo; terminará por su cuenta")
    return {"status": "PROCESSING"}


def upload(video: Path, meta: dict, cfg: dict) -> dict:
    """Sube el vídeo. Devuelve {'publish_id', 'status', 'mode', 'privacy'}."""
    t = cfg.get("tiktok", {})
    mode = t.get("mode", "direct")
    token = access_token()
    size = video.stat().st_size
    source, chunk = _source_info(size)

    d = None
    if mode != "inbox":
        info = _check(requests.post(f"{API}/post/publish/creator_info/query/", headers=_headers(token),
                                    json={}, timeout=30))
        options = info.get("privacy_level_options") or ["SELF_ONLY"]
        privacy = t.get("privacy", "PUBLIC_TO_EVERYONE")
        if privacy not in options:
            log.warning("TikTok no permite '%s' (app sin auditar o cuenta privada): se publica como %s",
                        privacy, "SELF_ONLY" if "SELF_ONLY" in options else options[0])
            privacy = "SELF_ONLY" if "SELF_ONLY" in options else options[0]
        max_s = info.get("max_video_post_duration_sec")
        if max_s:
            log.info("TikTok: cuenta @%s, duración máxima %ss", info.get("creator_username", "?"), max_s)
        body = {
            "post_info": {
                "title": caption(meta, cfg),
                "privacy_level": privacy,
                "disable_duet": bool(info.get("duet_disabled", False)),
                "disable_stitch": bool(info.get("stitch_disabled", False)),
                "disable_comment": bool(info.get("comment_disabled", False)),
                "video_cover_timestamp_ms": int(t.get("cover_ms", 1500)),
                "is_aigc": bool(t.get("ai_label", True)),  # etiqueta de "contenido generado por IA"
            },
            "source_info": source,
        }
        try:
            d = _check(requests.post(f"{API}/post/publish/video/init/", headers=_headers(token),
                                     json=body, timeout=60))
        except TikTokError as e:
            # App sin auditar: solo deja publicar en privado. Mejor como borrador (lo publicas tú en público).
            if "unaudited" not in str(e) or privacy == "SELF_ONLY":
                raise
            log.warning("TikTok aún no ha auditado la app (%s): se envía como borrador", e)
            mode = "inbox"

    if d is None:
        d = _check(requests.post(f"{API}/post/publish/inbox/video/init/", headers=_headers(token),
                                 json={"source_info": source}, timeout=60))
        privacy = "borrador"

    publish_id, upload_url = d["publish_id"], d["upload_url"]
    _put_file(upload_url, video, size, chunk, source["total_chunk_count"])
    res = _wait(token, publish_id)
    log.info("TikTok: %s (%s)", res.get("status"), privacy)
    return {"publish_id": publish_id, "status": res.get("status"), "mode": mode, "privacy": privacy}
