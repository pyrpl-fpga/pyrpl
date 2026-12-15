"""Optional styling for PyRPL windows and instrument traces."""

import os
from pathlib import Path

DARK_GREEN = "#54d989"
DARK_RED = "#ff7979"
DARK_BLUE = "#6ab5ff"
DARK_MAGENTA = "#f190ec"


def dark_theme_enabled():
    return os.environ.get("PYRPL_THEME", "").strip().lower() == "dark"


def apply_theme(window):
    """Leave other Qt windows and global pyqtgraph settings alone."""
    if dark_theme_enabled():
        images = Path(__file__).resolve().parent / "images"
        sheet = (images / "dark.qss").read_text(encoding="utf-8")
        window.setStyleSheet(sheet.replace("@images@", images.as_posix()))
