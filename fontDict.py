"""`fonts["regular13"]` style access to the Montserrat fonts, loaded only when first used.

Drop-in replacement for the old eager version, which opened all 400 fonts
(4 styles x 100 sizes) at import. pygame keeps each font's file open, so that
ran into macOS's default limit of 256 open files per process.
"""
import os
import re

import pygame

pygame.font.init()

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")  # works from any working directory

styles = ["regular", "bold", "thin", "extralight"]
sizes = [i for i in range(100)]


class _LazyFonts(dict):
    """A dict that builds a font the first time its key ("<style><size>") is looked up, then keeps it."""

    def __missing__(self, key):
        match = re.fullmatch(r"([a-z]+)(\d+)", key)
        if not match or match.group(1) not in styles:
            raise KeyError(key)
        style, size = match.group(1), int(match.group(2))
        font = pygame.font.Font(os.path.join(FONT_DIR, f"Montserrat-{style.capitalize()}.ttf"), size)
        self[key] = font
        return font

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __contains__(self, key):
        match = re.fullmatch(r"([a-z]+)(\d+)", str(key))
        return dict.__contains__(self, key) or bool(match and match.group(1) in styles)


fonts = _LazyFonts()
