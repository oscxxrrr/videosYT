"""Autorización inicial de TikTok (se hace UNA sola vez en tu PC).

Uso:  python -m src.auth_tiktok
Necesita TIKTOK_CLIENT_KEY y TIKTOK_CLIENT_SECRET en el archivo .env.
Genera secrets/tiktok_token.json y secrets/tiktok_refresh_token.txt;
Solo sube a TikTok el PC (GitHub Actions no, porque TikTok cambia el token al renovarlo).
"""
from __future__ import annotations

import json
import secrets
import sys
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from .config import SECRETS_DIR, env, load_config
from .tiktok import API, TOKEN_PATH

SCOPES = "user.info.basic,video.publish,video.upload"


def main() -> None:
    cfg = load_config()
    key, secret = env("TIKTOK_CLIENT_KEY"), env("TIKTOK_CLIENT_SECRET")
    if not (key and secret):
        raise SystemExit("Faltan TIKTOK_CLIENT_KEY y TIKTOK_CLIENT_SECRET en el archivo .env")
    redirect = cfg["tiktok"]["redirect_uri"]
    state = secrets.token_urlsafe(16)
    url = "https://www.tiktok.com/v2/auth/authorize/?" + urlencode({
        "client_key": key, "scope": SCOPES, "response_type": "code",
        "redirect_uri": redirect, "state": state,
    })
    print("\n1) Abre esta URL en tu navegador, entra con la cuenta de TikTok donde se publicará y pulsa Autorizar:\n")
    print(url)
    print("\n2) Te llevará a una página que muestra un código. Cópialo (o copia la dirección entera de la página).\n")
    raw = (sys.argv[1] if len(sys.argv) > 1 else input("Pega aquí el código: ")).strip()
    if raw.startswith("http"):
        q = parse_qs(urlparse(raw).query)
        if q.get("state", [state])[0] != state:
            raise SystemExit("La dirección pegada no corresponde a esta autorización: vuelve a empezar.")
        raw = q.get("code", [""])[0]
    if not raw:
        raise SystemExit("No se ha pegado ningún código.")

    r = requests.post(f"{API}/oauth/token/", timeout=30, data={
        "client_key": key, "client_secret": secret, "code": raw,
        "grant_type": "authorization_code", "redirect_uri": redirect,
    })
    body = r.json()
    if "refresh_token" not in body:
        raise SystemExit(f"TikTok no aceptó el código: {body.get('error')} {body.get('error_description', '')}\n"
                         "(el código caduca en unos minutos y solo vale una vez: repite el proceso)")
    SECRETS_DIR.mkdir(exist_ok=True)
    TOKEN_PATH.write_text(json.dumps(body))
    TOKEN_PATH.chmod(0o600)
    rt = SECRETS_DIR / "tiktok_refresh_token.txt"
    rt.write_text(body["refresh_token"])
    rt.chmod(0o600)

    granted = body.get("scope", "")
    me = requests.get(f"{API}/user/info/?fields=display_name", timeout=30,
                      headers={"Authorization": f"Bearer {body['access_token']}"}).json()
    name = (me.get("data") or {}).get("user", {}).get("display_name", "(desconocida)")
    days = int(body.get("refresh_expires_in", 0)) // 86400
    print(f"\n✅ Cuenta de TikTok autorizada: {name}")
    print(f"✅ Permisos concedidos: {granted}")
    print(f"✅ Guardado en {rt}  (válido {days} días)")
    print("   Listo: el PC subirá a TikTok y guardará solo el token nuevo cada vez que se renueve.\n")
    missing = {"video.publish", "video.upload"} - set(granted.split(","))
    if missing:
        print(f"⚠️  Faltan permisos: {', '.join(missing)} (añade el producto Content Posting API a la app)\n")


if __name__ == "__main__":
    main()
