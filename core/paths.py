"""Resolución de rutas compatible tanto con Python normal como empaquetado con PyInstaller (.exe)."""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_app_dir() -> Path:
    """Carpeta raíz escribible (junto al .exe o raíz del proyecto): usada para cache/ y bin/."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_resource_dir() -> Path:
    """Carpeta de recursos empaquetados (static/): sys._MEIPASS en PyInstaller o raíz del proyecto."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


APP_DIR = get_app_dir()
RESOURCE_DIR = get_resource_dir()
