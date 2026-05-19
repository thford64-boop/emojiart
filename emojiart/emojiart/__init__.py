"""EmojiArt — convert GIF/MP4 to emoji mosaic video."""
from importlib.metadata import version, PackageNotFoundError

try:
    __version__ = version("emosaic")
except PackageNotFoundError:  # editable install or not yet installed
    __version__ = "0.0.0.dev0"

__author__ = "EmojiArt"

from .cli import main
from .palette import EmojiMapper, load_palette
from .renderer import EmojiFrameRenderer

__all__ = ["main", "EmojiMapper", "load_palette", "EmojiFrameRenderer"]
