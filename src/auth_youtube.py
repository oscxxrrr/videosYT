"""Autorización inicial de YouTube (se hace UNA sola vez en tu PC).

Uso:  python -m src.auth_youtube
Genera secrets/token.json con el refresh token. Después se copia a GitHub Secrets (YT_TOKEN_JSON).
"""
from google_auth_oauthlib.flow import InstalledAppFlow

from .config import SECRETS_DIR
from .youtube import SCOPES, TOKEN_PATH


def main() -> None:
    secret = SECRETS_DIR / "client_secret.json"
    if not secret.exists():
        raise SystemExit(f"Falta {secret}. Descárgalo de Google Cloud (credencial OAuth 'Desktop app').")
    flow = InstalledAppFlow.from_client_secrets_file(str(secret), SCOPES)
    print("\nAbre en tu navegador (Windows) la URL que aparece abajo, elige el CANAL donde se publicará")
    print("y acepta los permisos. Si sale 'Google no ha verificado esta aplicación': Configuración avanzada → Ir a ...\n")
    creds = flow.run_local_server(host="localhost", port=8765, open_browser=False,
                                  access_type="offline", prompt="consent")
    TOKEN_PATH.write_text(creds.to_json())
    TOKEN_PATH.chmod(0o600)
    from .youtube import client
    me = client().channels().list(part="snippet", mine=True).execute()
    name = me["items"][0]["snippet"]["title"] if me.get("items") else "(sin canal)"
    print(f"\n✅ Token guardado en {TOKEN_PATH}\n✅ Canal autorizado: {name}\n")


if __name__ == "__main__":
    main()
