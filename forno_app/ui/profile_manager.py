"""Janela de gerenciamento da lista principal de perfis.

Permite escolher quais perfis aparecem no combo principal, no seletor guiado e
no catálogo em árvore, além de marcar favoritos. Desmarcar um perfil apenas o
oculta da interface: o arquivo em ``profiles/`` e o catálogo permanecem
intactos. A janela não oferece exclusão de arquivo.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..storage.profile_list import ProfileListPreferences

ROLE_KEY = Qt.ItemDataRole.UserRole


def _fold(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.lower().split())


@dataclass(frozen=True)
class ProfileManagerEntry:
    key: str
    name: str
    material: str
    family: str
    application: str
    source: str
    filename: str = ""
    family_order: int = 99
    application_order: int = 99
    default_hidden: bool = False


class ProfileManagerDialog(QDialog):
    """Diálogo de seleção de visibilidade/favoritos, sem apagar dados."""

    def __init__(
        self,
        entries: Iterable[ProfileManagerEntry],
        preferences: ProfileListPreferences,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Gerenciar perfis da lista principal")
        self.setObjectName("profileManagerDialog")
        self.resize(780, 560)
        self._prefs = preferences.copy()
        self._entries = sorted(
            list(entries),
            key=lambda e: (
                e.family_order,
                _fold(e.family),
                e.application_order,
                _fold(e.application),
                _fold(e.name),
                e.key,
            ),
        )
        self._items_by_key: dict[str, QTreeWidgetItem] = {}
        self._groups: list[QTreeWidgetItem] = []
        self._matching_keys: list[str] = []
        self._updating = False
        self._build_ui()
        self._populate()
        self._apply_filter()
        self._update_summary()

    # ---- construção ----------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        title = QLabel("Perfis e materiais visíveis nas listas de seleção")
        title.setObjectName("hmiTitle")
        layout.addWidget(title)
        caption = QLabel(
            "Marque “Na lista principal” para exibir o perfil no combo, no seletor "
            "guiado e no catálogo em árvore. A estrela marca favoritos, que aparecem "
            "primeiro no combo. Materiais do catálogo sem perfil de forno ficam em "
            "Ocultos por padrão e podem ser exibidos com a mesma marcação. Desmarcar "
            "apenas oculta: os arquivos e dados dos perfis são mantidos."
        )
        caption.setWordWrap(True)
        caption.setStyleSheet("color: #8ea1b5; font-size: 11px;")
        layout.addWidget(caption)

        filters = QHBoxLayout()
        filters.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar perfil, material, família ou aplicação…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filter)
        filters.addWidget(self.search_edit, 1)
        self.filter_combo = QComboBox()
        self.filter_combo.addItem("Todos", "all")
        self.filter_combo.addItem("Visíveis", "visible")
        self.filter_combo.addItem("Ocultos", "hidden")
        self.filter_combo.addItem("Favoritos", "favorite")
        self.filter_combo.currentIndexChanged.connect(self._apply_filter)
        filters.addWidget(self.filter_combo)
        layout.addLayout(filters)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Perfil", "Material", "Origem", "★ Favorito"])
        self.tree.setRootIsDecorated(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setMinimumHeight(260)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.tree, 1)

        self.summary_label = QLabel("")
        self.summary_label.setObjectName("hintLabel")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        footer = QHBoxLayout()
        footer.setSpacing(6)
        self.mark_all_btn = QPushButton("Marcar todos")
        self.mark_all_btn.setProperty("variant", "subtle")
        self.mark_all_btn.setToolTip("Marca como visíveis os perfis que atendem à busca/filtro atual.")
        self.mark_all_btn.clicked.connect(lambda: self._batch_set_visible(True))
        footer.addWidget(self.mark_all_btn)
        self.unmark_all_btn = QPushButton("Desmarcar todos")
        self.unmark_all_btn.setProperty("variant", "subtle")
        self.unmark_all_btn.setToolTip(
            "Oculta da lista principal os perfis que atendem à busca/filtro atual; "
            "os arquivos são mantidos."
        )
        self.unmark_all_btn.clicked.connect(lambda: self._batch_set_visible(False))
        footer.addWidget(self.unmark_all_btn)
        self.reset_btn = QPushButton("Restaurar padrão")
        self.reset_btn.setProperty("variant", "subtle")
        self.reset_btn.setToolTip("Mostra todos os perfis novamente e limpa os favoritos.")
        self.reset_btn.clicked.connect(self.restore_defaults)
        footer.addWidget(self.reset_btn)
        footer.addStretch(1)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = self.button_box.button(QDialogButtonBox.StandardButton.Ok)
        cancel_btn = self.button_box.button(QDialogButtonBox.StandardButton.Cancel)
        if ok_btn is not None:
            ok_btn.setText("Aplicar")
        if cancel_btn is not None:
            cancel_btn.setText("Cancelar")
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        footer.addWidget(self.button_box)
        layout.addLayout(footer)

        note = QLabel(
            "Nenhum arquivo é excluído por esta janela. Perfis ocultos continuam "
            "em profiles/ e o catálogo aberto permanece inalterado; materiais sem "
            "perfil ficam em Ocultos até serem marcados aqui."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #7f96ad; font-size: 10px;")
        layout.addWidget(note)

    def _populate(self) -> None:
        self._updating = True
        self.tree.blockSignals(True)
        try:
            family_items: dict[str, QTreeWidgetItem] = {}
            app_items: dict[tuple[str, str], QTreeWidgetItem] = {}
            for entry in self._entries:
                family_item = family_items.get(entry.family)
                if family_item is None:
                    family_item = QTreeWidgetItem(self.tree)
                    family_item.setText(0, entry.family)
                    font = family_item.font(0)
                    font.setBold(True)
                    family_item.setFont(0, font)
                    family_item.setFlags(
                        Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                    )
                    family_item.setExpanded(True)
                    family_items[entry.family] = family_item
                    self._groups.append(family_item)
                app_key = (entry.family, entry.application)
                app_item = app_items.get(app_key)
                if app_item is None:
                    app_item = QTreeWidgetItem(family_item)
                    app_item.setText(0, entry.application)
                    app_font = app_item.font(0)
                    app_font.setBold(True)
                    app_item.setFont(0, app_font)
                    app_item.setFlags(
                        Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                    )
                    app_item.setExpanded(True)
                    app_items[app_key] = app_item
                    self._groups.append(app_item)

                item = QTreeWidgetItem(app_item)
                item.setText(0, entry.name)
                item.setText(1, entry.material)
                item.setText(2, entry.source)
                item.setData(0, ROLE_KEY, entry.key)
                item.setFlags(
                    item.flags()
                    | Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEnabled
                )
                item.setCheckState(
                    0,
                    Qt.CheckState.Checked
                    if self._is_visible(entry.key)
                    else Qt.CheckState.Unchecked,
                )
                item.setCheckState(
                    3,
                    Qt.CheckState.Checked
                    if self._prefs.is_favorite(entry.key)
                    else Qt.CheckState.Unchecked,
                )
                if entry.default_hidden:
                    tip = (
                        f"Material do catálogo sem perfil de forno: {entry.material}\n"
                        f"Família: {entry.family}\n"
                        f"Aplicação: {entry.application}\n"
                        f"Origem: {entry.source}\n"
                        "Oculto por padrão: marque para exibir no combo e nos atalhos da peça."
                    )
                else:
                    tip = (
                        f"Perfil: {entry.name}\n"
                        f"Material: {entry.material}\n"
                        f"Família: {entry.family}\n"
                        f"Aplicação: {entry.application}\n"
                        f"Origem: {entry.source}"
                        + (f"\nArquivo: {entry.filename}" if entry.filename else "")
                    )
                item.setToolTip(0, tip)
                self._items_by_key[entry.key] = item
                self._style_item(entry.key)
        finally:
            self.tree.blockSignals(False)
            self._updating = False

    def _is_visible(self, key: str) -> bool:
        entry = self._entry_for(key)
        return self._prefs.is_visible(
            key,
            default_hidden=bool(entry and entry.default_hidden),
        )

    def _style_item(self, key: str) -> None:
        item = self._items_by_key.get(key)
        if item is None:
            return
        hidden = not self._is_visible(key)
        favorite = self._prefs.is_favorite(key)
        color = QColor("#5d7186") if hidden else QColor("#e3ebf3")
        item.setForeground(0, color)
        item.setForeground(1, color)
        item.setForeground(2, color)
        font = item.font(0)
        font.setBold(favorite)
        item.setFont(0, font)
        item.setFont(3, font)
        if favorite:
            item.setText(3, "★")
        else:
            item.setText(3, "")

    # ---- interação -----------------------------------------------------------
    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._updating:
            return
        key = item.data(0, ROLE_KEY)
        if not isinstance(key, str) or key not in self._items_by_key:
            return
        entry = self._entry_for(key)
        default_hidden = bool(entry and entry.default_hidden)
        if column == 0:
            visible = item.checkState(0) == Qt.CheckState.Checked
            self._prefs.set_visible(key, visible, default_hidden=default_hidden)
            self._updating = True
            try:
                if not visible:
                    item.setCheckState(3, Qt.CheckState.Unchecked)
            finally:
                self._updating = False
        elif column == 3:
            favorite = item.checkState(3) == Qt.CheckState.Checked
            self._prefs.set_favorite(
                key,
                favorite,
                default_hidden=default_hidden,
            )
            self._updating = True
            try:
                if favorite:
                    item.setCheckState(0, Qt.CheckState.Checked)
            finally:
                self._updating = False
        self._style_item(key)
        self._apply_filter()
        self._update_summary()

    def set_visible(self, key: str, visible: bool) -> None:
        """API programática usada também pelos testes."""
        entry = self._entry_for(key)
        if key not in self._items_by_key or entry is None:
            return
        self._prefs.set_visible(
            key,
            visible,
            default_hidden=bool(entry.default_hidden),
        )
        self._sync_items_from_prefs()
        self._apply_filter()
        self._update_summary()

    def set_favorite(self, key: str, favorite: bool) -> None:
        entry = self._entry_for(key)
        if key not in self._items_by_key or entry is None:
            return
        self._prefs.set_favorite(
            key,
            favorite,
            default_hidden=bool(entry.default_hidden),
        )
        self._sync_items_from_prefs()
        self._apply_filter()
        self._update_summary()

    def restore_defaults(self) -> None:
        self._prefs.reset_defaults()
        self._sync_items_from_prefs()
        self._apply_filter()
        self._update_summary()

    def _sync_items_from_prefs(self) -> None:
        self._updating = True
        self.tree.blockSignals(True)
        try:
            for key, item in self._items_by_key.items():
                item.setCheckState(
                    0,
                    Qt.CheckState.Checked
                    if self._is_visible(key)
                    else Qt.CheckState.Unchecked,
                )
                item.setCheckState(
                    3,
                    Qt.CheckState.Checked
                    if self._prefs.is_favorite(key)
                    else Qt.CheckState.Unchecked,
                )
                self._style_item(key)
        finally:
            self.tree.blockSignals(False)
            self._updating = False

    def _batch_set_visible(self, visible: bool) -> None:
        for key in self._matching_keys:
            entry = self._entry_for(key)
            if entry is None:
                continue
            self._prefs.set_visible(
                key,
                visible,
                default_hidden=bool(entry.default_hidden),
            )
        self._sync_items_from_prefs()
        self._apply_filter()
        self._update_summary()

    def _matches_filter(self, key: str, tokens: list[str]) -> bool:
        entry = self._entry_for(key)
        if entry is None:
            return False
        mode = str(self.filter_combo.currentData() or "all")
        visible = self._is_visible(key)
        if mode == "visible" and not visible:
            return False
        if mode == "hidden" and visible:
            return False
        if mode == "favorite" and not self._prefs.is_favorite(key):
            return False
        if tokens:
            haystack = _fold(
                " ".join(
                    (
                        entry.name,
                        entry.material,
                        entry.family,
                        entry.application,
                        entry.source,
                        entry.filename,
                    )
                )
            )
            if not all(token in haystack for token in tokens):
                return False
        return True

    def _entry_for(self, key: str) -> ProfileManagerEntry | None:
        for entry in self._entries:
            if entry.key == key:
                return entry
        return None

    def _apply_filter(self, *_args: Any) -> None:
        tokens = _fold(self.search_edit.text()).split() if hasattr(self, "search_edit") else []
        matching: list[str] = []
        for key, item in self._items_by_key.items():
            visible = self._matches_filter(key, tokens)
            item.setHidden(not visible)
            if visible:
                matching.append(key)
        self._matching_keys = matching
        # Esconde grupos sem filhos visíveis.
        for group in reversed(self._groups):
            has_visible_child = any(
                not group.child(i).isHidden() for i in range(group.childCount())
            )
            group.setHidden(not has_visible_child)
            if has_visible_child and (tokens or self.filter_combo.currentData() != "all"):
                group.setExpanded(True)
        self._update_summary()

    def _update_summary(self) -> None:
        total = len(self._entries)
        visible = sum(1 for key in self._items_by_key if self._is_visible(key))
        favorites = sum(1 for key in self._items_by_key if self._prefs.is_favorite(key))
        hidden = total - visible
        shown = len(self._matching_keys)
        text = (
            f"{visible} de {total} na lista principal · {favorites} favorito(s) · "
            f"{hidden} oculto(s)."
        )
        if shown != total:
            text += f" Exibindo {shown} de {total} (filtro/busca ativos)."
        self.summary_label.setText(text)

    # ---- resultado -----------------------------------------------------------
    def preferences(self) -> ProfileListPreferences:
        return self._prefs.copy()

    def item_for_key(self, key: str) -> QTreeWidgetItem | None:
        return self._items_by_key.get(key)

    def shown_keys(self) -> list[str]:
        return list(self._matching_keys)

    def accept(self) -> None:
        super().accept()
