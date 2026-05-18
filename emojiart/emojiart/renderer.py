"""
Frame renderer: takes a PIL image, applies emoji mosaic, returns a new PIL image.

Each "cell" (pixel block) is replaced by its closest emoji, rendered at a fixed
cell size using a bundled/system emoji font. The output is a pixel image that
FFmpeg can encode as video.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from .palette import EmojiMapper


# ---------------------------------------------------------------------------
# Font loading
# ---------------------------------------------------------------------------

# Common emoji font paths per platform
_EMOJI_FONT_CANDIDATES: List[str] = [
    # macOS
    "/System/Library/Fonts/Apple Color Emoji.ttc",
    # Windows
    "C:/Windows/Fonts/seguiemj.ttf",
    # Linux (Noto)
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/truetype/noto-color-emoji/NotoColorEmoji.ttf",
    # Flatpak / snap installs
    "/var/lib/flatpak/runtime/org.gnome.Platform/x86_64/44/active/files/"
    "share/fonts/noto/NotoColorEmoji.ttf",
    # Joypixels / Twemoji (user-installed)
    "/usr/share/fonts/truetype/twemoji/Twemoji.ttf",
]


def _find_emoji_font(size: int) -> Optional[ImageFont.FreeTypeFont]:
    """Try to load a color emoji font. Returns None if none found."""
    for path in _EMOJI_FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size=size)
        except (IOError, OSError):
            continue
    return None


def _fallback_font(size: int) -> ImageFont.ImageFont:
    """Return Pillow's built-in bitmap font as a last resort."""
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Cell rendering helpers
# ---------------------------------------------------------------------------

def _avg_color(img: Image.Image, x: int, y: int, cw: int, ch: int) -> Tuple[int, int, int]:
    """Compute the average RGB of a rectangular region."""
    region = img.crop((x, y, x + cw, y + ch))
    if region.mode != "RGB":
        region = region.convert("RGB")
    import numpy as np
    arr = np.array(region)
    if arr.size == 0:
        return (128, 128, 128)
    mean = arr.mean(axis=(0, 1))
    return (int(mean[0]), int(mean[1]), int(mean[2]))


# ---------------------------------------------------------------------------
# Main renderer class
# ---------------------------------------------------------------------------

class EmojiFrameRenderer:
    """
    Converts a PIL image into an emoji-mosaic image.

    Parameters
    ----------
    mapper      : EmojiMapper  — emoji color mapper
    grid_cols   : int          — number of emoji columns
    grid_rows   : int          — number of emoji rows (auto if None)
    cell_px     : int          — pixel size of each rendered emoji cell
    """

    def __init__(
        self,
        mapper: EmojiMapper,
        grid_cols: int = 32,
        grid_rows: Optional[int] = None,
        cell_px: int = 32,
    ):
        self.mapper = mapper
        self.grid_cols = grid_cols
        self.grid_rows = grid_rows  # None = computed per-frame from aspect ratio
        self.cell_px = cell_px

        # Try to load emoji font at cell size
        self._font = _find_emoji_font(cell_px)
        if self._font is None:
            print(
                "[warn] No color emoji font found. "
                "Install NotoColorEmoji or Twemoji for best results. "
                "Using fallback ASCII rendering.",
                file=sys.stderr,
            )
            self._font = _fallback_font(cell_px)

        self._font_loaded = True

    def _compute_grid(self, img_w: int, img_h: int) -> Tuple[int, int]:
        cols = self.grid_cols
        if self.grid_rows:
            rows = self.grid_rows
        else:
            # Preserve aspect ratio
            rows = max(1, round(cols * img_h / img_w))
        return cols, rows

    def render(self, source: Image.Image) -> Image.Image:
        """
        Convert source PIL image → emoji mosaic PIL image.
        Output size = (grid_cols * cell_px, grid_rows * cell_px).
        """
        if source.mode != "RGB":
            source = source.convert("RGB")

        src_w, src_h = source.size
        cols, rows = self._compute_grid(src_w, src_h)

        # Cell size in SOURCE pixels
        cw = max(1, src_w // cols)
        ch = max(1, src_h // rows)

        out_w = cols * self.cell_px
        out_h = rows * self.cell_px

        canvas = Image.new("RGB", (out_w, out_h), (0, 0, 0))
        draw = ImageDraw.Draw(canvas)

        for row in range(rows):
            for col in range(cols):
                sx = col * cw
                sy = row * ch
                r, g, b = _avg_color(source, sx, sy, cw, ch)
                emoji = self.mapper.map(r, g, b)

                # Background fill (average color) makes art look richer
                cx = col * self.cell_px
                cy = row * self.cell_px
                draw.rectangle(
                    [cx, cy, cx + self.cell_px - 1, cy + self.cell_px - 1],
                    fill=(r, g, b),
                )

                # Render emoji glyph centered in cell
                try:
                    draw.text(
                        (cx + self.cell_px // 2, cy + self.cell_px // 2),
                        emoji,
                        font=self._font,
                        anchor="mm",
                        embedded_color=True,   # color emoji support
                    )
                except (TypeError, AttributeError):
                    # Older Pillow or font doesn't support embedded_color
                    try:
                        draw.text(
                            (cx + self.cell_px // 2, cy + self.cell_px // 2),
                            emoji,
                            font=self._font,
                            anchor="mm",
                        )
                    except Exception:
                        # Absolute fallback: just show a colored square
                        pass

        return canvas

    def render_path(self, source_path: Path, output_path: Path) -> None:
        """Render a single frame file in-place."""
        img = Image.open(source_path)
        out = self.render(img)
        out.save(str(output_path), format="PNG", optimize=False)


# ---------------------------------------------------------------------------
# Batch renderer (processes a sorted list of frame paths)
# ---------------------------------------------------------------------------

def render_frames_batch(
    frame_paths: List[Path],
    output_dir: Path,
    renderer: EmojiFrameRenderer,
    progress_cb=None,
) -> List[Path]:
    """
    Render all frames from frame_paths into output_dir.
    Returns list of output paths (same order / filenames as inputs).
    progress_cb(done, total) called after each frame if provided.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    out_paths = []
    total = len(frame_paths)

    for i, fp in enumerate(frame_paths):
        out_fp = output_dir / fp.name
        renderer.render_path(fp, out_fp)
        out_paths.append(out_fp)
        if progress_cb:
            progress_cb(i + 1, total)

    return out_paths
