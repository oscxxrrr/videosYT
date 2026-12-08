"""Efectos de movimiento gratuitos (CPU, sin IA) para dar vida a cada escena.

- Partículas: brasas, nieve, chispas mágicas, polvo en suspensión, lluvia.
- Niebla que se desplaza lentamente.
- Parpadeo de luz (fuego, magia, tormenta).
- Temblor de cámara en escenas de acción.
- "Respiración" de los personajes (se aplica en render.SceneAnimator usando la profundidad).

Todo es determinista en función del tiempo (t en segundos), así que el fundido entre
escenas y los reintentos producen exactamente los mismos fotogramas.
Los efectos de cada escena se eligen a partir de su prompt de imagen (palabras clave).
"""
from __future__ import annotations

import random
import re

import cv2
import numpy as np

# Palabras clave (en el prompt en inglés) → efecto
KEYWORDS = {
    "embers": r"\bfire\b|flames|burning|lava|embers|forge|volcan|torch|blaz|inferno|explosion|molten",
    "snow": r"snowfall|snowing|falling snow|snowy|snowstorm|blizzard|winter landscape|glacier",
    "rain": r"\brain\b|raining|rainstorm|downpour|thunderstorm",
    "sparkles": r"magic|spell|glowing|crystal|rune|aurora|\borb\b|enchant|portal|fairy|sparkl|celestial|stardust",
    "fog": r"\bfog|mist\b|misty|haze|smoke|swamp|cave",
    "flicker": r"fire|flame|torch|candle|lava|lightning|storm|magic|glow|forge|explosion",
    "shake": r"battle|fight|attack|explo|collaps|crash|roar|charg|earthquake|chase|running|rumbl|strike|"
             r"clash|falling|eruption|storm|dragon|monster|scream",
}

# Colores BGR por tipo de partícula
PALETTES = {
    "embers": [(40, 120, 255), (30, 160, 255), (60, 200, 255)],
    "snow": [(255, 255, 255), (250, 240, 230)],
    "sparkles": [(120, 230, 255), (255, 220, 140), (255, 160, 220), (200, 255, 255)],
    "dust": [(170, 210, 240), (200, 225, 245)],
    "rain": [(235, 225, 215)],
}


def _sprite(radius: int, color: tuple[int, int, int], streak: float = 1.0) -> np.ndarray:
    """Mancha luminosa con caída gaussiana (para sumar a la imagen)."""
    h = int(radius * 3 * streak) | 1
    w = int(radius * 3) | 1
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cy, cx = h / 2, w / 2
    g = np.exp(-(((xx - cx) / radius) ** 2 + ((yy - cy) / (radius * streak)) ** 2) * 1.6)
    return (g[..., None] * np.array(color, np.float32)[None, None, :])


class Particles:
    def __init__(self, kind: str, W: int, H: int, rng: random.Random):
        self.kind, self.W, self.H = kind, W, H
        n = {"embers": 80, "snow": 120, "sparkles": 65, "dust": 50, "rain": 140}[kind]
        r = np.random.default_rng(rng.randint(0, 2**31))
        self.x0 = r.uniform(0, W, n)
        self.y0 = r.uniform(0, H, n)
        self.phase = r.uniform(0, 2 * np.pi, n)
        self.depth = r.uniform(0.35, 1.0, n)  # más cerca = más grande, más rápido, más brillante
        if kind == "embers":
            self.vx, self.vy = r.uniform(-25, 25, n), -r.uniform(60, 170, n) * self.depth
            sizes, self.wobble = (3, 5, 7, 11), 22
        elif kind == "snow":
            self.vx, self.vy = r.uniform(-20, 30, n), r.uniform(40, 120, n) * self.depth
            sizes, self.wobble = (3, 5, 8, 11), 28
        elif kind == "sparkles":
            self.vx, self.vy = r.uniform(-12, 12, n), -r.uniform(8, 35, n)
            sizes, self.wobble = (4, 6, 9, 13), 16
        elif kind == "rain":
            self.vx, self.vy = np.full(n, -120.0), r.uniform(1300, 1900, n) * self.depth
            sizes, self.wobble = (1, 2), 0
        else:  # dust
            self.vx, self.vy = r.uniform(-10, 10, n), r.uniform(-12, 12, n)
            sizes, self.wobble = (3, 5, 7), 12
        self.size_idx = np.minimum(len(sizes) - 1, (self.depth * len(sizes)).astype(int))
        colors = PALETTES[kind]
        self.color_idx = r.integers(0, len(colors), n)
        streak = 7.0 if kind == "rain" else 1.0
        self.sprites = {(si, ci): _sprite(sizes[si], colors[ci], streak)
                        for si in range(len(sizes)) for ci in range(len(colors))}
        self.base_alpha = {"embers": 1.0, "snow": 0.85, "sparkles": 1.0, "dust": 0.5, "rain": 0.32}[kind]

    def draw(self, frame: np.ndarray, t: float, strength: float) -> None:
        if strength <= 0.01:
            return
        W, H = self.W, self.H
        x = (self.x0 + self.vx * t + self.wobble * np.sin(t * 1.3 + self.phase)) % (W + 40) - 20
        y = (self.y0 + self.vy * t) % (H + 40) - 20
        if self.kind in ("sparkles", "embers"):
            tw = 0.55 + 0.45 * np.sin(t * (3.0 if self.kind == "sparkles" else 7.0) + self.phase * 3)
        else:
            tw = np.ones_like(x)
        alpha = self.base_alpha * strength * tw * (0.5 + 0.5 * self.depth)
        for i in range(len(x)):
            spr = self.sprites[(int(self.size_idx[i]), int(self.color_idx[i]))]
            h, w = spr.shape[:2]
            x0, y0 = int(x[i]) - w // 2, int(y[i]) - h // 2
            xa, ya, xb, yb = max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h)
            if xa >= xb or ya >= yb:
                continue
            roi = frame[ya:yb, xa:xb]
            add = spr[ya - y0:yb - y0, xa - x0:xb - x0] * alpha[i]
            np.minimum(roi + add, 255, out=add)
            roi[:] = add.astype(np.uint8)


class Fog:
    """Textura de niebla suave que se desplaza (se genera una vez por escena)."""

    def __init__(self, W: int, H: int, rng: random.Random):
        r = np.random.default_rng(rng.randint(0, 2**31))
        self.W, self.H = W, H
        self.small = (W // 4, H // 4)
        tw, th = self.small[0] * 2, self.small[1]
        tex = np.zeros((th, tw), np.float32)
        for cells, amp in ((4, 1.0), (9, 0.5), (19, 0.25)):
            g = r.random((max(2, cells * th // tw + 1), cells * 2)).astype(np.float32)
            g[:, -1] = g[:, 0]  # para que el desplazamiento horizontal sea continuo
            tex += amp * cv2.resize(g, (tw, th), interpolation=cv2.INTER_CUBIC)
        tex = cv2.GaussianBlur(tex, (0, 0), 6)
        tex = (tex - tex.min()) / max(1e-6, tex.max() - tex.min())
        # más niebla abajo (suelo) que arriba
        grad = np.linspace(0.55, 1.0, th, dtype=np.float32)[:, None]
        self.tex = np.clip((tex - 0.35) * 1.6, 0, 1) * grad
        self.speed = r.uniform(6, 14)  # px/s en la textura pequeña
        self.color = np.array([225, 215, 205], np.float32)
        self._color_img = None

    def draw(self, frame: np.ndarray, t: float, strength: float) -> None:
        if strength <= 0.01:
            return
        tw = self.tex.shape[1]
        off = int(t * self.speed) % (tw // 2)
        crop = self.tex[:, off:off + self.small[0]]
        if crop.shape[1] < self.small[0]:
            crop = np.concatenate([crop, self.tex[:, :self.small[0] - crop.shape[1]]], axis=1)
        small = (crop * (0.45 * strength * 255)).astype(np.uint8)
        mask = cv2.cvtColor(cv2.resize(small, (self.W, self.H), interpolation=cv2.INTER_LINEAR), cv2.COLOR_GRAY2BGR)
        if self._color_img is None:
            self._color_img = np.empty_like(frame)
            self._color_img[:] = self.color.astype(np.uint8)
        # frame += (color - frame) * mask  (solo aclara: la niebla nunca oscurece)
        lift = cv2.multiply(cv2.subtract(self._color_img, frame), mask, scale=1 / 255)
        cv2.add(frame, lift, dst=frame)


class SceneFX:
    """Elige y aplica los efectos de una escena según su prompt."""

    def __init__(self, prompt: str, W: int, H: int, rng: random.Random, cfg: dict, choice: dict | None = None):
        """choice: efectos elegidos por el director de arte (LLM): {"particles", "fog", "action", "light"}.
        Si no hay, se deducen del prompt con palabras clave."""
        self.cfg = cfg
        p = (prompt or "").lower()
        has = {k: bool(re.search(rx, p)) for k, rx in KEYWORDS.items()}
        on = cfg.get("enabled", True)
        kind = None
        if choice:
            kind = str(choice.get("particles", "")).lower()
            kind = kind if kind in PALETTES else "dust"
            has["fog"] = bool(choice.get("fog"))
            has["shake"] = bool(choice.get("action"))
            has["flicker"] = bool(choice.get("light"))
        for k in ("rain", "snow", "embers", "sparkles"):
            if kind is None and has[k]:
                kind = k
        if kind is None:
            kind = "dust"  # polvo flotando en el aire: siempre da sensación de vida
        self.particles = Particles(kind, W, H, rng) if on and cfg.get("particles", True) else None
        self.fog = Fog(W, H, rng) if on and cfg.get("fog", True) and has["fog"] else None
        self.flicker = on and cfg.get("flicker", True) and has["flicker"]
        self.shake = on and cfg.get("shake", True) and has["shake"]
        self.breathing = on and cfg.get("breathing", True)
        self.phase = rng.uniform(0, 100)
        self.names = [kind] + [n for n, v in (("niebla", self.fog), ("luz", self.flicker),
                                               ("temblor", self.shake)) if v]

    # --- usados por SceneAnimator ---
    def shake_offset(self, t: float) -> tuple[float, float]:
        if not self.shake:
            return 0.0, 0.0
        a = self.cfg.get("shake_px", 7.0)
        t = t + self.phase
        burst = 0.6 + 0.4 * max(0.0, np.sin(t * 0.9))  # golpes de más intensidad de vez en cuando
        dx = a * burst * (np.sin(t * 17.0) * 0.6 + np.sin(t * 29.3 + 1.7) * 0.4)
        dy = a * burst * (np.sin(t * 19.1 + 0.4) * 0.6 + np.sin(t * 31.7 + 2.9) * 0.4)
        return float(dx), float(dy)

    def breath(self, t: float) -> float:
        if not self.breathing:
            return 0.0
        return self.cfg.get("breathing_amount", 0.012) * float(np.sin((t + self.phase) * 2 * np.pi / 3.4))

    # --- aplicado sobre el fotograma ya montado ---
    def apply(self, frame: np.ndarray, t: float) -> np.ndarray:
        tt = t + self.phase
        if self.fog is not None:
            self.fog.draw(frame, tt, 1.0)
        if self.flicker:
            k = 1.0 + 0.045 * (np.sin(tt * 9.1) * 0.5 + np.sin(tt * 23.7 + 1.3) * 0.3 + np.sin(tt * 3.3) * 0.2)
            frame = cv2.convertScaleAbs(frame, alpha=float(k))
        if self.particles is not None:
            self.particles.draw(frame, tt, 1.0)
        return frame
