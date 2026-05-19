"""
EmojiArt CLI entry point.

Usage:
    emojiart input.mp4
    emojiart input.mp4 output.mp4
    emojiart input.gif output.mp4 --resolution 16 --mode hq --speed 1.5
    emojiart input.mp4 --preview --no-audio --palette custom.json
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import time
from pathlib import Path

from .ffmpeg_utils import (
    extract_frames,
    find_ffmpeg,
    probe_video,
    rebuild_video,
    save_preview_image,
)
from .palette import load_palette, EmojiMapper
from .renderer import EmojiFrameRenderer, render_frames_batch

try:
    from importlib.metadata import version as _pkg_version
    __version__ = _pkg_version("emosaic")
except Exception:
    __version__ = "0.0.0.dev0"


# ---------------------------------------------------------------------------
# Progress bar (no external deps)
# ---------------------------------------------------------------------------

def _progress(done: int, total: int, width: int = 40) -> None:
    pct = done / total if total else 1
    filled = int(width * pct)
    bar = "█" * filled + "░" * (width - filled)
    sys.stdout.write(f"\r  [{bar}] {done}/{total}")
    sys.stdout.flush()
    if done == total:
        print()


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    # Reflect the actual command name (emojiart, emosaic, python -m emojiart…)
    cmd = Path(sys.argv[0]).stem if sys.argv else "emojiart"

    p = argparse.ArgumentParser(
        prog=cmd,
        description="Convert GIF/MP4 video to emoji mosaic art video.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"""\
Examples:
  {cmd} input.mp4
  {cmd} input.gif output.mp4 --resolution 32
  {cmd} input.mp4 output.mp4 --mode hq --speed 0.5
  {cmd} input.mp4 --preview
  {cmd} input.mp4 output.mp4 --palette custom.json --no-audio
""",
    )

    p.add_argument("input", type=str, help="Input video file (MP4 or GIF).")
    p.add_argument(
        "output",
        type=str,
        nargs="?",
        default=None,
        help="Output MP4 file. Defaults to 'emojioutput.mp4'.",
    )

    # Version
    p.add_argument(
        "--version", "-V",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    # Quality / grid
    p.add_argument(
        "--resolution", "-r",
        type=int,
        default=32,
        metavar="N",
        help="Emoji grid columns (default: 32). More = finer detail, slower.",
    )
    p.add_argument(
        "--cell-size", "-c",
        type=int,
        default=None,
        metavar="PX",
        help="Rendered pixel size per emoji cell (default: auto from resolution).",
    )
    p.add_argument(
        "--mode", "-m",
        choices=["standard", "fast", "hq"],
        default="standard",
        help=(
            "Palette/quality mode: "
            "'fast' (small grid + minimal palette), "
            "'standard' (default), "
            "'hq' (large palette, finer grid)."
        ),
    )

    # Palette
    p.add_argument(
        "--palette",
        type=str,
        default=None,
        metavar="FILE",
        help="Path to custom emoji palette JSON file.",
    )
    p.add_argument(
        "--faces",
        action="store_true",
        default=False,
        help="Include face emojis (😀 😡 😢) in palette.",
    )

    # Audio
    p.add_argument(
        "--no-audio",
        action="store_true",
        default=False,
        help="Strip audio from output (default: preserve if present).",
    )

    # Speed
    p.add_argument(
        "--speed",
        type=float,
        default=1.0,
        metavar="X",
        help="Playback speed multiplier (e.g. 0.5 = half speed, 2.0 = double).",
    )

    # Preview
    p.add_argument(
        "--preview",
        action="store_true",
        default=False,
        help="Render only the first frame and save as a PNG preview.",
    )

    # CRF
    p.add_argument(
        "--crf",
        type=int,
        default=18,
        metavar="N",
        help="H.264 CRF quality (0=lossless, 51=worst, default: 18).",
    )

    # Keep temp
    p.add_argument(
        "--keep-temp",
        action="store_true",
        default=False,
        help="Keep temporary frame directories (useful for debugging).",
    )

    return p


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    # ------------------------------------------------------------------
    # Validate input
    # ------------------------------------------------------------------
    input_path = Path(args.input)
    if not input_path.exists():
        print(f"[error] Input file not found: {input_path}", file=sys.stderr)
        return 1

    suffix = input_path.suffix.lower()
    if suffix not in (".mp4", ".gif", ".mov", ".mkv", ".webm", ".avi"):
        print(
            f"[warn] Unusual extension '{suffix}'. Proceeding anyway.",
            file=sys.stderr,
        )

    output_path = Path(args.output) if args.output else Path("emojioutput.mp4")

    # ------------------------------------------------------------------
    # Locate FFmpeg
    # ------------------------------------------------------------------
    print("🎨 EmojiArt — emoji mosaic video converter")
    print("─" * 50)
    try:
        ffmpeg, ffprobe = find_ffmpeg()
        print(f"✔ FFmpeg:  {ffmpeg}")
        print(f"✔ ffprobe: {ffprobe}")
    except RuntimeError as e:
        print(f"[error] {e}", file=sys.stderr)
        return 1

    # ------------------------------------------------------------------
    # Probe video
    # ------------------------------------------------------------------
    print(f"\n📂 Input : {input_path}")
    try:
        meta = probe_video(input_path, ffprobe)
    except RuntimeError as e:
        print(f"[error] {e}", file=sys.stderr)
        return 1

    fps = meta["fps"]
    src_w, src_h = meta["width"], meta["height"]
    duration = meta["duration"]
    has_audio = meta["has_audio"]

    print(f"   Size    : {src_w}×{src_h}")
    print(f"   FPS     : {fps:.3f}")
    print(f"   Duration: {duration:.2f}s")
    print(f"   Audio   : {'yes' if has_audio else 'no'}")
    print(f"   Codec   : {meta['video_codec']}")

    # ------------------------------------------------------------------
    # Mode presets
    # ------------------------------------------------------------------
    resolution = args.resolution
    if args.mode == "fast":
        resolution = min(resolution, 16)
    elif args.mode == "hq":
        resolution = max(resolution, 48)

    cell_px = args.cell_size or max(16, min(64, 512 // resolution))

    print(f"\n⚙  Grid   : {resolution} cols  |  cell: {cell_px}px  |  mode: {args.mode}")
    print(f"   Speed  : {args.speed}×")
    if args.preview:
        print("   Mode   : PREVIEW (single frame)")

    # ------------------------------------------------------------------
    # Validate speed
    # ------------------------------------------------------------------
    if args.speed <= 0:
        print("[error] --speed must be greater than 0.", file=sys.stderr)
        return 1
    if args.speed < 0.5 or args.speed > 2.0:
        print(
            f"[warn] --speed {args.speed} is outside [0.5, 2.0]; "
            "audio tempo will be clamped to that range.",
            file=sys.stderr,
        )

    # ------------------------------------------------------------------
    # Load palette & build mapper
    # ------------------------------------------------------------------
    custom_palette_path = Path(args.palette) if args.palette else None
    if custom_palette_path and not custom_palette_path.exists():
        print(f"[error] Custom palette not found: {custom_palette_path}", file=sys.stderr)
        return 1

    palette = load_palette(
        mode=args.mode,
        custom_path=custom_palette_path,
        include_faces=args.faces,
    )
    print(f"   Palette: {len(palette)} emojis")

    mapper = EmojiMapper(palette)
    renderer = EmojiFrameRenderer(
        mapper=mapper,
        grid_cols=resolution,
        cell_px=cell_px,
    )

    # ------------------------------------------------------------------
    # Work in a temp directory
    # ------------------------------------------------------------------
    tmp_root = tempfile.mkdtemp(prefix="emojiart_")
    raw_frames_dir = Path(tmp_root) / "raw_frames"
    emoji_frames_dir = Path(tmp_root) / "emoji_frames"

    t_start = time.time()

    try:
        # ---- Step 1: Extract frames ----------------------------------
        print("\n[1/3] Extracting frames…")
        n_frames = extract_frames(
            input_path=input_path,
            frames_dir=raw_frames_dir,
            ffmpeg=ffmpeg,
            speed=args.speed,
        )
        print(f"  → {n_frames} frames extracted")

        if n_frames == 0:
            print("[error] No frames extracted. Check input file.", file=sys.stderr)
            return 1

        all_raw = sorted(raw_frames_dir.glob("frame_*.png"))
        if args.preview:
            all_raw = all_raw[:1]

        # ---- Step 2: Render emoji mosaic for each frame -------------
        print(f"\n[2/3] Rendering emoji mosaic ({len(all_raw)} frames)…")

        render_frames_batch(
            frame_paths=all_raw,
            output_dir=emoji_frames_dir,
            renderer=renderer,
            progress_cb=_progress,
        )

        elapsed_render = time.time() - t_start
        fps_render = len(all_raw) / elapsed_render if elapsed_render > 0 else 0
        print(f"  → Rendered at {fps_render:.1f} fps  ({elapsed_render:.1f}s)")

        # ---- Step 3: Build output -----------------------------------
        if args.preview:
            preview_out = output_path.with_suffix(".png")
            print(f"\n[3/3] Saving preview → {preview_out}")
            emoji_frame = sorted(emoji_frames_dir.glob("frame_*.png"))[0]
            shutil.copy(str(emoji_frame), str(preview_out))
            print(f"\n✅ Preview saved: {preview_out}")
        else:
            print(f"\n[3/3] Building video → {output_path}")
            rebuild_video(
                frames_dir=emoji_frames_dir,
                output_path=output_path,
                ffmpeg=ffmpeg,
                fps=fps,
                input_path=input_path,
                has_audio=has_audio,
                no_audio=args.no_audio,
                speed=args.speed,
                crf=args.crf,
            )

            elapsed_total = time.time() - t_start
            file_mb = output_path.stat().st_size / (1024 * 1024)
            print(f"\n✅ Done in {elapsed_total:.1f}s  |  Output: {output_path}  ({file_mb:.1f} MB)")

    except RuntimeError as e:
        print(f"\n[error] {e}", file=sys.stderr)
        return 1

    finally:
        if args.keep_temp:
            print(f"\n[debug] Temp dir kept: {tmp_root}")
        else:
            shutil.rmtree(tmp_root, ignore_errors=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())
