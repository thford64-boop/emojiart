"""
Frame renderer: takes a PIL image, applies emoji mosaic, returns a new PIL image.

Speed optimizations vs original:
  1. Vectorized average-color:  numpy reshape over the whole frame — no per-cell crop()
  2. Vectorized color matching: EmojiMapper.map_batch() processes all cells at once
  3. Glyph pre-cache:          each unique emoji is drawn once, then paste()d — no
                               draw.text() overhead per cell per frame
  4. Multiprocessing:          render_frames_batch() uses one worker per CPU core,
                               giving near-linear speedup (e.g. 8x on 8-core)
"""
from __future__ import annotations

import multiprocessing as mp
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .palette import EmojiEntry, EmojiMapper


# ---------------------------------------------------------------------------
# Font loading
# ---------------------------------------------------------------------------

_EMOJI_FONT_CANDIDATES: List[str] = [
    "/System/Library/Fonts/Apple Color Emoji.ttc",
    "C:/Windows/Fonts/seguiemj.ttf",
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/truetype/noto-color-emoji/NotoColorEmoji.ttf",
    "/var/lib/flatpak/runtime/org.gnome.Platform/x86_64/44/active/files/"
    "share/fonts/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/truetype/twemoji/Twemoji.ttf",
]


def _find_emoji_font(size: int) -> Optional[ImageFont.FreeTypeFont]:
    for path in _EMOJI_FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size=size)
        except (IOError, OSError):
            continue
    return None


def _fallback_font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Glyph pre-rendering cache
# ---------------------------------------------------------------------------

def _build_glyph_cache(
    palette: List[EmojiEntry],
    font: ImageFont.ImageFont,
    cell_px: int,
) -> Dict[str, Image.Image]:
    """
    Render each unique emoji to an RGBA PIL image once at startup.
    Frames then use paste() instead of draw.text() — much faster per cell.
    """
    cache: Dict[str, Image.Image] = {}
    for entry in palette:
        emoji = entry.emoji
        if emoji in cache:
            continue
        glyph = Image.new("RGBA", (cell_px, cell_px), (0, 0, 0, 0))
        d = ImageDraw.Draw(glyph)
        cx, cy = cell_px // 2, cell_px // 2
        try:
            d.text((cx, cy), emoji, font=font, anchor="mm", embedded_color=True)
        except (TypeError, AttributeError):
            try:
                d.text((cx, cy), emoji, font=font, anchor="mm")
            except Exception:
                pass
        cache[emoji] = glyph
    return cache


# ---------------------------------------------------------------------------
# Main renderer class
# ---------------------------------------------------------------------------

class EmojiFrameRenderer:
    """
    Converts a PIL image into an emoji-mosaic image.

    Parameters
    ----------
    mapper      EmojiMapper  — emoji color mapper
    grid_cols   int          — number of emoji columns
    grid_rows   int          — number of emoji rows (auto-computed if None)
    cell_px     int          — pixel size of each rendered emoji cell
    """

    def __init__(
        self,
        mapper: EmojiMapper,
        grid_cols: int = 32,
        grid_rows: Optional[int] = None,
        cell_px: int = 32,
    ):
        self.mapper    = mapper
        self.grid_cols = grid_cols
        self.grid_rows = grid_rows
        self.cell_px   = cell_px

        font = _find_emoji_font(cell_px)
        if font is None:
            print(
                "[warn] No color emoji font found. "
                "Install NotoColorEmoji or Twemoji for best results. "
                "Using fallback ASCII rendering.",
                file=sys.stderr,
            )
            font = _fallback_font(cell_px)
        self._font = font

        # Pre-render every palette emoji glyph once
        self._glyphs: Dict[str, Image.Image] = _build_glyph_cache(
            mapper.palette, font, cell_px
        )
        # Ordered emoji list matching palette indices
        self._emoji_list: List[str] = [e.emoji for e in mapper.palette]

    def _compute_grid(self, img_w: int, img_h: int) -> Tuple[int, int]:
        cols = self.grid_cols
        rows = self.grid_rows or max(1, round(cols * img_h / img_w))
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

        cw = max(1, src_w // cols)   # cell width  in source pixels
        ch = max(1, src_h // rows)   # cell height in source pixels
        px = self.cell_px

        # ----------------------------------------------------------------
        # 1. Vectorized average color — whole frame in one numpy op
        #    Reshape (H, W, 3) → (rows, ch, cols, cw, 3) → mean over axes 1,3
        # ----------------------------------------------------------------
        arr = np.asarray(source, dtype=np.float32)  # (H, W, 3)
        h_use = rows * ch
        w_use = cols * cw
        block = arr[:h_use, :w_use, :]              # trim to exact grid
        block = block.reshape(rows, ch, cols, cw, 3)
        avg   = block.mean(axis=(1, 3))             # (rows, cols, 3)
        avg_u8 = avg.astype(np.uint8)               # (rows, cols, 3)

        # ----------------------------------------------------------------
        # 2. Vectorized color matching — all cells at once
        # ----------------------------------------------------------------
        flat_colors  = avg_u8.reshape(-1, 3)              # (N, 3)
        flat_indices = self.mapper.map_batch(flat_colors)  # (N,) int
        index_grid   = flat_indices.reshape(rows, cols)    # (rows, cols)

        # ----------------------------------------------------------------
        # 3. Compose canvas — fill + paste pre-rendered glyphs
        # ----------------------------------------------------------------
        canvas = Image.new("RGB", (cols * px, rows * px), (0, 0, 0))
        draw   = ImageDraw.Draw(canvas)

        for row in range(rows):
            for col in range(cols):
                r = int(avg_u8[row, col, 0])
                g = int(avg_u8[row, col, 1])
                b = int(avg_u8[row, col, 2])
                emoji = self._emoji_list[index_grid[row, col]]

                cx = col * px
                cy = row * px

                # Background fill (average color makes art look richer)
                draw.rectangle([cx, cy, cx + px - 1, cy + px - 1], fill=(r, g, b))

                # Paste pre-rendered glyph using its alpha as mask
                glyph = self._glyphs.get(emoji)
                if glyph is not None:
                    canvas.paste(glyph, (cx, cy), mask=glyph)

        return canvas

    def render_path(self, source_path: Path, output_path: Path) -> None:
        img = Image.open(source_path)
        out = self.render(img)
        out.save(str(output_path), format="PNG", optimize=False)


# ---------------------------------------------------------------------------
# Multiprocessing worker (module-level for pickling on all platforms)
# ---------------------------------------------------------------------------

# Each worker process stores its own renderer here after _worker_init() runs
_WORKER_RENDERER: Optional[EmojiFrameRenderer] = None


def _worker_init(palette_data: list, grid_cols: int, grid_rows: Optional[int], cell_px: int) -> None:
    """Pool initializer: build a renderer once per worker process."""
    global _WORKER_RENDERER
    from .palette import EmojiEntry, EmojiMapper  # local import avoids re-import overhead
    palette = [EmojiEntry(d[0], d[1], tuple(d[2])) for d in palette_data]
    mapper = EmojiMapper(palette)
    _WORKER_RENDERER = EmojiFrameRenderer(
        mapper=mapper,
        grid_cols=grid_cols,
        grid_rows=grid_rows,
        cell_px=cell_px,
    )


def _worker_render(task: Tuple[str, str]) -> str:
    """Render one frame file. Called inside a worker process."""
    in_path, out_path = task
    assert _WORKER_RENDERER is not None
    _WORKER_RENDERER.render_path(Path(in_path), Path(out_path))
    return out_path


# ---------------------------------------------------------------------------
# Batch renderer — parallel across all CPU cores
# ---------------------------------------------------------------------------

def render_frames_batch(
    frame_paths: List[Path],
    output_dir: Path,
    renderer: EmojiFrameRenderer,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> List[Path]:
    """
    Render all frames in parallel using one worker per CPU core.

    Returns list of output paths in the same order as frame_paths.
    progress_cb(done, total) is called after each completed frame.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    total = len(frame_paths)
    if total == 0:
        return []

    # Serialize renderer config into plain Python types for pickling
    palette_data = [(e.emoji, e.name, list(e.rgb)) for e in renderer.mapper.palette]
    tasks = [(str(fp), str(output_dir / fp.name)) for fp in frame_paths]

    # Use all available cores (cap at frame count so we don't spin up empty workers)
    n_workers = min(mp.cpu_count(), total)

    out_paths: List[Path] = []

    # 'spawn' context works on Windows + macOS + Linux uniformly
    ctx = mp.get_context("spawn")
    with ctx.Pool(
        processes=n_workers,
        initializer=_worker_init,
        initargs=(palette_data, renderer.grid_cols, renderer.grid_rows, renderer.cell_px),
    ) as pool:
        for i, result in enumerate(
            pool.imap_unordered(_worker_render, tasks, chunksize=max(1, total // (n_workers * 4)))
        ):
            out_paths.append(Path(result))
            if progress_cb:
                progress_cb(i + 1, total)

    # imap_unordered returns in completion order; sort by filename to restore sequence
    return sorted(out_paths, key=lambda p: p.name)
