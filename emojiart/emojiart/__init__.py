"""EmojiArt — convert GIF/MP4 to emoji mosaic video."""
__version__ = "1.0.0"
__author__ = "EmojiArt"

from .cli import main
from .palette import EmojiMapper, load_palette
from .renderer import EmojiFrameRenderer

__all__ = ["main", "EmojiMapper", "load_palette", "EmojiFrameRenderer"]
