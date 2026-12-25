"""Ponto de entrada da aplicação desktop (PySide6).

Uso:
    python3 -m forno_app.ui.app
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    try:
        from PySide6.QtCore import QCoreApplication, QTimer
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:  # pragma: no cover - depende do ambiente
        print(
            "PySide6 não está instalado.\n"
            "Instale com: pip install PySide6 pyserial\n"
            f"Detalhe: {exc}",
            file=sys.stderr,
        )
        return 2

    from .. import __version__
    from .icon import app_icon
    from .main_window import APP_TITLE, MainWindow
    from .theme import apply_theme

    argv = list(sys.argv if argv is None else argv)
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName("forno-rampa-patamar")
    app.setApplicationDisplayName(APP_TITLE)
    app.setOrganizationName("forno-rampa-patamar")
    # No Wayland (ex.: Umbriel) o app_id/ícone da janela vêm do .desktop com este nome.
    app.setDesktopFileName("forno-rampa-patamar")
    QCoreApplication.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())
    apply_theme(app)

    window = MainWindow()
    window.show()
    # Verifica snapshot de sessão interrompida após a janela aparecer.
    QTimer.singleShot(250, window.check_interrupted_session)
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
