# Short diario automático — guía de puesta en marcha

## Qué hace cada día (GitHub Actions, sin tu PC)
1. Lunes: inventa una historia nueva de fantasía (7 partes). Martes-domingo: escribe la parte del día leyendo todo lo anterior.
2. Voz en off gratis (edge-tts) ajustada a 1:45-2:00.
3. 12 imágenes estilo película 3D (Pollinations, gratis) + profundidad (Depth Anything) → movimiento de cámara con efecto 3D.
4. Subtítulos dinámicos, título "Parte X/7", render 1080x1920.
5. Sube a YouTube con título, descripción, hashtags y lista de reproducción de la historia.
6. Guarda la memoria en `data/state.json` (commit automático en el repo).

## Comandos útiles (en tu PC)
```bash
source .venv/bin/activate
python -m src.main run --no-upload          # vídeo de prueba en output/, sin subir
python -m src.main status --test            # estado de las pruebas
python -m src.auth_youtube                  # autorizar YouTube (una vez)
python -m src.main run                      # ejecución real (genera y sube)
python -m src.main status                   # estado real
```

## Ajustes
Todo en `config.yaml`: voz, género, nº de escenas, estilo visual, privacidad, tamaño de subtítulos...
Música de fondo opcional: deja mp3 libres de derechos en `assets/music/` (p. ej. de la Biblioteca de audio de YouTube).

## Secretos de GitHub (Settings → Secrets and variables → Actions)
| Nombre | Obligatorio | Qué es |
|---|---|---|
| GEMINI_API_KEY | sí | aistudio.google.com |
| GROQ_API_KEY | recomendado | console.groq.com (respaldo) |
| POLLINATIONS_TOKEN | recomendado | auth.pollinations.ai |
| YT_TOKEN_JSON | sí | contenido de `secrets/token.json` |
| HF_TOKEN | opcional | huggingface.co (respaldo de imágenes) |
| TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID | opcional | avisos de éxito/error |
| TIKTOK_CLIENT_KEY / TIKTOK_CLIENT_SECRET | opcional | developers.tiktok.com → tu app |
| TIKTOK_REFRESH_TOKEN | no usar | TikTok solo se sube desde el PC (ver PC_SETUP.md) |

## TikTok (opcional)
1. GitHub → Settings → Pages → Source: *Deploy from a branch*, rama `main`, carpeta `/docs`.
   Publica la web de la app en https://oscxxrrr.github.io/videosYT/ (inicio, privacidad, términos y callback).
2. developers.tiktok.com → crea una app con los productos **Login Kit** y **Content Posting API**
   (scopes `user.info.basic`, `video.upload`, `video.publish`), plataforma Web, redirect URI
   `https://oscxxrrr.github.io/videosYT/callback.html`. Envíala a revisión.
3. Pon `TIKTOK_CLIENT_KEY` y `TIKTOK_CLIENT_SECRET` en `.env` y ejecuta `python -m src.auth_tiktok`.
4. Copia los 3 secretos `TIKTOK_*` a GitHub. Modo (`tiktok.mode` en config.yaml): `inbox` = borrador en tu
   TikTok que publicas tú; `direct` = se publica solo (privado hasta que TikTok audite la app).
   El permiso dura 365 días: repite el paso 3 una vez al año.

## Límites gratuitos a vigilar
- Gemini/Groq: límites diarios por modelo (el bot hace ~3-6 llamadas/día: sobra).
- Pollinations: sin token ~1 imagen cada 15 s (12 imágenes ≈ 3-4 min).
- YouTube API: 10.000 unidades/día; una subida ≈ 1.600.
- GitHub Actions (repo privado): 2.000 min/mes; el bot usa ~20-25 min/día ≈ 700 min/mes.
- Proyectos de Google Cloud sin auditoría: los vídeos se suben en PRIVADO hasta que YouTube apruebe la auditoría.
