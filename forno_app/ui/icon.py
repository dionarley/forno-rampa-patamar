"""Ícone da aplicação (PNGs multi-tamanho em ``forno_app/assets``)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QIcon

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
ICON_NAME = "forno-rampa-patamar"
ICON_SIZES = (32, 48, 64, 128, 256, 512)


def icon_path() -> Path | None:
    """Retorna o PNG principal do ícone, se existir."""
    for candidate in (ASSETS_DIR / f"{ICON_NAME}-512.png", ASSETS_DIR / f"{ICON_NAME}.png"):
        if candidate.is_file():
            return candidate
    return None


def app_icon() -> QIcon:
    """QIcon com todas as resoluções disponíveis (para janela, diálogos e taskbar)."""
    icon = QIcon()
    for size in ICON_SIZES:
        path = ASSETS_DIR / f"{ICON_NAME}-{size}.png"
        if path.is_file():
            icon.addFile(str(path))
    if icon.isNull():
        fallback = icon_path()
        if fallback is not None:
            icon.addFile(str(fallback))
    return icon
