"""Matplotlib styles for the under-23 figures, using the explorer's local fonts."""
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from matplotlib.font_manager import FontProperties

_FONTS = Path(__file__).resolve().parents[1] / "html" / "fonts"
_CACHE = TemporaryDirectory(prefix="recruitment-fonts-")
_STYLES = {
    "title": ("Fraunces", dict(wght=760, opsz=68, SOFT=8, WONK=1)),
    "highlight": ("Fraunces", dict(wght=700, opsz=34, SOFT=8, WONK=1)),
    "normal": ("DMSans", dict(wght=500, opsz=16)),
    "bold": ("DMSans", dict(wght=720, opsz=16)),
}


@lru_cache(maxsize=None)
def _instance(style):
    """Freeze each variable font once so the same weights render on every platform."""
    family, axes = _STYLES[style]
    path = Path(_CACHE.name) / f"{family}-{style}.ttf"
    with TTFont(_FONTS / f"{family}.ttf") as font:
        instantiateVariableFont(font, axes, inplace=True).save(path)
    return path


def figure_font(style, size):
    return FontProperties(fname=_instance(style), size=size)
