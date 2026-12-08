"""Estado persistente en JSON (data/state.json).

Guarda todas las historias, sus capítulos (texto, resumen, escenas, metadatos)
y el id del vídeo subido. Es la "memoria" del sistema entre ejecuciones.
En GitHub Actions se hace commit+push de este archivo tras cada paso crítico.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path

from .config import DATA_DIR, ROOT

log = logging.getLogger("state")
STATE_PATH = DATA_DIR / "state.json"


class State:
    def __init__(self, path: Path = STATE_PATH):
        self.path = path
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))
        else:
            self.data = {"version": 1, "stories": []}

    # ---------- acceso ----------
    @property
    def stories(self) -> list[dict]:
        return self.data["stories"]

    @property
    def current(self) -> dict | None:
        return self.stories[-1] if self.stories else None

    def past_titles(self, n: int = 30) -> list[str]:
        return [s["title"] for s in self.stories[-n:]]

    # ---------- guardado ----------
    def save(self, commit_message: str | None = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
        # Solo el estado real se guarda en el repo; el de pruebas (state_test.json) es local.
        if commit_message and os.getenv("STATE_GIT_PUSH") == "1" and self.path == STATE_PATH:
            git_push_state(self.path, commit_message)


def git_push_state(path: Path, message: str, attempts: int = 4) -> None:
    """Commit + push del estado (solo en GitHub Actions). Evita subir dos veces el mismo vídeo."""
    rel = str(path.relative_to(ROOT))

    def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=ROOT, check=check, capture_output=True, text=True)

    git("add", rel)
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        return
    git("commit", "-m", message)
    for i in range(attempts):
        if git("push", check=False).returncode == 0:
            log.info("Estado guardado en el repositorio: %s", message)
            return
        git("pull", "--rebase", "-X", "theirs", check=False)
    log.error("No se pudo hacer push del estado tras %d intentos", attempts)
