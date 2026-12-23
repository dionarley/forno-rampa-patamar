"""Tema visual coeso (claro, alto contraste) para a UI PySide6/Fusion.

Centraliza paleta e folha de estilo para que janela principal, editor de perfis,
diálogos e gráficos QPainter tenham a mesma linguagem visual sem depender de
assets externos.  As cores funcionais (PV/SP/Duty, estados e alertas) são
mantidas alinhadas aos estilos inline usados pelos testes.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

_ASSETS = Path(__file__).resolve().parent / "assets"
_CHEVRON_DOWN = (_ASSETS / "chevron_down.svg").as_posix()
_CHEVRON_UP = (_ASSETS / "chevron_up.svg").as_posix()

BG = "#eef2f7"
SURFACE = "#ffffff"
SURFACE_ALT = "#f8fafc"
BORDER = "#dbe3ec"
BORDER_STRONG = "#cbd5e1"
TEXT = "#1e293b"
TEXT_MUTED = "#64748b"
TEXT_FAINT = "#94a3b8"
ACCENT = "#1971c2"
ACCENT_DARK = "#1864ab"
ACCENT_SOFT = "#eaf3fc"
SUCCESS = "#2b8a3e"
SUCCESS_DARK = "#237032"
DANGER = "#c92a2a"
DANGER_SOFT = "#fff5f5"
WARNING = "#e8590c"
WARNING_SOFT = "#fff4e6"

APP_QSS = f"""
QMainWindow {{
    background-color: {BG};
}}
QWidget#centralRoot {{
    background-color: {BG};
}}
QWidget {{
    color: {TEXT};
}}
QLabel {{
    background-color: transparent;
}}
QLabel#plotLegend {{
    color: #64748b;
    font-size: 11px;
    padding: 2px 4px;
}}
QLabel#sectionHint, QLabel#hintLabel {{
    color: #64748b;
    font-size: 11px;
}}
QToolTip {{
    background-color: #0f172a;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 5px 8px;
}}

/* ---- cartões / grupos -------------------------------------------------- */
QGroupBox {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
    margin-top: 15px;
    padding: 15px 12px 10px 12px;
    font-weight: 700;
    color: #475569;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    top: 2px;
    padding: 0 4px;
    color: {TEXT_MUTED};
    font-size: 11px;
    font-weight: 700;
}}

/* ---- contêineres de rolagem e barra de navegação ----------------------- */
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QScrollArea#leftScroll {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QScrollArea#leftScroll > QWidget > QWidget {{
    background-color: transparent;
}}
QScrollArea#overviewPage, QScrollArea#editorPage {{
    background-color: transparent;
    border: none;
}}
QScrollArea#overviewPage > QWidget > QWidget,
QScrollArea#editorPage > QWidget > QWidget {{
    background-color: transparent;
}}
QFrame#viewToolbar {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}

/* ---- botões ------------------------------------------------------------ */
QPushButton {{
    background-color: {SURFACE};
    color: #334155;
    border: 1px solid {BORDER_STRONG};
    border-radius: 7px;
    padding: 5px 11px;
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: #f1f5f9;
    border-color: #94a3b8;
    color: #0f172a;
}}
QPushButton:pressed {{
    background-color: #e2e8f0;
}}
QPushButton:disabled {{
    background-color: #f1f5f9;
    color: #94a3b8;
    border-color: #e2e8f0;
}}
QPushButton[variant="primary"] {{
    background-color: {ACCENT};
    color: #ffffff;
    border-color: {ACCENT};
    font-weight: 700;
}}
QPushButton[variant="primary"]:hover {{
    background-color: {ACCENT_DARK};
    border-color: {ACCENT_DARK};
    color: #ffffff;
}}
QPushButton[variant="primary"]:disabled {{
    background-color: #dbeafe;
    border-color: #dbeafe;
    color: #ffffff;
}}
QPushButton[variant="start"] {{
    background-color: {SUCCESS};
    color: #ffffff;
    border-color: {SUCCESS};
    font-weight: 700;
    padding: 7px 11px;
}}
QPushButton[variant="start"]:hover {{
    background-color: {SUCCESS_DARK};
    border-color: {SUCCESS_DARK};
    color: #ffffff;
}}
QPushButton[variant="start"]:disabled {{
    background-color: #e6f2e9;
    border-color: #d3e7d8;
    color: #8bb596;
}}
QPushButton[variant="danger"] {{
    background-color: {DANGER};
    color: #ffffff;
    border-color: {DANGER};
    font-weight: 700;
}}
QPushButton[variant="danger"]:hover {{
    background-color: #a61e1e;
    border-color: #a61e1e;
    color: #ffffff;
}}
QPushButton[variant="danger"]:disabled {{
    background-color: #f1f5f9;
    color: #94a3b8;
    border-color: #e2e8f0;
}}
QPushButton[variant="danger-soft"] {{
    background-color: {DANGER_SOFT};
    color: {DANGER};
    border-color: #efb5b5;
    font-weight: 600;
}}
QPushButton[variant="danger-soft"]:hover {{
    background-color: #ffe3e3;
    border-color: #e58a8a;
    color: #a61e1e;
}}
QPushButton[variant="danger-soft"]:disabled {{
    background-color: #f1f5f9;
    color: #94a3b8;
    border-color: #e2e8f0;
}}
QPushButton#viewButton {{
    background-color: transparent;
    color: #475569;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 6px 14px;
    font-weight: 600;
}}
QPushButton#viewButton:hover {{
    background-color: {ACCENT_SOFT};
    color: {ACCENT_DARK};
}}
QPushButton#viewButton:checked {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    color: #ffffff;
}}
QPushButton#viewButton:disabled {{
    background-color: transparent;
    color: #cbd5e1;
}}
QPushButton#materialShortcut {{
    padding: 2px 4px;
    font-size: 11px;
    border: 1px solid #ced4da;
    border-radius: 9px;
    background-color: {SURFACE_ALT};
    color: #343a40;
}}
QPushButton#materialShortcut:hover {{
    background-color: #e7f5ff;
    border-color: #a5d8ff;
}}
QPushButton#materialShortcut:checked {{
    background-color: {ACCENT};
    color: #ffffff;
    border-color: {ACCENT};
    font-weight: 700;
}}
QPushButton#materialShortcut:disabled {{
    color: #adb5bd;
    background-color: #f1f3f5;
}}

/* ---- campos de entrada -------------------------------------------------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {SURFACE};
    color: #0f172a;
    border: 1px solid {BORDER_STRONG};
    border-radius: 7px;
    padding: 4px 8px;
    min-height: 20px;
    selection-background-color: {ACCENT};
    selection-color: #ffffff;
}}
QComboBox {{
    padding-right: 24px;
}}
QSpinBox, QDoubleSpinBox {{
    padding-right: 22px;
}}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: #94a3b8;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1px solid {ACCENT};
    background-color: #ffffff;
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background-color: #f1f5f9;
    color: #94a3b8;
    border-color: #e2e8f0;
}}
QComboBox::drop-down {{
    subcontrol-origin: border;
    subcontrol-position: center right;
    width: 24px;
    border: none;
    background: transparent;
}}
QComboBox::down-arrow {{
    image: url({_CHEVRON_DOWN});
    width: 11px;
    height: 11px;
}}
QComboBox::down-arrow:disabled {{
    image: none;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 20px;
    margin: 3px 4px 0 0;
    border: none;
    border-radius: 4px;
    background: transparent;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 20px;
    margin: 0 4px 3px 0;
    border: none;
    border-radius: 4px;
    background: transparent;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: {ACCENT_SOFT};
}}
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{
    background-color: #d0e2ff;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url({_CHEVRON_UP});
    width: 9px;
    height: 9px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url({_CHEVRON_DOWN});
    width: 9px;
    height: 9px;
}}
QComboBox QAbstractItemView {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER_STRONG};
    border-radius: 6px;
    padding: 4px;
    outline: 0;
    selection-background-color: {ACCENT_SOFT};
    selection-color: {ACCENT_DARK};
}}
QComboBox QAbstractItemView::item {{
    min-height: 22px;
    padding: 2px 6px;
}}
QCheckBox, QRadioButton {{
    spacing: 6px;
    color: #334155;
}}
QSlider::groove:horizontal {{
    height: 6px;
    background: #e2e8f0;
    border-radius: 3px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT};
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: {SURFACE};
    border: 2px solid {ACCENT};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}}
QSlider::handle:horizontal:hover {{
    background: {ACCENT_SOFT};
}}

/* ---- tabelas do editor -------------------------------------------------- */
QTableWidget {{
    background-color: {SURFACE};
    alternate-background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 10px;
    gridline-color: #e6edf4;
    selection-background-color: #dbeafe;
    selection-color: #0f172a;
}}
QTableWidget::item {{
    padding: 4px 6px;
}}
QTableWidget::item:hover {{
    background-color: #f1f7fd;
}}
QTableWidget::item:selected {{
    background-color: #dbeafe;
    color: #0f172a;
}}
QTableWidget QTableCornerButton::section {{
    background-color: #f1f5f9;
    border: none;
    border-bottom: 1px solid {BORDER};
    border-right: 1px solid #e6edf4;
}}
QHeaderView::section {{
    background-color: #f1f5f9;
    color: #475569;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid {BORDER};
    border-right: 1px solid #e6edf4;
    font-weight: 700;
}}

/* ---- barras de rolagem e divisórias ------------------------------------ */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #c7d2de;
    min-height: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{
    background: #94a3b8;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
    background: transparent;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: #c7d2de;
    min-width: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:horizontal:hover {{
    background: #94a3b8;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
    background: transparent;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
}}
QSplitter::handle {{
    background-color: transparent;
}}
QSplitter::handle:hover {{
    background-color: #cbd5e1;
    border-radius: 2px;
}}
QStatusBar {{
    background-color: #e4ebf3;
    color: #475569;
    border-top: 1px solid #d3dde8;
    padding: 2px 8px;
}}
QStatusBar::item {{
    border: none;
}}
"""


def apply_theme(app: QApplication | None = None) -> None:
    """Aplica paleta e QSS global (idempotente por aplicação)."""
    if app is None:
        app = QApplication.instance()
    if app is None or getattr(app, "_forno_theme_applied", False):
        return
    app.setStyle("Fusion")

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(SURFACE))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(SURFACE))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#334155"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(TEXT_FAINT))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(TEXT_FAINT))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(TEXT_FAINT))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(TEXT_FAINT))
    app.setPalette(palette)
    app.setStyleSheet(APP_QSS)
    setattr(app, "_forno_theme_applied", True)


def set_widget_variant(widget: QWidget, variant: str) -> None:
    """Troca a propriedade dinâmica ``variant`` e repinta o widget."""
    widget.setProperty("variant", variant)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()
