#!/usr/bin/env bash
# Ejecución diaria en el PC (la lanza el Programador de tareas de Windows; ver PC_SETUP.md).
#  1. Arranca ComfyUI-Zluda (si no estaba abierto) y espera a que responda.
#  2. Deja una "reserva" en el repo para que GitHub Actions no publique a la vez.
#  3. Genera el Short con todas las escenas animadas en tu GPU y lo sube.
#  4. Cierra ComfyUI (si lo abrió él) y quita la reserva.
# Si el PC no estaba encendido, GitHub Actions publica por la noche (con imágenes + efectos).
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p output/pc_logs
exec >>"output/pc_logs/$(TZ=Europe/Madrid date +%F).log" 2>&1
echo "===== $(date '+%F %T') inicio ====="

COMFY_DIR="${COMFY_DIR:-/mnt/c/ComfyUI-Zluda}"
COMFY_WIN="${COMFY_WIN:-C:\\ComfyUI-Zluda}"
URL="${COMFYUI_URL:-http://127.0.0.1:8188}"
LAST_HOUR=17          # si el PC se enciende después de las 17:00, ese día publica GitHub Actions (18:00)
UPLOAD_AT="${UPLOAD_AT:-17:30}"   # hora de publicación (España)
export PATH="$ROOT/.venv/bin:$PATH"

if [ "$(TZ=Europe/Madrid date +%-H)" -ge "$LAST_HOUR" ]; then
  echo "Son más de las ${LAST_HOUR}:00: la publicación de hoy la hará GitHub Actions."; exit 0
fi

git pull --rebase --autostash -q || echo "AVISO: git pull falló"
if .venv/bin/python - <<'PY'
import json, sys
from datetime import datetime
from zoneinfo import ZoneInfo
today = datetime.now(ZoneInfo("Europe/Madrid")).date()
s = json.load(open("data/state.json", encoding="utf-8"))["stories"][-1]
start = datetime.fromisoformat(s["start_date"]).date(); due = min(s["total_parts"], (today - start).days + 1)
ch = s["chapters"].get(str(due), {})
sys.exit(0 if ch.get("video_id") and (today - start).days < s["total_parts"] else 1)
PY
then echo "La parte de hoy ya está publicada."; exit 0; fi

# --- reserva para GitHub Actions (caduca sola a las 3 h por si el PC se apaga) ---
marker=data/pc_run.txt
claim() { echo "$1" > "$marker"; git add "$marker"; git commit -qm "$2" && { git push -q || { git pull --rebase --autostash -q && git push -q; }; }; }
claim "$(TZ=Europe/Madrid date +%F) $(( $(date +%s) + 3*3600 ))" "PC: generando el Short de hoy"

# --- que Windows no se suspenda mientras trabaja (máx. 4 h) ---
powershell.exe -NoProfile -Command '$s=Add-Type -Name P -Namespace W -PassThru -MemberDefinition "[DllImport(\"kernel32.dll\")] public static extern uint SetThreadExecutionState(uint f);"; $s::SetThreadExecutionState(0x80000001) | Out-Null; Start-Sleep -Seconds 14400' >/dev/null 2>&1 &
AWAKE=$!

# --- ComfyUI ---
started=0
if ! curl -sf -m 3 "$URL/system_stats" >/dev/null; then
  if [ ! -f "$COMFY_DIR/comfyui-bot.bat" ] && [ -f "$COMFY_DIR/comfyui-n.bat" ]; then
    sed 's/--auto-launch //' "$COMFY_DIR/comfyui-n.bat" > "$COMFY_DIR/comfyui-bot.bat"
  fi
  if [ -f "$COMFY_DIR/comfyui-bot.bat" ]; then
    echo "Arrancando ComfyUI..."
    (cd /mnt/c && powershell.exe -NoProfile -Command "Start-Process -FilePath '$COMFY_WIN\\comfyui-bot.bat' -WorkingDirectory '$COMFY_WIN' -WindowStyle Minimized") >/dev/null 2>&1
    started=1
    for _ in $(seq 1 120); do curl -sf -m 3 "$URL/system_stats" >/dev/null && break; sleep 5; done
  fi
fi
curl -sf -m 3 "$URL/system_stats" >/dev/null && echo "ComfyUI listo" || echo "AVISO: ComfyUI no responde; se animará solo con Hugging Face"

STATE_GIT_PUSH=1 .venv/bin/python -m src.main run --upload-at "$UPLOAD_AT"
rc=$?

if [ "$started" = 1 ]; then
  echo "Cerrando ComfyUI..."
  powershell.exe -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { \$_.CommandLine -like '*ComfyUI-Zluda*main.py*' } | ForEach-Object { Stop-Process -Id \$_.ProcessId -Force }" >/dev/null 2>&1
fi
kill "$AWAKE" 2>/dev/null
git pull --rebase --autostash -q
git rm -q --cached "$marker" 2>/dev/null; rm -f "$marker"
git commit -qm "PC: fin de la generación" && { git push -q || { git pull --rebase --autostash -q && git push -q; }; }
echo "===== $(date '+%F %T') fin (código $rc) ====="
exit $rc
