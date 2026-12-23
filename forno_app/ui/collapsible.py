"""Seção colapsável leve para os painéis laterais (Qt Widgets, sem dependências)."""

from __future__ import annotations

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import QLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget


class CollapsibleSection(QWidget):
    """Cabeçalho clicável + conteúdo que pode ser ocultado/exibido.

    O estado (expandido/recolhido) é opcionalmente persistido em ``QSettings``
    sob ``sections/<settings_key>``.  O layout do conteúdo pode ser informado
    na construção (ex.: um ``QGridLayout`` já criado) para manter o código de
    montagem existente simples.
    """

    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        *,
        layout: QLayout | None = None,
        expanded: bool = True,
        settings: QSettings | None = None,
        settings_key: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._title = str(title)
        self._settings = settings
        self._settings_key = settings_key
        if settings is not None and settings_key:
            stored = settings.value(f"sections/{settings_key}")
            if isinstance(stored, bool):
                expanded = stored
            elif stored is not None:
                expanded = str(stored).strip().lower() in ("1", "true", "yes", "on")

        self.toggle_button = QPushButton(self)
        self.toggle_button.setCheckable(True)
        self.toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggle_button.setStyleSheet(
            "QPushButton {"
            " background-color: #f8fafc; color: #334155; border: 1px solid #e2e8f0;"
            " border-radius: 9px; font-weight: 700; padding: 7px 10px; text-align: left;"
            "}"
            "QPushButton:hover { background-color: #eef4fb; border-color: #c7d9ee; color: #1864ab; }"
            "QPushButton:checked { background-color: #eef4fb; border-color: #c7d9ee; color: #1864ab; }"
        )
        self.toggle_button.clicked.connect(self._on_header_clicked)

        self._body = QWidget(self)
        if layout is None:
            layout = QVBoxLayout()
        self.set_content_layout(layout)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(2)
        root.addWidget(self.toggle_button)
        root.addWidget(self._body)

        self._expanded = True
        self.set_expanded(bool(expanded), persist=False)

    def set_content_layout(self, layout: QLayout) -> None:
        """Define o layout do corpo da seção (margens compactas)."""
        layout.setContentsMargins(2, 6, 2, 5)
        self._body.setLayout(layout)
        self._content_layout = layout

    @property
    def content_layout(self) -> QLayout:
        return self._content_layout

    @property
    def content(self) -> QWidget:
        return self._body

    def _update_header(self) -> None:
        arrow = "▾" if self._expanded else "▸"
        self.toggle_button.setText(f"{arrow}  {self._title}")

    def _on_header_clicked(self, checked: bool) -> None:
        self.set_expanded(bool(checked))

    def set_expanded(self, expanded: bool, *, persist: bool = True) -> None:
        expanded = bool(expanded)
        self._expanded = expanded
        self.toggle_button.setChecked(expanded)
        self._update_header()
        self._body.setVisible(expanded)
        if persist and self._settings is not None and self._settings_key:
            self._settings.setValue(f"sections/{self._settings_key}", expanded)
        self.toggled.emit(expanded)

    def is_expanded(self) -> bool:
        return self._expanded

    def toggle(self) -> None:
        self.set_expanded(not self._expanded)
