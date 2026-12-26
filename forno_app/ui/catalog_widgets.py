"""Widgets do catálogo aberto: seletor guiado e árvore de taxonomia.

Ambos são derivados de ``core/catalog.py`` e ``core/taxonomy.py`` e não fazem
nenhuma chamada de rede. A árvore sinaliza incompatibilidades da peça sem
esconder ou bloquear perfis (os filtros cruzados são informativos).
"""

from __future__ import annotations

import unicodedata
from typing import Any, Collection, Mapping

from PySide6.QtCore import QPoint, Qt, Signal, Slot
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.catalog import (
    MATERIAL_FAMILY_LABELS_PT,
    MATERIAL_FAMILY_ORDER,
    CatalogEntry,
    OpenCatalog,
)
from ..core.profile import Profile
from ..core.taxonomy import (
    Compatibility,
    PieceState,
    ProfileLeaf,
    TaxonomyTree,
    check_compatibility,
    guided_options,
)

ROLE_KIND = Qt.ItemDataRole.UserRole
ROLE_DATA = Qt.ItemDataRole.UserRole + 1

SEVERITY_COLORS = {
    "ok": "#51cf66",
    "atencao": "#ffd43b",
    "incompativel": "#ff6b6b",
}


def _fold(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.lower().split())


def _profile_process_metadata_text(profile: Profile | None) -> str:
    """Resumo textual dos metadados opcionais de processo do perfil."""
    if profile is None:
        return ""
    parts: list[str] = []
    medium = getattr(profile, "cooling_medium", None)
    if medium:
        parts.append(f"meio de resfriamento: {medium}")
    atmosphere = getattr(profile, "atmosphere", None)
    if atmosphere:
        parts.append(f"atmosfera: {atmosphere}")
    rule = getattr(profile, "soak_rule_min_per_mm", None)
    if rule is not None:
        parts.append(f"regra de patamar: {float(rule):g} min/mm")
    return "; ".join(parts)


def _configure_combo(combo: QComboBox, min_chars: int = 10) -> None:
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(min_chars)
    combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    combo.setMinimumWidth(70)


class GuidedProfileSelector(QWidget):
    """Seletor em 4 etapas: Finalidade → Processo → Liga → Perfil recomendado."""

    applyRequested = Signal(str, str)  # profile_file, profile_name
    manageProfilesRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._catalog: OpenCatalog | None = None
        self._profiles: dict[str, Profile] = {}
        self._piece = PieceState()
        self._rebuilding = False
        self._excluded_profile_files: set[str] = set()
        self._hidden_count = 0

        self.setObjectName("guidedProfileSelector")
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setVerticalSpacing(4)
        layout.setHorizontalSpacing(6)

        self.step_labels: dict[str, QLabel] = {}
        self.purpose_combo = QComboBox()
        self.process_combo = QComboBox()
        self.material_combo = QComboBox()
        self.profile_combo = QComboBox()
        for key, label, combo in (
            ("purpose", "1. Finalidade:", self.purpose_combo),
            ("process", "2. Processo:", self.process_combo),
            ("material", "3. Liga:", self.material_combo),
            ("profile", "4. Perfil recomendado:", self.profile_combo),
        ):
            lbl = QLabel(label)
            lbl.setStyleSheet("color: #8ea1b5; font-size: 11px; font-weight: 600;")
            self.step_labels[key] = lbl
            _configure_combo(combo, 12)
            combo.setToolTip(
                "Seleção guiada pelo catálogo aberto (valores indicativos; "
                "confirme em norma/fabricante)."
            )
        self.purpose_combo.setToolTip("Etapa 1: finalidade/aplicação do tratamento.")
        self.process_combo.setToolTip("Etapa 2: processo/tratamento compatível com a finalidade.")
        self.material_combo.setToolTip("Etapa 3: liga do catálogo aberto.")
        self.profile_combo.setToolTip(
            "Etapa 4: perfil recomendado; duplo clique na árvore também carrega o perfil."
        )
        layout.addWidget(self.step_labels["purpose"], 0, 0)
        layout.addWidget(self.purpose_combo, 0, 1)
        layout.addWidget(self.step_labels["process"], 1, 0)
        layout.addWidget(self.process_combo, 1, 1)
        layout.addWidget(self.step_labels["material"], 2, 0)
        layout.addWidget(self.material_combo, 2, 1)
        layout.addWidget(self.step_labels["profile"], 3, 0)
        layout.addWidget(self.profile_combo, 3, 1)
        layout.setColumnStretch(0, 0)
        layout.setColumnStretch(1, 1)

        self.apply_btn = QPushButton("Aplicar ao perfil e escalonamento")
        self.apply_btn.setToolTip(
            "Seleciona o perfil recomendado, aplica a liga do catálogo e ativa o "
            "escalonamento pela geometria/massa da peça atual."
        )
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self._on_apply_clicked)
        layout.addWidget(self.apply_btn, 4, 0, 1, 2)

        self.info_label = QLabel("Catálogo aberto indisponível.")
        self.info_label.setWordWrap(True)
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
        self.info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info_label.setStyleSheet("color: #8ea1b5; font-size: 11px;")
        layout.addWidget(self.info_label, 5, 0, 1, 2)

        self.provenance_label = QLabel("")
        self.provenance_label.setWordWrap(True)
        self.provenance_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.provenance_label.setStyleSheet("color: #4fd1c5; font-size: 11px;")
        layout.addWidget(self.provenance_label, 6, 0, 1, 2)

        self.manage_btn = QPushButton("Gerenciar perfis…")
        self.manage_btn.setToolTip(
            "Todos os perfis estão ocultos na lista principal — reexiba os perfis "
            "desejados sem apagar arquivos."
        )
        self.manage_btn.setVisible(False)
        self.manage_btn.clicked.connect(self.manageProfilesRequested.emit)
        layout.addWidget(self.manage_btn, 7, 0, 1, 2)

        self.purpose_combo.currentIndexChanged.connect(self._on_purpose_changed)
        self.process_combo.currentIndexChanged.connect(self._on_process_changed)
        self.material_combo.currentIndexChanged.connect(self._on_material_changed)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)

    # ---- dados ---------------------------------------------------------------
    def set_catalog(
        self,
        catalog: OpenCatalog | None,
        profiles: Mapping[str, Profile] | None = None,
        piece: PieceState | None = None,
        *,
        selected_profile_file: str | None = None,
        exclude_profile_files: Collection[str] | None = None,
        hidden_count: int = 0,
    ) -> None:
        self._catalog = catalog
        self._profiles = dict(profiles or {})
        self._excluded_profile_files = {
            str(name).strip()
            for name in (exclude_profile_files or ())
            if str(name).strip()
        }
        self._hidden_count = int(hidden_count or 0)
        if piece is not None:
            self._piece = piece
        if catalog is None:
            self._rebuilding = True
            try:
                for combo in (
                    self.purpose_combo,
                    self.process_combo,
                    self.material_combo,
                    self.profile_combo,
                ):
                    combo.clear()
            finally:
                self._rebuilding = False
            self.apply_btn.setEnabled(False)
            self.info_label.setText("Catálogo aberto indisponível (dataset local ausente/inválido).")
            self.provenance_label.setText("")
            self.manage_btn.setVisible(False)
            return

        previous = self._selected_meta()
        if selected_profile_file:
            previous["profile_file"] = selected_profile_file
            entry = catalog.entry_for_profile_file(selected_profile_file)
            if entry is not None:
                # Posiciona o wizard no caminho do perfil atualmente carregado.
                previous.update(
                    {
                        "purpose_id": entry.purpose_id,
                        "process_id": entry.process_id,
                        "material_id": entry.material_id,
                        "profile_file": entry.profile_file,
                    }
                )
        self._rebuilding = True
        try:
            self.purpose_combo.blockSignals(True)
            self.process_combo.blockSignals(True)
            self.material_combo.blockSignals(True)
            self.profile_combo.blockSignals(True)
            self.purpose_combo.clear()
            purpose_options = guided_options(
                catalog, exclude_profile_files=self._excluded_profile_files
            )
            for purpose in purpose_options.purposes:
                self.purpose_combo.addItem(purpose.name, purpose.id)
            pref_purpose = previous.get("purpose_id")
            if pref_purpose:
                idx = self.purpose_combo.findData(pref_purpose)
                if idx >= 0:
                    self.purpose_combo.setCurrentIndex(idx)
            if self.purpose_combo.currentIndex() < 0 and self.purpose_combo.count():
                self.purpose_combo.setCurrentIndex(0)
            self._populate_processes(previous)
        finally:
            for combo in (
                self.purpose_combo,
                self.process_combo,
                self.material_combo,
                self.profile_combo,
            ):
                combo.blockSignals(False)
            self._rebuilding = False
        self._update_info()
        self._update_manage_button()

    def set_manage_enabled(self, enabled: bool) -> None:
        self.manage_btn.setEnabled(bool(enabled))

    def _update_manage_button(self) -> None:
        show = bool(
            self._catalog is not None
            and self.purpose_combo.count() == 0
            and self._hidden_count > 0
        )
        self.manage_btn.setVisible(show)
        if show:
            self.manage_btn.setText(
                f"Gerenciar perfis… ({self._hidden_count} oculto(s) na lista principal)"
            )

    def update_piece(
        self,
        profiles: Mapping[str, Profile] | None,
        piece: PieceState | None,
    ) -> None:
        if profiles is not None:
            self._profiles = dict(profiles)
        if piece is not None:
            self._piece = piece
        self._update_info()

    def _selected_meta(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "purpose_id": self.purpose_combo.currentData() if hasattr(self, "purpose_combo") else None,
            "process_id": self.process_combo.currentData() if hasattr(self, "process_combo") else None,
            "material_id": self.material_combo.currentData() if hasattr(self, "material_combo") else None,
            "profile_file": None,
        }
        if hasattr(self, "profile_combo"):
            data = self.profile_combo.currentData()
            if isinstance(data, dict):
                info["profile_file"] = data.get("profile_file")
        return info

    def _select_data(self, combo: QComboBox, wanted: Any) -> None:
        if wanted is None:
            return
        idx = combo.findData(wanted)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _populate_processes(self, previous: dict[str, Any] | None = None) -> None:
        catalog = self._catalog
        if catalog is None:
            return
        purpose_id = self.purpose_combo.currentData()
        options = guided_options(
            catalog,
            purpose_id=purpose_id,
            exclude_profile_files=self._excluded_profile_files,
        )
        self.process_combo.clear()
        for process in options.processes:
            self.process_combo.addItem(process.name, process.id)
        if previous:
            self._select_data(self.process_combo, previous.get("process_id"))
        if self.process_combo.currentIndex() < 0 and self.process_combo.count():
            self.process_combo.setCurrentIndex(0)
        self._populate_materials(previous)
        # Notifica a etapa seguinte sem depender do sinal bloqueado durante rebuild.
        self._on_process_changed()

    def _populate_materials(self, previous: dict[str, Any] | None = None) -> None:
        catalog = self._catalog
        if catalog is None:
            return
        purpose_id = self.purpose_combo.currentData()
        process_id = self.process_combo.currentData()
        options = guided_options(
            catalog,
            purpose_id=purpose_id,
            process_id=process_id,
            exclude_profile_files=self._excluded_profile_files,
        )
        self.material_combo.clear()
        by_family: dict[str, list] = {}
        for material in options.materials:
            by_family.setdefault(material.material_family, []).append(material)
        model = self.material_combo.model()
        for family_key in MATERIAL_FAMILY_ORDER:
            materials = by_family.get(family_key) or []
            if not materials:
                continue
            self.material_combo.addItem(
                f"— {MATERIAL_FAMILY_LABELS_PT.get(family_key, family_key)} —", None
            )
            header_idx = self.material_combo.count() - 1
            item = model.item(header_idx) if model is not None and hasattr(model, "item") else None
            if item is not None:
                item.setEnabled(False)
                item.setSelectable(False)
            for material in materials:
                self.material_combo.addItem(material.id, material.id)
                self.material_combo.setItemData(
                    self.material_combo.count() - 1,
                    f"{material.canonical_name}\n"
                    f"Família: {material.material_family_label_pt}\n"
                    f"Aplicação: {material.application_group}",
                    Qt.ItemDataRole.ToolTipRole,
                )
        if previous:
            self._select_data(self.material_combo, previous.get("material_id"))
        if self.material_combo.currentData() is None:
            for idx in range(self.material_combo.count()):
                if self.material_combo.itemData(idx) is not None:
                    self.material_combo.setCurrentIndex(idx)
                    break
        self._populate_profiles(previous)

    def _populate_profiles(self, previous: dict[str, Any] | None = None) -> None:
        catalog = self._catalog
        if catalog is None:
            return
        purpose_id = self.purpose_combo.currentData()
        process_id = self.process_combo.currentData()
        material_id = self.material_combo.currentData()
        options = guided_options(
            catalog,
            purpose_id=purpose_id,
            process_id=process_id,
            material_id=material_id,
            exclude_profile_files=self._excluded_profile_files,
        )
        self.profile_combo.clear()
        for entry in options.entries:
            label = entry.profile_name or entry.profile_file
            self.profile_combo.addItem(label, self._entry_data(entry))
            self.profile_combo.setItemData(
                self.profile_combo.count() - 1,
                f"{entry.entry_id}\n{entry.profile_file}\n{entry.notes}",
                Qt.ItemDataRole.ToolTipRole,
            )
        if previous and previous.get("profile_file"):
            for idx in range(self.profile_combo.count()):
                data = self.profile_combo.itemData(idx)
                if isinstance(data, dict) and data.get("profile_file") == previous["profile_file"]:
                    self.profile_combo.setCurrentIndex(idx)
                    break
        if self.profile_combo.currentIndex() < 0 and self.profile_combo.count():
            self.profile_combo.setCurrentIndex(0)

    @staticmethod
    def _entry_data(entry: CatalogEntry) -> dict[str, Any]:
        return {
            "entry_id": entry.entry_id,
            "profile_id": entry.profile_id,
            "profile_file": entry.profile_file,
            "profile_name": entry.profile_name,
            "material_id": entry.material_id,
            "process_id": entry.process_id,
            "purpose_id": entry.purpose_id,
            "data_source_ref": entry.data_source_ref,
            "taxonomy_path": entry.taxonomy_path,
            "catalog_version": entry.catalog_version,
        }

    # ---- cascata -------------------------------------------------------------
    @Slot(int)
    def _on_purpose_changed(self, _index: int) -> None:
        if self._rebuilding:
            return
        self._rebuilding = True
        try:
            self.process_combo.blockSignals(True)
            self.material_combo.blockSignals(True)
            self.profile_combo.blockSignals(True)
            self._populate_processes(None)
        finally:
            self.process_combo.blockSignals(False)
            self.material_combo.blockSignals(False)
            self.profile_combo.blockSignals(False)
            self._rebuilding = False
        self._update_info()

    @Slot(int)
    def _on_process_changed(self, _index: int = -1) -> None:
        if self._rebuilding:
            return
        self._rebuilding = True
        try:
            self.material_combo.blockSignals(True)
            self.profile_combo.blockSignals(True)
            self._populate_materials(None)
        finally:
            self.material_combo.blockSignals(False)
            self.profile_combo.blockSignals(False)
            self._rebuilding = False
        self._update_info()

    @Slot(int)
    def _on_material_changed(self, _index: int = -1) -> None:
        if self._rebuilding:
            return
        self._rebuilding = True
        try:
            self.profile_combo.blockSignals(True)
            self._populate_profiles(None)
        finally:
            self.profile_combo.blockSignals(False)
            self._rebuilding = False
        self._update_info()

    @Slot(int)
    def _on_profile_changed(self, _index: int = -1) -> None:
        self._update_info()

    # ---- consulta/seleção ----------------------------------------------------
    def selected_profile_file(self) -> str:
        data = self.profile_combo.currentData()
        if isinstance(data, dict):
            return str(data.get("profile_file") or "")
        return ""

    def selected_profile_name(self) -> str:
        data = self.profile_combo.currentData()
        if isinstance(data, dict):
            return str(data.get("profile_name") or "")
        return ""

    def selected_entry_data(self) -> dict[str, Any]:
        data = self.profile_combo.currentData()
        return dict(data) if isinstance(data, dict) else {}

    def select_profile_file(self, profile_file: str) -> bool:
        for idx in range(self.profile_combo.count()):
            data = self.profile_combo.itemData(idx)
            if isinstance(data, dict) and data.get("profile_file") == profile_file:
                self.profile_combo.setCurrentIndex(idx)
                return True
        return False

    def current_compatibility(self) -> Compatibility:
        data = self.selected_entry_data()
        if not data or self._catalog is None:
            return Compatibility("ok", (), ())
        profile = self._profiles.get(str(data.get("profile_file") or ""))
        material = self._catalog.material(str(data.get("material_id") or ""))
        return check_compatibility(
            profile,
            material,
            self._piece,
            process_id=str(data.get("process_id") or ""),
        )

    def _update_info(self) -> None:
        catalog = self._catalog
        data = self.selected_entry_data()
        info = self.current_compatibility()
        self.apply_btn.setEnabled(bool(catalog is not None and self.profile_combo.count() > 0))
        if not data:
            if self._hidden_count:
                self.info_label.setText(
                    f"Nenhum perfil visível para a combinação escolhida "
                    f"({self._hidden_count} oculto(s) na lista principal) — "
                    "abra Gerenciar perfis…"
                )
            else:
                self.info_label.setText("Nenhum perfil para a combinação escolhida.")
            self.info_label.setStyleSheet(
                "color: #ffd43b; font-size: 11px;"
                if self._hidden_count
                else "color: #8ea1b5; font-size: 11px;"
            )
            self.provenance_label.setText("")
            return
        entry = catalog.entry_for_profile_file(data.get("profile_file", "")) if catalog else None
        material = catalog.material(str(data.get("material_id") or "")) if catalog else None
        profile = self._profiles.get(str(data.get("profile_file") or ""))
        if entry is not None and material is not None:
            provenance = (
                f"Origem: catálogo {entry.catalog_version} · "
                f"{material.canonical_name} ({material.id}) · "
                f"Família: {material.material_family_label_pt}"
            )
            if material.is_indicative or material.requires_user_validation:
                provenance += " · indicativo — requer validação do usuário"
            self.provenance_label.setText(provenance)
            self.provenance_label.setToolTip(
                f"Família: {material.material_family_label_pt}\n"
                f"Fonte: {material.source_name}\n"
                f"Referência: {material.standard_ref}\n"
                f"Licença: {material.license}\n"
                f"Notas: {material.notes}\n"
                + "\n".join(f"• {w}" for w in material.safety_warnings)
                + ("\n\nPerfil: " + entry.notes if entry.notes else "")
                + (
                    "\n\nProcesso: " + _profile_process_metadata_text(profile)
                    if _profile_process_metadata_text(profile)
                    else ""
                )
            )
        else:
            self.provenance_label.setText("Fora do catálogo aberto — perfil personalizado sem proveniência catalogada.")
            self.provenance_label.setToolTip("")
        warnings: list[str] = []
        if material is not None and material.safety_warnings:
            warnings.append(material.safety_warnings[0])
        if profile is not None and material is not None and profile.max_target_c > material.temp_max_c:
            warnings.append(
                f"Temperatura-alvo máxima do perfil {profile.max_target_c:g} °C acima da faixa típica "
                f"indicativa ({material.temp_min_c:g}–{material.temp_max_c:g} °C)."
            )
        if info.messages:
            info_text = f"Peça atual: {info.summary_pt()}"
        else:
            info_text = "Peça atual: sem alertas de compatibilidade (regra indicativa)."
        if warnings:
            info_text += (
                f" · ⚠ {len(warnings)} aviso(s) de segurança/validação (detalhes no tooltip)"
            )
        self.info_label.setText(info_text)
        self.info_label.setToolTip(
            ("⚠ " + " | ".join(warnings)) if warnings else "Sem avisos de segurança adicionais."
        )
        color = SEVERITY_COLORS.get(info.severity, "#8ea1b5")
        self.info_label.setStyleSheet(f"color: {color}; font-size: 11px;")

    @Slot()
    def _on_apply_clicked(self) -> None:
        profile_file = self.selected_profile_file()
        profile_name = self.selected_profile_name()
        if profile_file:
            self.applyRequested.emit(profile_file, profile_name)


class CatalogTreeWidget(QWidget):
    """Árvore Processo → Finalidade → Liga/Perfil com busca e atalhos."""

    profileActivated = Signal(str, str)       # profile_file, profile_name (duplo clique)
    applyRequested = Signal(str, str)         # profile_file, profile_name (aplicar + escalar)
    openInEditorRequested = Signal(str, str)   # profile_file, profile_name
    materialActivated = Signal(str)            # material_id (atalho de liga)
    manageProfilesRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("catalogTreeWidget")
        self._leaf_items: dict[str, QTreeWidgetItem] = {}
        self._leaf_info: dict[str, ProfileLeaf] = {}
        self._node_items: list[QTreeWidgetItem] = []
        self._total_leaves = 0
        self._hidden_count = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        search_row = QHBoxLayout()
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.setSpacing(4)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Buscar liga, processo, finalidade ou perfil…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setToolTip(
            "Filtra a árvore por texto. A busca não altera o perfil selecionado."
        )
        self.search_edit.textChanged.connect(self._apply_filter)
        search_row.addWidget(self.search_edit, 1)
        self.expand_processes_btn = QPushButton("Processos")
        self.expand_processes_btn.setToolTip("Expandir/recolher por processo (nível 1).")
        self.expand_processes_btn.clicked.connect(self._toggle_process_level)
        self.expand_all_btn = QPushButton("Expandir")
        self.expand_all_btn.setToolTip("Expandir processos e finalidades.")
        self.expand_all_btn.clicked.connect(self.expand_all)
        self.collapse_all_btn = QPushButton("Recolher")
        self.collapse_all_btn.setToolTip("Recolher todos os ramos.")
        self.collapse_all_btn.clicked.connect(self.collapse_all)
        for btn in (self.expand_processes_btn, self.expand_all_btn, self.collapse_all_btn):
            btn.setProperty("variant", "subtle")
            btn.setMinimumWidth(0)
            btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            search_row.addWidget(btn)
        layout.addLayout(search_row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["Processo → Finalidade → Liga / Perfil", "Peça"])
        self.tree.setRootIsDecorated(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setMinimumWidth(0)
        self.tree.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.tree.setMinimumHeight(130)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, self.tree.header().ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, self.tree.header().ResizeMode.ResizeToContents)
        self.tree.currentItemChanged.connect(self._on_current_item_changed)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.tree.customContextMenuRequested.connect(self._open_context_menu)
        layout.addWidget(self.tree, 1)

        self.status_label = QLabel("Catálogo aberto indisponível.")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #8ea1b5; font-size: 11px;")
        layout.addWidget(self.status_label)

        self.detail_label = QLabel("")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail_label.setStyleSheet("color: #4fd1c5; font-size: 11px;")
        layout.addWidget(self.detail_label)

        self.manage_btn = QPushButton("Gerenciar perfis…")
        self.manage_btn.setToolTip(
            "Todos os perfis estão ocultos na lista principal — reexiba os perfis "
            "desejados sem apagar arquivos."
        )
        self.manage_btn.setVisible(False)
        self.manage_btn.clicked.connect(self.manageProfilesRequested.emit)
        layout.addWidget(self.manage_btn)

        self._process_expanded = True
        self._filter_visible_count = 0

    # ---- construção ----------------------------------------------------------
    def set_tree(
        self,
        tree: TaxonomyTree | None,
        *,
        profiles: Mapping[str, Profile] | None = None,
        selected_profile_file: str | None = None,
        hidden_count: int = 0,
    ) -> None:
        self._hidden_count = int(hidden_count or 0)
        self._leaf_items.clear()
        self._leaf_info.clear()
        self._node_items.clear()
        self.tree.blockSignals(True)
        try:
            self.tree.clear()
        finally:
            self.tree.blockSignals(False)
        if tree is None:
            self._total_leaves = 0
            self._hidden_count = 0
            self.status_label.setText("Catálogo aberto indisponível (dataset local ausente/inválido).")
            self.detail_label.setText("")
            self.manage_btn.setVisible(False)
            return

        self._total_leaves = tree.total_leaves
        self._catalog_version = tree.catalog_version
        self._catalog_license = tree.catalog_license
        process_items: list[QTreeWidgetItem] = []
        for process in tree.nodes:
            p_item = QTreeWidgetItem()
            p_item.setText(0, f"{process.name}  ({process.leaf_count})")
            p_item.setData(0, ROLE_KIND, "process")
            p_item.setData(0, ROLE_DATA, {"id": process.id, "name": process.name})
            p_item.setToolTip(
                0,
                f"Processo: {process.name}\n"
                f"Perfis no ramo: {process.leaf_count}",
            )
            for purpose in process.purposes:
                u_item = QTreeWidgetItem(p_item)
                u_item.setText(0, f"{purpose.name}  ({purpose.leaf_count})")
                u_item.setData(0, ROLE_KIND, "purpose")
                u_item.setData(0, ROLE_DATA, {"id": purpose.id, "name": purpose.name})
                u_item.setToolTip(
                    0,
                    f"Finalidade: {purpose.name}\nProcesso: {process.name}\n"
                    f"Perfis: {purpose.leaf_count}",
                )
                for leaf in purpose.leaves:
                    l_item = QTreeWidgetItem(u_item)
                    l_item.setText(0, leaf.label)
                    l_item.setText(1, leaf.compatibility.label_pt)
                    l_item.setData(0, ROLE_KIND, "leaf")
                    l_item.setData(
                        0,
                        ROLE_DATA,
                        {
                            "profile_file": leaf.profile_file,
                            "profile_name": leaf.profile_name,
                            "profile_id": leaf.profile_id,
                            "material_id": leaf.material_id,
                            "process_id": leaf.process_id,
                            "purpose_id": leaf.purpose_id,
                            "taxonomy_path": leaf.taxonomy_path,
                            "provenance_badge": leaf.provenance_badge,
                            "data_source_ref": leaf.data_source_ref,
                            "compatibility_label": leaf.compatibility.label_pt,
                            "compatibility_summary": leaf.compatibility.summary_pt(),
                            "severity": leaf.compatibility.severity,
                            "search_text": self._leaf_haystack(leaf, process.name, purpose.name),
                        },
                    )
                    self._apply_leaf_tooltip(l_item, leaf)
                    self._style_leaf_item(l_item, leaf.compatibility)
                    self._leaf_items[leaf.profile_file] = l_item
                    self._leaf_info[leaf.profile_file] = leaf
                    if leaf.selected:
                        self.tree.setCurrentItem(l_item)
                        l_item.setSelected(True)
            process_items.append(p_item)
            p_item.setExpanded(self._process_expanded)
        self.tree.addTopLevelItems(process_items)
        self._node_items = process_items
        self._apply_filter(self.search_edit.text())
        if selected_profile_file:
            self.select_profile_file(selected_profile_file)
        if not self.search_edit.text().strip():
            self._set_idle_status(tree, len(process_items))
        self._update_manage_button()

    def set_manage_enabled(self, enabled: bool) -> None:
        self.manage_btn.setEnabled(bool(enabled))

    def _update_manage_button(self) -> None:
        show = bool(self._total_leaves == 0 and self._hidden_count > 0)
        self.manage_btn.setVisible(show)
        if show:
            self.manage_btn.setText(
                f"Gerenciar perfis… ({self._hidden_count} oculto(s) na lista principal)"
            )

    def _set_idle_status(self, tree: TaxonomyTree | None = None, process_count: int | None = None) -> None:
        if self._total_leaves == 0 and self._hidden_count:
            self.status_label.setText(
                f"Nenhum perfil visível ({self._hidden_count} oculto(s) na lista principal) — "
                "abra Gerenciar perfis…"
            )
            return
        processes = process_count if process_count is not None else self.tree.topLevelItemCount()
        version = tree.catalog_version if tree is not None else getattr(self, "_catalog_version", "")
        license_text = tree.catalog_license if tree is not None else getattr(self, "_catalog_license", "")
        hidden_note = (
            f" · {self._hidden_count} oculto(s) na lista principal"
            if self._hidden_count
            else ""
        )
        self.status_label.setText(
            f"{self._total_leaves} perfil(is) em {processes} processo(s) · "
            f"catálogo aberto {version} · {license_text}. "
            "Duplo clique carrega o perfil; botão direito abre atalhos (liga/editor)."
            + hidden_note
        )

    @staticmethod
    def _leaf_haystack(leaf: ProfileLeaf, process_name: str, purpose_name: str) -> str:
        parts = [
            process_name,
            purpose_name,
            leaf.label,
            leaf.profile_name,
            leaf.profile_file,
            leaf.profile_id,
            leaf.material_id,
            leaf.material_name,
            leaf.taxonomy_path,
        ]
        if leaf.material is not None:
            parts.extend(leaf.material.aliases)
            parts.append(leaf.material.material_family_label_pt)
        return _fold(" ".join(parts))

    @staticmethod
    def _apply_leaf_tooltip(item: QTreeWidgetItem, leaf: ProfileLeaf) -> None:
        lines = [
            leaf.taxonomy_path,
            leaf.provenance_badge,
            leaf.compatibility.summary_pt(),
        ]
        meta_text = _profile_process_metadata_text(leaf.profile)
        if meta_text:
            lines.append(f"Processo: {meta_text}")
        if leaf.data_source_ref:
            lines.append(f"Fonte: {leaf.data_source_ref}")
        if leaf.material is not None:
            lines.append(f"Família: {leaf.material.material_family_label_pt}")
            lines.append(
                f"Densidade nominal: {leaf.material.nominal_density_kg_m3:g} kg/m³ · "
                f"faixa típica {leaf.material.temp_min_c:g}–{leaf.material.temp_max_c:g} °C"
            )
            for warning in leaf.material.safety_warnings:
                lines.append(f"⚠ {warning}")
        item.setToolTip(0, "\n".join(lines))

    @staticmethod
    def _style_leaf_item(item: QTreeWidgetItem, compat: Compatibility) -> None:
        color = QColor(SEVERITY_COLORS.get(compat.severity, "#a9bccf"))
        item.setForeground(1, QBrush(color))
        if compat.severity == "incompativel":
            font = item.font(1)
            font.setBold(True)
            item.setFont(1, font)

    # ---- filtro textual e expansão ------------------------------------------
    def _leaf_haystack_from_item(self, item: QTreeWidgetItem) -> str:
        data = item.data(0, ROLE_DATA)
        if isinstance(data, dict):
            return str(data.get("search_text") or _fold(item.text(0)))
        return _fold(item.text(0))

    def _apply_filter(self, text: str = "") -> None:
        query = _fold(text)
        tokens = query.split()
        visible_count = 0

        def filter_item(item: QTreeWidgetItem) -> tuple[bool, bool]:
            """Retorna (visível, contém_leaf_visível)."""
            nonlocal visible_count
            kind = item.data(0, ROLE_KIND)
            if kind == "leaf":
                haystack = self._leaf_haystack_from_item(item)
                visible = all(tok in haystack for tok in tokens)
                item.setHidden(not visible)
                if visible:
                    visible_count += 1
                return visible, visible
            child_visible = False
            for i in range(item.childCount()):
                child = item.child(i)
                _vis, has_leaf = filter_item(child)
                child_visible = child_visible or _vis or has_leaf
            # O nó pai é visível se ele mesmo casa com a busca (todos os filhos
            # herdam o nome do processo/finalidade no haystack) ou se tem filho visível.
            own_hay = _fold(item.text(0))
            own_match = bool(tokens) and all(tok in own_hay for tok in tokens)
            visible = child_visible or own_match
            item.setHidden(not visible)
            if visible and tokens:
                item.setExpanded(True)
            return visible, child_visible

        for top_index in range(self.tree.topLevelItemCount()):
            filter_item(self.tree.topLevelItem(top_index))

        self._filter_visible_count = visible_count
        if not tokens:
            if self._total_leaves == 0 and self._hidden_count:
                self._set_idle_status()
            else:
                hidden_note = (
                    f" · {self._hidden_count} oculto(s) na lista principal"
                    if self._hidden_count
                    else ""
                )
                self.status_label.setText(
                    f"{self._total_leaves} perfil(is) no catálogo · duplo clique carrega o perfil; "
                    "botão direito abre atalhos de liga/editor." + hidden_note
                )
        elif visible_count:
            self.status_label.setText(
                f"Busca: {visible_count} de {self._total_leaves} perfil(is) correspondem a '{text.strip()}'."
            )
        else:
            self.status_label.setText(
                f"Nenhum perfil corresponde a '{text.strip()}'."
            )
        if not tokens and self._process_expanded:
            for i in range(self.tree.topLevelItemCount()):
                self.tree.topLevelItem(i).setExpanded(True)

    def expand_all(self) -> None:
        self._process_expanded = True
        self.tree.expandAll()

    def collapse_all(self) -> None:
        self._process_expanded = False
        self.tree.collapseAll()

    @Slot()
    def _toggle_process_level(self) -> None:
        self._process_expanded = not self._process_expanded
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if not item.isHidden():
                item.setExpanded(self._process_expanded)
        if self._process_expanded:
            # Mostra as finalidades (filhos diretos dos processos).
            self.tree.expandToDepth(0)
        else:
            self.tree.collapseAll()
            for i in range(self.tree.topLevelItemCount()):
                self.tree.topLevelItem(i).setExpanded(False)

    # ---- compatibilidade dinâmica -------------------------------------------
    def update_compatibility(
        self,
        profiles: Mapping[str, Profile] | None,
        piece: PieceState | None,
    ) -> None:
        profile_map = dict(profiles or {})
        state = piece or PieceState()
        for profile_file, item in self._leaf_items.items():
            leaf = self._leaf_info.get(profile_file)
            if leaf is None:
                continue
            profile = profile_map.get(profile_file) or leaf.profile
            compat = check_compatibility(profile, leaf.material, state, process_id=leaf.process_id)
            new_leaf = ProfileLeaf(
                label=leaf.label,
                profile_file=leaf.profile_file,
                profile_id=leaf.profile_id,
                profile_name=leaf.profile_name,
                material_id=leaf.material_id,
                material_name=leaf.material_name,
                process_id=leaf.process_id,
                purpose_id=leaf.purpose_id,
                taxonomy_path=leaf.taxonomy_path,
                catalog_version=leaf.catalog_version,
                data_source_ref=leaf.data_source_ref,
                provenance_badge=leaf.provenance_badge,
                compatibility=compat,
                is_catalog_entry=leaf.is_catalog_entry,
                selected=leaf.selected,
                material=leaf.material,
                profile=profile,
            )
            self._leaf_info[profile_file] = new_leaf
            item.setText(1, compat.label_pt)
            data = item.data(0, ROLE_DATA)
            if isinstance(data, dict):
                data["compatibility_label"] = compat.label_pt
                data["compatibility_summary"] = compat.summary_pt()
                data["severity"] = compat.severity
                item.setData(0, ROLE_DATA, data)
            self._apply_leaf_tooltip(item, new_leaf)
            self._style_leaf_item(item, compat)
        current = self.tree.currentItem()
        if current is not None:
            self._on_current_item_changed(current, None)
        if self.search_edit.text().strip():
            self._apply_filter(self.search_edit.text())

    def select_profile_file(self, profile_file: str) -> bool:
        item = self._leaf_items.get(profile_file)
        if item is None:
            return False
        self.tree.blockSignals(True)
        try:
            self.tree.setCurrentItem(item)
            item.setSelected(True)
        finally:
            self.tree.blockSignals(False)
        self._show_leaf_detail(item)
        return True

    def visible_leaf_count(self) -> int:
        return self._filter_visible_count if self.search_edit.text().strip() else self._total_leaves

    # ---- interação -----------------------------------------------------------
    def _leaf_data_for_item(self, item: QTreeWidgetItem | None) -> dict[str, Any] | None:
        if item is None:
            return None
        if item.data(0, ROLE_KIND) != "leaf":
            return None
        data = item.data(0, ROLE_DATA)
        return dict(data) if isinstance(data, dict) else None

    def _show_leaf_detail(self, item: QTreeWidgetItem) -> None:
        data = self._leaf_data_for_item(item)
        if not data:
            kind = item.data(0, ROLE_KIND)
            node = item.data(0, ROLE_DATA)
            name = node.get("name", "") if isinstance(node, dict) else item.text(0)
            if kind == "process":
                self.detail_label.setText(f"Processo selecionado: {name} (expanda para finalidades/ligas).")
            elif kind == "purpose":
                self.detail_label.setText(f"Finalidade selecionada: {name} (expanda para ligas/perfis).")
            else:
                self.detail_label.setText("")
            return
        leaf = self._leaf_info.get(str(data.get("profile_file") or ""))
        if leaf is None:
            self.detail_label.setText(str(data.get("provenance_badge") or ""))
            return
        warnings = leaf.material.safety_warnings if leaf.material is not None else ()
        family_text = (
            f"Família: {leaf.material.material_family_label_pt}\n"
            if leaf.material is not None
            else ""
        )
        text = (
            f"{leaf.taxonomy_path}\n"
            f"{family_text}"
            f"{leaf.provenance_badge}\n"
            f"Compatibilidade da peça: {leaf.compatibility.summary_pt()}"
        )
        meta_text = _profile_process_metadata_text(leaf.profile)
        if meta_text:
            text += f"\nProcesso: {meta_text}"
        tooltip_lines = [text]
        if warnings:
            text += f"\n⚠ {len(warnings)} aviso(s) de segurança/validação (veja no tooltip)"
            tooltip_lines.extend(f"• {w}" for w in warnings)
        self.detail_label.setText(text)
        self.detail_label.setToolTip("\n".join(tooltip_lines))

    @Slot(QTreeWidgetItem, QTreeWidgetItem)
    def _on_current_item_changed(
        self,
        current: QTreeWidgetItem | None,
        _previous: QTreeWidgetItem | None,
    ) -> None:
        if current is None:
            self.detail_label.setText("")
            return
        self._show_leaf_detail(current)

    @Slot(QTreeWidgetItem, int)
    def _on_item_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        data = self._leaf_data_for_item(item)
        if not data:
            item.setExpanded(not item.isExpanded())
            return
        self.profileActivated.emit(
            str(data.get("profile_file") or ""),
            str(data.get("profile_name") or ""),
        )

    @Slot(QPoint)
    def _open_context_menu(self, pos: QPoint) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        data = self._leaf_data_for_item(item)
        menu = QMenu(self.tree)
        if data:
            profile_file = str(data.get("profile_file") or "")
            profile_name = str(data.get("profile_name") or "")
            material_id = str(data.get("material_id") or "")
            act_load = menu.addAction("Carregar perfil (duplo clique)")
            act_scale = menu.addAction("Aplicar perfil + escalonamento")
            act_editor = menu.addAction("Abrir no editor de perfis")
            menu.addSeparator()
            act_material = menu.addAction(f"Usar liga {material_id} (atalho)")
            chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
            if chosen is act_load:
                self.profileActivated.emit(profile_file, profile_name)
            elif chosen is act_scale:
                self.applyRequested.emit(profile_file, profile_name)
            elif chosen is act_editor:
                self.openInEditorRequested.emit(profile_file, profile_name)
            elif chosen is act_material:
                self.materialActivated.emit(material_id)
            return
        kind = item.data(0, ROLE_KIND)
        if kind in ("process", "purpose"):
            act_expand = menu.addAction("Expandir este ramo")
            act_collapse = menu.addAction("Recolher este ramo")
            act_filter = menu.addAction("Filtrar por este nome")
            chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
            if chosen is act_expand:
                item.setExpanded(True)
                # Também expande descendentes diretos.
                for i in range(item.childCount()):
                    item.child(i).setExpanded(True)
            elif chosen is act_collapse:
                item.setExpanded(False)
            elif chosen is act_filter:
                node = item.data(0, ROLE_DATA)
                if isinstance(node, dict):
                    self.search_edit.setText(str(node.get("name") or ""))
