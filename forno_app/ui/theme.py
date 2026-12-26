"""Tema visual coeso — IHM industrial escura para a UI PySide6/Fusion.

Centraliza paleta e folha de estilo para que janela principal, editor de perfis,
diálogos e gráficos QPainter tenham a mesma linguagem visual de painel de
controle industrial (fundo grafite, molduras metálicas, leituras monoespaçadas
e cores funcionais de estado).  Sem dependência de assets externos.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

_ASSETS = Path(__file__).resolve().parent / "assets"
_CHEVRON_DOWN = (_ASSETS / "chevron_down.svg").as_posix()
_CHEVRON_UP = (_ASSETS / "chevron_up.svg").as_posix()
_CHECK = (_ASSETS / "check.svg").as_posix()
_DOT = (_ASSETS / "dot.svg").as_posix()

# Paleta industrial escura: chassi grafite, painel aço, acentos azul-aço e
# âmbar de forno.  As cores funcionais (PV/SP/Duty, estados e alertas) são
# mantidas alinhadas aos estilos inline usados pelos testes.
BG = "#0a0f17"
SURFACE = "#111923"
SURFACE_ALT = "#0d141e"
DISPLAY = "#080e15"
BORDER = "#22303f"
BORDER_STRONG = "#35495e"
TEXT = "#e3ebf3"
TEXT_MUTED = "#8ea1b5"
TEXT_FAINT = "#5d7186"
ACCENT = "#2d9cdb"
ACCENT_DARK = "#1c7db8"
ACCENT_SOFT = "#132a3d"
SUCCESS = "#2f9e44"
SUCCESS_DARK = "#267d36"
DANGER = "#c92a2a"
DANGER_SOFT = "#3a1616"
WARNING = "#e8590c"
WARNING_SOFT = "#3a2412"
AMBER = "#ffd43b"

APP_QSS = f"""
QMainWindow {{
    background-color: {BG};
}}
QWidget#centralRoot {{
    background-color: {BG};
}}
QDialog {{
    background-color: {BG};
}}
QWidget {{
    color: {TEXT};
}}
QLabel {{
    background-color: transparent;
}}
QLabel#plotLegend {{
    color: #7f96ad;
    font-size: 11px;
    padding: 2px 4px;
}}
QLabel#sectionHint, QLabel#hintLabel {{
    color: #7f96ad;
    font-size: 11px;
}}
QLabel#hmiTitle {{
    color: #edf4fb;
    font-size: 14px;
    font-weight: 800;
}}
QLabel#telemCaption {{
    color: #7f96ad;
    font-size: 10px;
    font-weight: 700;
}}
QLabel#telemValue {{
    background-color: {DISPLAY};
    border: 1px solid #1d2c3c;
    border-bottom: 2px solid #05090e;
    border-radius: 3px;
    padding: 6px 8px;
    font-family: "DejaVu Sans Mono", "Liberation Mono", monospace;
    font-size: 20px;
    font-weight: 700;
    color: #e6f0f8;
}}
QToolTip {{
    background-color: #0a111a;
    color: #e3ebf3;
    border: 1px solid #2d6f9e;
    border-radius: 3px;
    padding: 5px 8px;
}}
QMenu {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER_STRONG};
    padding: 4px;
}}
QMenu::item {{
    padding: 4px 18px;
}}
QMenu::item:selected {{
    background-color: {ACCENT_SOFT};
    color: #e3ebf3;
}}

/* ---- cartões / grupos -------------------------------------------------- */
QGroupBox {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-top: 2px solid #2b5878;
    border-radius: 4px;
    margin-top: 18px;
    padding: 11px 12px 9px 12px;
    font-weight: 700;
    color: #b6c6d8;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    top: 1px;
    padding: 0 5px;
    color: #7db8e0;
    font-size: 11px;
    font-weight: 700;
    background-color: {SURFACE};
}}

QFrame#sideCard {{
    background-color: #0d151f;
    border: 1px solid {BORDER};
    border-top: 2px solid #2b5878;
    border-radius: 4px;
}}

/* ---- cabeçalhos de seção (recolhíveis) --------------------------------- */
QPushButton#sectionHeader {{
    background-color: transparent;
    color: #8ea1b5;
    border: none;
    border-bottom: 1px solid #1c2a3a;
    border-radius: 0;
    padding: 5px 4px;
    text-align: left;
    font-size: 11px;
    font-weight: 700;
}}
QPushButton#sectionHeader:hover,
QPushButton#sectionHeader:checked {{
    background-color: transparent;
    color: #7dc4f0;
    border-bottom-color: #2d6f9e;
}}

/* ---- contêineres de rolagem e barra de navegação ----------------------- */
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QScrollArea#leftScroll {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 4px;
}}
QScrollArea#leftScroll > QWidget > QWidget {{
    background-color: transparent;
}}
QScrollArea#overviewPage, QScrollArea#editorPage, QScrollArea#configPage {{
    background-color: transparent;
    border: none;
}}
QScrollArea#overviewPage > QWidget > QWidget,
QScrollArea#editorPage > QWidget > QWidget,
QScrollArea#configPage > QWidget > QWidget {{
    background-color: transparent;
}}
QFrame#viewToolbar {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #172433, stop:1 #111b27);
    border: 1px solid {BORDER};
    border-bottom: 2px solid #2d6f9e;
    border-radius: 4px;
}}

/* ---- botões ------------------------------------------------------------ */
QPushButton {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1b2735, stop:1 #131c27);
    color: #dbe6f0;
    border: 1px solid #36495e;
    border-bottom: 2px solid #0a0f16;
    border-radius: 3px;
    padding: 4px 10px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: #223140;
    border-color: #4d88b5;
    color: #ffffff;
}}
QPushButton:pressed {{
    background-color: #0d151f;
    border-top-color: #4d88b5;
}}
QPushButton:disabled {{
    background-color: #0e151e;
    color: #4d6075;
    border-color: #1b2633;
}}
QPushButton[variant="primary"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2d9cdb, stop:1 #1c7db8);
    color: #ffffff;
    border-color: #56b6ea;
    border-bottom: 2px solid #0e5a8a;
    font-weight: 700;
}}
QPushButton[variant="primary"]:hover {{
    background-color: #3aa9e6;
    border-color: #7cc9f2;
    color: #ffffff;
}}
QPushButton[variant="primary"]:disabled {{
    background-color: #12304a;
    border-color: #1c4466;
    color: #5b7f9b;
}}
QPushButton[variant="start"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2f9e44, stop:1 #227a33);
    color: #ffffff;
    border-color: #45b85b;
    border-bottom: 2px solid #155222;
    font-weight: 700;
    padding: 7px 11px;
}}
QPushButton[variant="start"]:hover {{
    background-color: #38b04f;
    border-color: #6bd47e;
    color: #ffffff;
}}
QPushButton[variant="start"]:disabled {{
    background-color: #13291b;
    border-color: #1c3a26;
    color: #4f755b;
}}
QPushButton[variant="danger"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #c92a2a, stop:1 #981d1d);
    color: #ffffff;
    border-color: #e05555;
    border-bottom: 2px solid #6b1010;
    font-weight: 700;
}}
QPushButton[variant="danger"]:hover {{
    background-color: #d93636;
    border-color: #f07474;
    color: #ffffff;
}}
QPushButton[variant="danger"]:disabled {{
    background-color: #251417;
    color: #6b4d52;
    border-color: #33202a;
}}
QPushButton[variant="danger-soft"] {{
    background-color: {DANGER_SOFT};
    color: #ff8787;
    border-color: #6b2626;
    border-bottom: 2px solid #2a0f0f;
    font-weight: 700;
}}
QPushButton[variant="danger-soft"]:hover {{
    background-color: #4d1c1c;
    border-color: #b83a3a;
    color: #ffc9c9;
}}
QPushButton[variant="danger-soft"]:disabled {{
    background-color: #1a1216;
    color: #6b4d52;
    border-color: #2a1c22;
}}
QPushButton[variant="subtle"] {{
    background-color: transparent;
    color: #8ea1b5;
    border: 1px solid transparent;
    border-bottom: 1px solid transparent;
    padding: 4px 8px;
    font-weight: 500;
}}
QPushButton[variant="subtle"]:hover {{
    background-color: {ACCENT_SOFT};
    border-color: #24496b;
    color: #7dc4f0;
}}
QPushButton[variant="subtle"]:disabled {{
    background-color: transparent;
    border-color: transparent;
    color: #3f5063;
}}
QPushButton[variant="link"] {{
    background-color: transparent;
    color: #5cb8ee;
    border: none;
    border-bottom: 1px solid transparent;
    padding: 2px 4px;
    font-weight: 600;
}}
QPushButton[variant="link"]:hover {{
    background-color: transparent;
    color: #8fd1f7;
    text-decoration: underline;
}}
QPushButton[variant="link"]:disabled {{
    background-color: transparent;
    color: #3f5063;
}}
QPushButton#viewButton {{
    background-color: transparent;
    color: #93a7bc;
    border: 1px solid transparent;
    border-bottom: 2px solid transparent;
    border-radius: 3px;
    padding: 5px 13px;
    font-weight: 700;
}}
QPushButton#viewButton:hover {{
    background-color: #162536;
    color: #b9dcf5;
}}
QPushButton#viewButton:checked {{
    background-color: #143049;
    border-color: #2d6f9e;
    border-bottom: 2px solid #56b6ea;
    color: #e6f4ff;
}}
QPushButton#viewButton:disabled {{
    background-color: transparent;
    color: #3f5063;
}}
QPushButton#materialShortcut {{
    padding: 2px 4px;
    font-size: 11px;
    border: 1px solid #2a3c50;
    border-bottom: 2px solid #0a0f16;
    border-radius: 3px;
    background-color: #0d151f;
    color: #b6c6d8;
}}
QPushButton#materialShortcut:hover {{
    background-color: #16283a;
    border-color: #3d6f9c;
    color: #e3ebf3;
}}
QPushButton#materialShortcut:checked {{
    background-color: #1c5f8f;
    color: #ffffff;
    border-color: #56b6ea;
    font-weight: 700;
}}
QPushButton#materialShortcut:disabled {{
    color: #4d6075;
    background-color: #0c121a;
    border-color: #18222e;
}}

/* ---- campos de entrada -------------------------------------------------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {DISPLAY};
    color: #e6f0f8;
    border: 1px solid {BORDER_STRONG};
    border-radius: 3px;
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
    font-family: "DejaVu Sans Mono", "Liberation Mono", monospace;
}}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: #4d88b5;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1px solid {ACCENT};
    background-color: #0b141f;
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background-color: #0e151e;
    color: #5d7186;
    border-color: #1b2633;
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
    border-radius: 2px;
    background: transparent;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 20px;
    margin: 0 4px 3px 0;
    border: none;
    border-radius: 2px;
    background: transparent;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: {ACCENT_SOFT};
}}
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{
    background-color: #1b4463;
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
    border-radius: 3px;
    padding: 4px;
    outline: 0;
    selection-background-color: #1d4d72;
    selection-color: #ffffff;
}}
QComboBox QAbstractItemView::item {{
    min-height: 22px;
    padding: 2px 6px;
}}
QCheckBox, QRadioButton {{
    spacing: 6px;
    color: #c4d2e0;
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 14px;
    height: 14px;
}}
QCheckBox::indicator {{
    background-color: {DISPLAY};
    border: 1px solid #3a4e63;
    border-radius: 2px;
}}
QCheckBox::indicator:hover {{
    border-color: #56b6ea;
}}
QCheckBox::indicator:checked {{
    background-color: {ACCENT};
    border-color: #56b6ea;
    image: url({_CHECK});
}}
QCheckBox::indicator:disabled {{
    background-color: #0e151e;
    border-color: #1b2633;
}}
QRadioButton::indicator {{
    background-color: {DISPLAY};
    border: 1px solid #3a4e63;
    border-radius: 7px;
}}
QRadioButton::indicator:hover {{
    border-color: #56b6ea;
}}
QRadioButton::indicator:checked {{
    background-color: {ACCENT};
    border-color: #56b6ea;
    image: url({_DOT});
}}
QRadioButton::indicator:disabled {{
    background-color: #0e151e;
    border-color: #1b2633;
}}
QSlider::groove:horizontal {{
    height: 6px;
    background: #1a2635;
    border: 1px solid #0a0f16;
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: #dbe6f0;
    border: 2px solid {ACCENT};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}}
QSlider::handle:horizontal:hover {{
    background: #ffffff;
    border-color: #56b6ea;
}}

/* ---- tabelas, árvores e editores --------------------------------------- */
QTableWidget, QTreeWidget, QListWidget, QPlainTextEdit, QTextEdit {{
    background-color: {DISPLAY};
    alternate-background-color: #0c131c;
    color: #dbe6f0;
    border: 1px solid {BORDER};
    border-radius: 3px;
    gridline-color: #1b2836;
    selection-background-color: #1d4d72;
    selection-color: #ffffff;
}}
QTableWidget::item, QTreeWidget::item, QListWidget::item {{
    padding: 4px 6px;
}}
QTableWidget::item:hover, QTreeWidget::item:hover, QListWidget::item:hover {{
    background-color: #122031;
}}
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {{
    background-color: #1d4d72;
    color: #ffffff;
}}
QTableWidget QTableCornerButton::section {{
    background-color: #16222f;
    border: none;
    border-bottom: 1px solid {BORDER};
    border-right: 1px solid #1b2836;
}}
QHeaderView::section {{
    background-color: #16222f;
    color: #9fb3c8;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid {BORDER_STRONG};
    border-right: 1px solid #1b2836;
    font-weight: 700;
}}

/* ---- barras de rolagem e divisórias ------------------------------------ */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #2b3f55;
    min-height: 28px;
    border-radius: 3px;
}}
QScrollBar::handle:vertical:hover {{
    background: #446282;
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
    background: #2b3f55;
    min-width: 28px;
    border-radius: 3px;
}}
QScrollBar::handle:horizontal:hover {{
    background: #446282;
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
    background-color: #2b3f55;
    border-radius: 2px;
}}
QStatusBar {{
    background-color: #0b121b;
    color: #8ea1b5;
    border-top: 1px solid #1c2a3a;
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
    palette.setColor(QPalette.ColorRole.Base, QColor(DISPLAY))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor("#16212e"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#dbe6f0"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#0a111a"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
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
