"""
FFmpeg wrapper: frame extraction, metadata probing, and video rebuild.
All subprocess calls are logged as copy-pasteable shell commands.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple


# ---------------------------------------------------------------------------
# FFmpeg detection
# ---------------------------------------------------------------------------

def find_ffmpeg() -> Tuple[str, str]:
    """Return (ffmpeg_path, ffprobe_path) or raise RuntimeError."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg:
        raise RuntimeError(
            "FFmpeg not found. Install it from https://ffmpeg.org/download.html "
            "and ensure it is on your PATH."
        )
    if not ffprobe:
        raise RuntimeError(
            "ffprobe not found. It ships with FFmpeg — ensure both are on PATH."
        )
    return ffmpeg, ffprobe


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(cmd: list[str], log: bool = True) -> subprocess.CompletedProcess:
    """Run a command, optionally printing it first."""
    if log:
        print("\n[FFmpeg cmd] " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"FFmpeg error (exit {result.returncode}):\n{result.stderr[-2000:]}"
        )
    return result


# ---------------------------------------------------------------------------
# Video probing
# ---------------------------------------------------------------------------

def probe_video(input_path: Path, ffprobe: str) -> dict:
    """Return dict with fps, width, height, duration, has_audio."""
    cmd = [
        ffprobe, "-v", "quiet",
        "-print_format", "json",
        "-show_streams", "-show_format",
        str(input_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed:\n{result.stderr}")

    data = json.loads(result.stdout)
    streams = data.get("streams", [])

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if not video_stream:
        raise RuntimeError("No video stream found in input file.")

    # Parse FPS — stored as "24000/1001" fraction or plain "30"
    fps_raw = video_stream.get("r_frame_rate", "25/1")
    if "/" in fps_raw:
        num, den = fps_raw.split("/")
        fps = float(num) / float(den)
    else:
        fps = float(fps_raw)

    width = int(video_stream.get("width", 0))
    height = int(video_stream.get("height", 0))

    # Duration: prefer format-level, fall back to stream
    duration = float(
        data.get("format", {}).get("duration", 0)
        or video_stream.get("duration", 0)
        or 0
    )

    return {
        "fps": fps,
        "fps_raw": fps_raw,
        "width": width,
        "height": height,
        "duration": duration,
        "has_audio": audio_stream is not None,
        "video_codec": video_stream.get("codec_name", "unknown"),
    }


# ---------------------------------------------------------------------------
# Frame extraction
# ---------------------------------------------------------------------------

def extract_frames(
    input_path: Path,
    frames_dir: Path,
    ffmpeg: str,
    scale_w: Optional[int] = None,
    scale_h: Optional[int] = None,
    speed: float = 1.0,
) -> int:
    """
    Extract all frames from input_path into frames_dir as PNG files.
    Returns the number of frames extracted.
    """
    frames_dir.mkdir(parents=True, exist_ok=True)

    vf_parts = []

    # Optional rescale before emoji processing (speed things up on large videos)
    if scale_w and scale_h:
        vf_parts.append(f"scale={scale_w}:{scale_h}:flags=lanczos")

    # Speed adjustment (pts trick — inverse of speed)
    if speed != 1.0:
        factor = 1.0 / speed
        vf_parts.append(f"setpts={factor:.4f}*PTS")

    vf_str = ",".join(vf_parts) if vf_parts else "copy"

    output_pattern = str(frames_dir / "frame_%06d.png")

    cmd = [
        ffmpeg, "-y",
        "-i", str(input_path),
        "-vf", vf_str,
        "-vsync", "0",        # preserve all frames without duplication
        "-frame_pts", "1",
        output_pattern,
    ]

    print("\n[FFmpeg cmd — extract frames]")
    print("  " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    _run(cmd, log=False)

    frames = sorted(frames_dir.glob("frame_*.png"))
    return len(frames)


# ---------------------------------------------------------------------------
# Video rebuild
# ---------------------------------------------------------------------------

def rebuild_video(
    frames_dir: Path,
    output_path: Path,
    ffmpeg: str,
    fps: float,
    input_path: Optional[Path] = None,
    has_audio: bool = False,
    no_audio: bool = False,
    speed: float = 1.0,
    crf: int = 18,
) -> None:
    """
    Stitch processed frames back into an MP4.
    Optionally mux audio from original input.
    """
    frame_pattern = str(frames_dir / "frame_%06d.png")

    # Effective FPS after speed change
    effective_fps = fps * speed

    cmd = [
        ffmpeg, "-y",
        "-framerate", f"{effective_fps:.4f}",
        "-i", frame_pattern,
    ]

    audio_mapped = False
    if has_audio and not no_audio and input_path:
        cmd += ["-i", str(input_path)]
        audio_mapped = True

    cmd += [
        "-c:v", "libx264",
        "-crf", str(crf),
        "-preset", "medium",
        "-pix_fmt", "yuv420p",   # max compatibility
        "-movflags", "+faststart",
    ]

    if audio_mapped:
        # Speed-adjust audio too if needed
        if speed != 1.0:
            cmd += [
                "-filter:a", f"atempo={min(max(speed, 0.5), 2.0):.4f}",
                "-c:a", "aac", "-b:a", "192k",
            ]
        else:
            cmd += ["-c:a", "copy"]
        cmd += ["-map", "0:v:0", "-map", "1:a:0", "-shortest"]

    cmd.append(str(output_path))

    print("\n[FFmpeg cmd — rebuild video]")
    print("  " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    _run(cmd, log=False)


# ---------------------------------------------------------------------------
# Single-frame preview export
# ---------------------------------------------------------------------------

def save_preview_image(frame_path: Path, output_path: Path, ffmpeg: str) -> None:
    """Export a single rendered frame as a standalone image."""
    cmd = [ffmpeg, "-y", "-i", str(frame_path), str(output_path)]
    print(f"\n[FFmpeg cmd — preview] {' '.join(cmd)}")
    _run(cmd, log=False)
