"""Tests for EmojiArt."""
import pytest
from PIL import Image

from emojiart.palette import (
    EmojiMapper,
    _lab_from_rgb,
    _delta_e,
    load_palette,
)
from emojiart.renderer import EmojiFrameRenderer, _avg_color


# ---------------------------------------------------------------------------
# Palette / mapper tests
# ---------------------------------------------------------------------------

class TestColorConversion:
    def test_lab_pure_black(self):
        L, a, b = _lab_from_rgb(0, 0, 0)
        assert L == pytest.approx(0.0, abs=1.0)

    def test_lab_pure_white(self):
        L, a, b = _lab_from_rgb(255, 255, 255)
        assert L == pytest.approx(100.0, abs=1.0)

    def test_delta_e_same_color(self):
        lab = _lab_from_rgb(128, 64, 200)
        assert _delta_e(lab, lab) == pytest.approx(0.0, abs=1e-9)

    def test_delta_e_different_colors(self):
        lab1 = _lab_from_rgb(255, 0, 0)
        lab2 = _lab_from_rgb(0, 0, 255)
        assert _delta_e(lab1, lab2) > 10


class TestPaletteLoading:
    def test_standard_palette_not_empty(self):
        p = load_palette("standard")
        assert len(p) > 5

    def test_hq_palette_larger_than_standard(self):
        std = load_palette("standard")
        hq = load_palette("hq")
        assert len(hq) > len(std)

    def test_faces_adds_entries(self):
        no_faces = load_palette("standard", include_faces=False)
        with_faces = load_palette("standard", include_faces=True)
        assert len(with_faces) > len(no_faces)

    def test_custom_palette_from_json(self, tmp_path):
        import json
        data = [
            {"emoji": "🟥", "name": "red", "rgb": [255, 0, 0]},
            {"emoji": "🟦", "name": "blue", "rgb": [0, 0, 255]},
        ]
        f = tmp_path / "custom.json"
        f.write_text(json.dumps(data))
        p = load_palette(custom_path=f)
        assert len(p) == 2
        assert p[0].emoji == "🟥"


class TestEmojiMapper:
    def setup_method(self):
        self.palette = load_palette("standard")
        self.mapper = EmojiMapper(self.palette)

    def test_map_returns_string(self):
        result = self.mapper.map(200, 50, 50)
        assert isinstance(result, str)

    def test_map_red_returns_reddish_emoji(self):
        # Pure red should map to a reddish emoji
        result = self.mapper.map(220, 40, 50)
        assert result in {"🟥", "🔴", "🌹", "❤️", "😡", "💗", "🌺", "🌹", "🩷"}

    def test_map_black(self):
        result = self.mapper.map(5, 5, 5)
        assert result in {"⬛", "🖤", "🌑"}

    def test_map_white(self):
        result = self.mapper.map(240, 240, 240)
        assert result in {"⬜", "🤍", "❄️"}

    def test_cache_grows(self):
        self.mapper.map(100, 100, 100)
        self.mapper.map(200, 100, 50)
        assert self.mapper.cache_size() >= 1

    def test_map_consistent(self):
        r1 = self.mapper.map(100, 150, 200)
        r2 = self.mapper.map(100, 150, 200)
        assert r1 == r2


# ---------------------------------------------------------------------------
# Renderer tests
# ---------------------------------------------------------------------------

class TestAvgColor:
    def test_solid_red_image(self):
        img = Image.new("RGB", (10, 10), (200, 30, 30))
        r, g, b = _avg_color(img, 0, 0, 10, 10)
        assert r == 200
        assert g == 30
        assert b == 30

    def test_partial_region(self):
        img = Image.new("RGB", (20, 20), (0, 0, 0))
        # Draw a white 10x10 block at top-left
        for x in range(10):
            for y in range(10):
                img.putpixel((x, y), (255, 255, 255))
        r, g, b = _avg_color(img, 0, 0, 10, 10)
        assert r == 255


class TestEmojiFrameRenderer:
    def setup_method(self):
        palette = load_palette("standard")
        mapper = EmojiMapper(palette)
        self.renderer = EmojiFrameRenderer(mapper=mapper, grid_cols=8, cell_px=16)

    def test_render_returns_image(self):
        src = Image.new("RGB", (80, 60), (100, 200, 50))
        out = self.renderer.render(src)
        assert isinstance(out, Image.Image)

    def test_output_size_is_cells_times_cell_px(self):
        src = Image.new("RGB", (160, 90), (50, 100, 200))
        out = self.renderer.render(src)
        expected_w = 8 * 16  # grid_cols * cell_px
        # Height is auto-computed from aspect ratio
        assert out.size[0] == expected_w

    def test_render_does_not_crash_on_rgba_input(self):
        src = Image.new("RGBA", (80, 60), (100, 200, 50, 128))
        out = self.renderer.render(src)
        assert out is not None

    def test_render_tiny_image(self):
        src = Image.new("RGB", (4, 4), (128, 128, 128))
        # Should not raise
        out = self.renderer.render(src)
        assert out is not None

    def test_batch_renders_correct_count(self, tmp_path):
        from emojiart.renderer import render_frames_batch
        frames_dir = tmp_path / "frames"
        frames_dir.mkdir()
        out_dir = tmp_path / "out"

        # Create 3 dummy frames
        paths = []
        for i in range(3):
            p = frames_dir / f"frame_{i:06d}.png"
            Image.new("RGB", (64, 64), (i * 80, 100, 150)).save(str(p))
            paths.append(p)

        results = render_frames_batch(paths, out_dir, self.renderer)
        assert len(results) == 3
        for rp in results:
            assert rp.exists()
