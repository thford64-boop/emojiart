"""
Emoji color mapping engine.
Maps RGB pixel blocks to the closest emoji based on perceptual color distance.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np


@dataclass
class EmojiEntry:
    emoji: str
    name: str
    rgb: Tuple[int, int, int]
    _image_cache: Optional[object] = field(default=None, repr=False, compare=False)


# ---------------------------------------------------------------------------
# Default palettes
# ---------------------------------------------------------------------------

STANDARD_PALETTE: List[dict] = [
    {"emoji": "🟥", "name": "red",           "rgb": [221,  46,  68]},
    {"emoji": "🟧", "name": "orange",         "rgb": [244, 144,  12]},
    {"emoji": "🟨", "name": "yellow",         "rgb": [253, 203,  88]},
    {"emoji": "🟩", "name": "green",          "rgb": [ 59, 165,  92]},
    {"emoji": "🟦", "name": "blue",           "rgb": [ 54, 124, 184]},
    {"emoji": "🟪", "name": "purple",         "rgb": [130,  72, 175]},
    {"emoji": "🟫", "name": "brown",          "rgb": [193, 105,  79]},
    {"emoji": "⬛", "name": "black",          "rgb": [ 23,  23,  23]},
    {"emoji": "⬜", "name": "white",          "rgb": [230, 230, 230]},
    {"emoji": "🔴", "name": "red-circle",     "rgb": [221,  46,  68]},
    {"emoji": "🟠", "name": "orange-circle",  "rgb": [228, 126,  23]},
    {"emoji": "🟡", "name": "yellow-circle",  "rgb": [253, 218,  36]},
    {"emoji": "🟢", "name": "green-circle",   "rgb": [ 87, 170,  99]},
    {"emoji": "🔵", "name": "blue-circle",    "rgb": [ 85, 137, 197]},
    {"emoji": "🟣", "name": "purple-circle",  "rgb": [149,  83, 192]},
    {"emoji": "🔶", "name": "orange-diamond", "rgb": [251, 160,  26]},
    {"emoji": "🔷", "name": "blue-diamond",   "rgb": [ 64, 152, 229]},
    {"emoji": "🔸", "name": "sm-orange-diamond","rgb":[251, 160, 26]},
    {"emoji": "🔹", "name": "sm-blue-diamond","rgb": [ 64, 152, 229]},
    {"emoji": "💚", "name": "green-heart",    "rgb": [ 61, 153,  83]},
    {"emoji": "💙", "name": "blue-heart",     "rgb": [ 85, 137, 197]},
    {"emoji": "💜", "name": "purple-heart",   "rgb": [149,  83, 192]},
    {"emoji": "🖤", "name": "black-heart",    "rgb": [ 23,  23,  23]},
    {"emoji": "🤍", "name": "white-heart",    "rgb": [240, 240, 240]},
    {"emoji": "🤎", "name": "brown-heart",    "rgb": [167,  87,  57]},
    {"emoji": "❤️", "name": "red-heart",     "rgb": [221,  46,  68]},
]

HQ_PALETTE_EXTRA: List[dict] = [
    {"emoji": "🌑", "name": "new-moon",       "rgb": [ 17,  17,  17]},
    {"emoji": "🌕", "name": "full-moon",      "rgb": [245, 222, 100]},
    {"emoji": "🌊", "name": "wave",           "rgb": [ 28, 107, 186]},
    {"emoji": "🔥", "name": "fire",           "rgb": [220,  80,   0]},
    {"emoji": "❄️", "name": "snowflake",      "rgb": [176, 221, 253]},
    {"emoji": "🌿", "name": "herb",           "rgb": [ 68, 148,  74]},
    {"emoji": "🌸", "name": "cherry-blossom", "rgb": [255, 183, 197]},
    {"emoji": "🍋", "name": "lemon",          "rgb": [255, 214,  51]},
    {"emoji": "🍇", "name": "grapes",         "rgb": [138,  43, 226]},
    {"emoji": "🌹", "name": "rose",           "rgb": [196,  30,  58]},
    {"emoji": "🍊", "name": "orange-fruit",   "rgb": [255, 140,   0]},
    {"emoji": "🫐", "name": "blueberry",      "rgb": [ 73,  80, 173]},
    {"emoji": "🥦", "name": "broccoli",       "rgb": [ 86, 130,  89]},
    {"emoji": "🌺", "name": "hibiscus",       "rgb": [221,  46,  68]},
    {"emoji": "🌻", "name": "sunflower",      "rgb": [253, 203,  88]},
    {"emoji": "🩵", "name": "light-blue-heart","rgb": [ 92, 196, 255]},
    {"emoji": "🩶", "name": "gray-heart",     "rgb": [150, 150, 150]},
    {"emoji": "🩷", "name": "pink-heart",     "rgb": [255, 131, 166]},
    {"emoji": "🧡", "name": "orange-heart",   "rgb": [255, 130,   0]},
    {"emoji": "💛", "name": "yellow-heart",   "rgb": [253, 218,  36]},
    {"emoji": "💗", "name": "pink-heart2",    "rgb": [255, 170, 204]},
]

FACE_PALETTE: List[dict] = [
    {"emoji": "😀", "name": "grinning",  "rgb": [253, 218,  36]},
    {"emoji": "😐", "name": "neutral",   "rgb": [253, 218,  36]},
    {"emoji": "😢", "name": "crying",    "rgb": [253, 218,  36]},
    {"emoji": "😡", "name": "angry",     "rgb": [221,  46,  68]},
    {"emoji": "🥰", "name": "love",      "rgb": [253, 180, 180]},
]


def _load_palette(entries: List[dict]) -> List[EmojiEntry]:
    return [EmojiEntry(e["emoji"], e["name"], tuple(e["rgb"])) for e in entries]


def load_palette(
    mode: str = "standard",
    custom_path: Optional[Path] = None,
    include_faces: bool = False,
) -> List[EmojiEntry]:
    if custom_path:
        raw = json.loads(custom_path.read_text(encoding="utf-8"))
        return _load_palette(raw)
    if mode == "hq":
        entries = STANDARD_PALETTE + HQ_PALETTE_EXTRA
        if include_faces:
            entries += FACE_PALETTE
        return _load_palette(entries)
    entries = STANDARD_PALETTE[:]
    if include_faces:
        entries += FACE_PALETTE
    return _load_palette(entries)


# ---------------------------------------------------------------------------
# Vectorized color conversion & matching (numpy)
# ---------------------------------------------------------------------------

def _rgb_to_lab_vectorized(rgb: np.ndarray) -> np.ndarray:
    """
    Convert (N, 3) uint8 RGB → (N, 3) float64 CIE L*a*b*.
    Fully vectorized — no Python loops.
    """
    c = rgb.astype(np.float64) / 255.0
    # sRGB linearization
    linear = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)

    r, g, b = linear[:, 0], linear[:, 1], linear[:, 2]

    # sRGB → XYZ (D65)
    x = r * 0.4124564 + g * 0.3575761 + b * 0.1804375
    y = r * 0.2126729 + g * 0.7151522 + b * 0.0721750
    z = r * 0.0193339 + g * 0.1191920 + b * 0.9503041

    # Normalize by D65 white point
    x /= 0.95047
    y /= 1.00000
    z /= 1.08883

    # XYZ → Lab (f function vectorized)
    def _f(t: np.ndarray) -> np.ndarray:
        return np.where(t > 0.008856, np.cbrt(t), 7.787 * t + 16.0 / 116.0)

    fx, fy, fz = _f(x), _f(y), _f(z)
    L   = 116.0 * fy - 16.0
    a   = 500.0 * (fx - fy)
    b_v = 200.0 * (fy - fz)

    return np.stack([L, a, b_v], axis=1)


class EmojiMapper:
    """Maps (r, g, b) tuples or batches of colors to the best-matching emoji."""

    def __init__(self, palette: List[EmojiEntry]):
        self.palette = palette
        palette_rgb = np.array([e.rgb for e in palette], dtype=np.uint8)
        # Pre-compute Lab for all palette entries (vectorized)
        self._palette_lab: np.ndarray = _rgb_to_lab_vectorized(palette_rgb)
        # Scalar lookup cache: quantized_rgb_tuple → emoji str
        self._cache: Dict[Tuple[int, int, int], str] = {}

    def map(self, r: int, g: int, b: int) -> str:
        """Single-color lookup (cached)."""
        qr, qg, qb = (r >> 3) << 3, (g >> 3) << 3, (b >> 3) << 3
        key = (qr, qg, qb)
        if key in self._cache:
            return self._cache[key]
        lab = _rgb_to_lab_vectorized(np.array([[qr, qg, qb]], dtype=np.uint8))
        diffs = lab - self._palette_lab          # (P, 3)
        dist2 = (diffs ** 2).sum(axis=1)
        best = int(dist2.argmin())
        result = self.palette[best].emoji
        self._cache[key] = result
        return result

    def map_batch(self, colors: np.ndarray) -> np.ndarray:
        """
        Map (N, 3) uint8 RGB array → (N,) int array of palette indices.
        Fully vectorized — processes all cells of a frame in one shot.
        """
        # Quantize to nearest 8 (same cache logic, reduces unique colors)
        q = (colors.astype(np.int32) >> 3) << 3
        q = q.clip(0, 255).astype(np.uint8)

        # Find unique quantized colors and process them once each
        unique_rgb, inverse = np.unique(q.reshape(-1, 3), axis=0, return_inverse=True)
        if len(unique_rgb) == 0:
            return np.zeros(len(colors), dtype=np.int32)

        lab_unique = _rgb_to_lab_vectorized(unique_rgb)           # (U, 3)
        # Distance: (U, P) — broadcast subtraction
        diff = lab_unique[:, np.newaxis, :] - self._palette_lab[np.newaxis, :, :]
        dist2 = (diff ** 2).sum(axis=2)                           # (U, P)
        best_indices_unique = dist2.argmin(axis=1)                # (U,)

        # Expand back to original (N,) shape via inverse mapping
        return best_indices_unique[inverse].reshape(colors.shape[:-1])

    def cache_size(self) -> int:
        return len(self._cache)
