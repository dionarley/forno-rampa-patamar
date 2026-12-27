"""Editor de perfis Ramp/Soak (tabela editável + validação + prévia teórica)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import copy

from ..core.catalog import (
    MATERIAL_FAMILY_LABELS_PT,
    MATERIAL_FAMILY_ORDER,
    OpenCatalog,
    default_catalog,
)
from ..core.geometry import (
    MATERIAL_APPLICATION_LABELS_PT,
    MATERIAL_APPLICATION_ORDER,
    WorkpieceSpec,
    normalize_material_key,
)
from ..core.load_profiles import LoadGainProfile
from ..core.profile import PROFILE_SCHEMA_VERSION, Profile, RateUnit, Segment
from ..core.profile_scaler import (
    SCALING_PRESET_LABELS_PT,
    ScalingPolicy,
    detect_scaling_preset,
    estimate_profile_duration_s,
    format_duration_pt,
    format_hours_minutes,
    scale_profile,
    scaling_preset_policy,
)
from ..storage.profile_store import ProfileStore

COL_NAME = 0
COL_TARGET = 1
COL_RATE = 2
COL_SOAK = 3
COL_CONTROLLED = 4
COL_COOL_RATE = 5
COL_COOL_END = 6
COL_SCALE = 7
COL_DELAY = 8

SEGMENT_COLORS = ["#4da3ff", "#51cf66", "#ff922b", "#c084fc", "#22d3ee", "#f472b6"]


def _fmt_number(value: float, decimals: int = 3) -> str:
    if not math.isfinite(value):
        return ""
    text = f"{value:.{decimals}f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def _parse_number(text: str) -> float:
    cleaned = text.strip().replace(",", ".")
    if not cleaned:
        raise ValueError("valor vazio")
    value = float(cleaned)
    if not math.isfinite(value):
        raise ValueError("valor não finito")
    return value


class PreviewPlot(QWidget):
    """Curva teórica do perfil (reutilizada no diálogo e no viewport)."""

    def __init__(
        self,
        profile: Profile | None = None,
        parent: QWidget | None = None,
        adjusted_segments: list[int] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setMinimumSize(360, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._profile: Profile | None = None
        self._adjusted: set[int] = set()
        self._points: list[tuple[float, float, int]] = []
        self.set_profile(profile, adjusted_segments=adjusted_segments)

    def set_profile(
        self,
        profile: Profile | None,
        adjusted_segments: list[int] | None = None,
    ) -> None:
        """Atualiza a curva exibida (``None`` mostra a mensagem de vazio)."""
        self._profile = profile
        self._adjusted = set(adjusted_segments or [])
        try:
            segments = getattr(profile, "segments", None)
            if profile is None or not segments:
                self._points = []
            else:
                self._points = list(profile.preview_curve(start_temp_c=25.0, dt_s=15.0))
        except ValueError:
            self._points = []
        self.update()

    @property
    def points(self) -> list[tuple[float, float, int]]:
        return list(self._points)

    @property
    def adjusted_segments(self) -> list[int]:
        return sorted(self._adjusted)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#0b121b"))
        font = QFont(painter.font())
        font.setPointSizeF(8.5)
        painter.setFont(font)

        ml, mr, mt, mb = 64, 24, 28, 38
        plot = QRectF(ml, mt, max(10, self.width() - ml - mr), max(10, self.height() - mt - mb))
        plot_path = QPainterPath()
        plot_path.addRoundedRect(plot, 8, 8)
        painter.fillPath(plot_path, QColor("#080e15"))

        points = self._points
        if not points or self._profile is None:
            painter.setPen(QPen(QColor("#8ea1b5")))
            painter.drawText(
                plot.adjusted(12, 12, -12, -12),
                int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                "Selecione um perfil para ver o preview geral do ciclo",
            )
            painter.setPen(QPen(QColor("#22303f")))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(plot_path)
            painter.end()
            return
        t_max = max(1.0, points[-1][0])
        y_max = max(
            100.0,
            math.ceil(max(self._profile.max_temp_c, max(p[1] for p in points) * 1.05) / 50.0) * 50.0,
        )

        def x_of(t: float) -> float:
            return plot.left() + (t / t_max) * plot.width()

        def y_of(temp: float) -> float:
            return plot.bottom() - max(0.0, min(y_max, temp)) / y_max * plot.height()

        painter.setPen(QPen(QColor("#1b2a3a"), 1))
        for i in range(6):
            y = plot.top() + plot.height() * i / 5.0
            temp = y_max * (5 - i) / 5.0
            painter.setPen(QPen(QColor("#1b2a3a"), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QPen(QColor("#7f96ad")))
            painter.drawText(
                QRectF(0, y - 9, plot.left() - 8, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{temp:.0f}",
            )
        for i in range(7):
            tv = t_max * i / 6.0
            x = x_of(tv)
            painter.setPen(QPen(QColor("#1b2a3a"), 1))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QPen(QColor("#7f96ad")))
            if t_max >= 3600:
                label = format_hours_minutes(tv, zero="0h")
            elif t_max >= 120:
                label = f"{tv / 60.0:.0f}min"
            else:
                label = f"{tv:.0f}s"
            painter.drawText(
                QRectF(x - 40, plot.bottom() + 6, 80, 18),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                label,
            )

        # Curva por segmento
        for idx in range(len(self._profile.segments)):
            seg_points = [(t, sp) for t, sp, sidx in points if sidx == idx]
            if len(seg_points) < 2:
                continue
            color = QColor("#ffd43b" if idx in self._adjusted else SEGMENT_COLORS[idx % len(SEGMENT_COLORS)])
            pen = QPen(color, 3.0 if idx in self._adjusted else 2.2)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            path.moveTo(x_of(seg_points[0][0]), y_of(seg_points[0][1]))
            for t, sp in seg_points[1:]:
                path.lineTo(x_of(t), y_of(sp))
            painter.drawPath(path)

        # Marcadores de segmento (● = ajustado pela geometria/massa)
        last_seg = None
        for t, sp, sidx in points:
            if sidx != last_seg:
                if last_seg is not None:
                    x = x_of(t)
                    painter.setPen(QPen(QColor("#4d6075"), 1, Qt.PenStyle.DashLine))
                    painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
                    painter.setPen(QPen(QColor("#b6c6d8")))
                    suffix = " ●" if last_seg in self._adjusted else ""
                    painter.drawText(QPointF(x + 3, plot.top() + 12), f"Seg {sidx + 1}{suffix}")
                last_seg = sidx

        painter.setPen(QPen(QColor("#8ea1b5")))
        painter.drawText(QRectF(6, 4, 200, 18), Qt.AlignmentFlag.AlignLeft, "Temperatura (°C)")
        painter.setPen(QPen(QColor("#22303f")))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(plot_path)
        painter.end()


class ProfilePreviewDialog(QDialog):
    def __init__(self, profile: Profile, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Prévia da curva — {profile.name}")
        self.resize(760, 600)
        layout = QVBoxLayout(self)
        try:
            result = scale_profile(profile)
        except ValueError as exc:
            result = None
            error_text = f"<span style='color:#ff8787;'>Prévia sem escalonamento: {exc}</span>"
        else:
            error_text = ""
        shown = result.profile if result is not None else profile
        adjusted = result.adjusted_segments if result is not None else []
        summary = QLabel(self._summary_text(shown, result, error_text))
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(summary)
        layout.addWidget(PreviewPlot(shown, self, adjusted_segments=adjusted), 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

    @staticmethod
    def _summary_text(profile: Profile, result=None, error_text: str = "") -> str:
        start = 25.0
        lines = [f"<b>{profile.name}</b> — {profile.material or 'material não informado'} — T<sub>máx</sub> {profile.max_temp_c:g} °C"]
        if error_text:
            lines.append(error_text)
        if profile.workpiece is not None:
            lines.append(f"Peça: {profile.workpiece.summary_pt()}")
        adjusted = set(result.adjusted_segments) if result is not None else set()
        for i, seg in enumerate(profile.segments):
            prev = start if i == 0 else profile.segments[i - 1].target_c
            rate_s = seg.ramp_rate_c_h / 3600.0
            ramp_s = abs(seg.target_c - prev) / rate_s if rate_s > 0 else 0.0
            delay = max(0.0, float(getattr(seg, "soak_delay_min", 0.0)))
            soak_s = (seg.soak_min + delay) * 60.0 if seg.soak_min > 0 else 0.0
            extra = ""
            if i == len(profile.segments) - 1 and seg.controlled_cooling:
                cool_s = abs(seg.target_c - seg.cooling_end_c) / (seg.cooling_rate_c_h / 3600.0)
                extra = f" + resfriamento controlado {cool_s / 60.0:.0f} min até {seg.cooling_end_c:g} °C"
            mark = " <span style='color:#ff922b;'><b>● ajustado</b></span>" if i in adjusted else ""
            delay_txt = f" + atraso {delay:g} min" if delay > 0 else ""
            mode_txt = " [geometria]" if getattr(seg, "scale_mode", "fixed") == "geometry" else " [fixo]"
            lines.append(
                f"Seg {i + 1} — {seg.name}: {prev:g}→{seg.target_c:g} °C a {seg.ramp_rate_c_h:g} °C/h "
                f"({ramp_s / 60.0:.1f} min) + patamar {seg.soak_min:g} min{delay_txt}{mode_txt}{extra}{mark}"
            )
        duration = format_duration_pt(estimate_profile_duration_s(profile, start))
        lines.append(f"<b>Duração estimada das fases controladas: {duration}</b>")
        if result is not None and result.changed_diffs:
            lines.append("<b>Ajustes aplicados (valor base → ajustado):</b>")
            for d in result.changed_diffs:
                lines.append(f"• {d.format_pt()}")
        if result is not None and result.quench_alert:
            lines.append(f"<span style='color:#ff8787;'><b>⚠ {result.quench_alert}</b></span>")
        return "<br>".join(lines)


class ProfileEditorWidget(QWidget):
    profileSaved = Signal(object)

    def __init__(self, store: ProfileStore | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self._unit = RateUnit.C_PER_H
        self._loading = False
        self._workpiece: WorkpieceSpec | None = None
        self._scaling_policy: ScalingPolicy = ScalingPolicy()
        self._gain_profiles: list[LoadGainProfile] = []
        self._carburizing = None
        self._catalog: OpenCatalog | None = None
        self._profiles_by_file: dict[str, Profile] = {}
        self._blank_new_profile = True
        self.last_saved_path: Path | None = None
        self._build_ui()
        try:
            catalog = default_catalog()
        except Exception:
            catalog = None
        self.set_catalog(catalog, {})
        self.new_profile_for_material("SAE 4140")

    # ---- construção da UI ---------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 6)
        root.setSpacing(8)

        # Dados gerais
        info_box = QGroupBox("Perfil")
        grid = QGridLayout(info_box)
        self.name_edit = QLineEdit("Novo perfil")
        self.desc_edit = QLineEdit()
        self.material_combo = QComboBox()
        self.material_combo.setEditable(True)
        self.material_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.material_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.material_combo.setMinimumContentsLength(14)
        self.material_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.material_combo.setToolTip(
            "Material do perfil. Escolha um dos materiais do catálogo aberto "
            "(agrupados por família/aplicação) ou digite um nome personalizado."
        )
        # Alias compatível com código/testes que acessavam o campo de texto.
        self.material_edit = self.material_combo.lineEdit()
        self.material_combo.currentTextChanged.connect(self._on_material_text_changed)
        self.max_temp_spin = QDoubleSpinBox()
        self.max_temp_spin.setRange(50.0, 1200.0)
        self.max_temp_spin.setDecimals(1)
        self.max_temp_spin.setSingleStep(10.0)
        self.max_temp_spin.setSuffix(" °C")
        self.max_temp_spin.setValue(1100.0)
        self.unit_combo = QComboBox()
        self.unit_combo.addItem("°C/h", RateUnit.C_PER_H)
        self.unit_combo.addItem("°C/min", RateUnit.C_PER_MIN)
        self.unit_combo.currentIndexChanged.connect(self._on_unit_changed)

        grid.addWidget(QLabel("Nome:"), 0, 0)
        grid.addWidget(self.name_edit, 0, 1, 1, 2)
        grid.addWidget(QLabel("Material:"), 1, 0)
        grid.addWidget(self.material_combo, 1, 1, 1, 2)
        grid.addWidget(QLabel("Descrição:"), 2, 0)
        grid.addWidget(self.desc_edit, 2, 1, 1, 2)
        grid.addWidget(QLabel("Temp. máx. do perfil:"), 3, 0)
        grid.addWidget(self.max_temp_spin, 3, 1)
        grid.addWidget(QLabel("Unidade das taxas:"), 4, 0)
        grid.addWidget(self.unit_combo, 4, 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        root.addWidget(info_box)

        # Metadados do material do catálogo aberto + ações de perfil por material.
        material_box = QGroupBox("Material do catálogo aberto")
        material_layout = QGridLayout(material_box)
        self.material_meta_label = QLabel("")
        self.material_meta_label.setWordWrap(True)
        self.material_meta_label.setTextFormat(Qt.TextFormat.PlainText)
        self.material_meta_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.material_meta_label.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        material_layout.addWidget(self.material_meta_label, 0, 0, 1, 3)
        self.material_warnings_label = QLabel("")
        self.material_warnings_label.setWordWrap(True)
        self.material_warnings_label.setTextFormat(Qt.TextFormat.PlainText)
        self.material_warnings_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.material_warnings_label.setStyleSheet("color: #ffd43b; font-size: 11px;")
        material_layout.addWidget(self.material_warnings_label, 1, 0, 1, 3)

        material_layout.addWidget(QLabel("Perfis existentes:"), 2, 0)
        self.existing_profile_combo = QComboBox()
        self.existing_profile_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.existing_profile_combo.setMinimumContentsLength(12)
        self.existing_profile_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.existing_profile_combo.setToolTip(
            "Perfis do repositório associados ao material selecionado."
        )
        material_layout.addWidget(self.existing_profile_combo, 2, 1)
        self.load_existing_btn = QPushButton("Carregar perfil existente")
        self.load_existing_btn.setToolTip(
            "Carrega no editor o perfil existente selecionado para este material."
        )
        self.load_existing_btn.clicked.connect(self._on_load_existing_profile)
        material_layout.addWidget(self.load_existing_btn, 2, 2)

        self.create_new_btn = QPushButton("Criar novo perfil para este material")
        self.create_new_btn.setToolTip(
            "Abre o editor em branco apenas com a identidade do material; "
            "não sugere temperaturas, taxas nem patamares."
        )
        self.create_new_btn.clicked.connect(self._on_create_new_profile)
        material_layout.addWidget(self.create_new_btn, 3, 0, 1, 3)
        material_layout.setColumnStretch(1, 1)
        root.addWidget(material_box)

        # Escalonamento pela geometria/massa (política gravada no JSON)
        scaling_box = QGroupBox("Escalonamento pela geometria/massa")
        scaling_layout = QGridLayout(scaling_box)
        self.scaling_enabled_check = QCheckBox("Escalonar segmentos marcados como 'Geometria' pela peça do perfil")
        self.scaling_enabled_check.setToolTip(
            "Gravado em scaling_policy.enabled. Na execução, a Visão geral pode escalar "
            "todos os segmentos nesta sessão sem alterar este arquivo."
        )
        scaling_layout.addWidget(self.scaling_enabled_check, 0, 0, 1, 4)
        scaling_layout.addWidget(QLabel("Preset:"), 1, 0)
        self.scaling_preset_combo = QComboBox()
        for _key in ("padrao", "conservador", "rapido", "personalizado"):
            self.scaling_preset_combo.addItem(SCALING_PRESET_LABELS_PT.get(_key, _key), _key)
        self.scaling_preset_combo.setToolTip(
            "Preset da fórmula; editar um parâmetro abaixo volta para 'Personalizado'. "
            "Pisos/tetos e expoentes finos permanecem no JSON (campos não exibidos são preservados)."
        )
        scaling_layout.addWidget(self.scaling_preset_combo, 1, 1)
        self.scaling_all_geometry_btn = QPushButton("Marcar todos os segmentos como Geometria")
        self.scaling_all_geometry_btn.setToolTip(
            "Troca o seletor 'Ajuste' de todas as linhas para 'Geometria'."
        )
        scaling_layout.addWidget(self.scaling_all_geometry_btn, 1, 2, 1, 2)

        def _scaling_spin(decimals: int, suffix: str, value: float, step: float, maximum: float) -> QDoubleSpinBox:
            spin = QDoubleSpinBox()
            spin.setRange(0.0, maximum)
            spin.setDecimals(decimals)
            spin.setSingleStep(step)
            spin.setSuffix(suffix)
            spin.setValue(value)
            spin.setKeyboardTracking(False)
            return spin

        self.scaling_soak_base_spin = _scaling_spin(1, " min", 20.0, 1.0, 480.0)
        self.scaling_soak_per_mm_spin = _scaling_spin(2, " min/mm", 0.0, 0.5, 20.0)
        self.scaling_soak_per_in_spin = _scaling_spin(1, " min/in", 15.0, 1.0, 240.0)
        self.scaling_ramp_cap_spin = _scaling_spin(0, " °C/h", 600.0, 50.0, 6000.0)
        self.scaling_cooling_cap_spin = _scaling_spin(0, " °C/h", 300.0, 50.0, 6000.0)
        self.scaling_delay_spin = _scaling_spin(2, " min/in", 0.0, 0.5, 120.0)
        for row, (label, spin) in enumerate(
            (
                ("Patamar base:", self.scaling_soak_base_spin),
                ("Adicional por mm:", self.scaling_soak_per_mm_spin),
                ("Adicional por pol.:", self.scaling_soak_per_in_spin),
                ("Teto rampa ref.:", self.scaling_ramp_cap_spin),
                ("Teto resfr. ref.:", self.scaling_cooling_cap_spin),
                ("Atraso por pol.:", self.scaling_delay_spin),
            ),
            start=2,
        ):
            scaling_layout.addWidget(QLabel(label), row, 0)
            scaling_layout.addWidget(spin, row, 1)
        scaling_layout.setColumnStretch(1, 1)
        root.addWidget(scaling_box)
        self.scaling_enabled_check.toggled.connect(lambda *_a: self._on_scaling_panel_edited())
        for _spin in (
            self.scaling_soak_base_spin,
            self.scaling_soak_per_mm_spin,
            self.scaling_soak_per_in_spin,
            self.scaling_ramp_cap_spin,
            self.scaling_cooling_cap_spin,
            self.scaling_delay_spin,
        ):
            _spin.valueChanged.connect(self._on_scaling_panel_edited)
        self.scaling_preset_combo.currentIndexChanged.connect(self._on_scaling_preset_changed)
        self.scaling_all_geometry_btn.clicked.connect(self._on_mark_all_geometry_segments)

        # Tabela de segmentos
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(
            [
                "Nome",
                "Alvo (°C)",
                "Taxa rampa (°C/h)",
                "Patamar (min)",
                "Resfr. controlado",
                "Taxa resfr. (°C/h)",
                "Temp. final resfr. (°C)",
                "Ajuste (fixo/geometria)",
                "Atraso patamar (min)",
            ]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 9):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(True)
        self.table.itemChanged.connect(self._on_item_changed)
        root.addWidget(self.table, 1)

        # Botões de linhas (2×2: cabem em painéis estreitos)
        row_buttons = QGridLayout()
        for i, (text, slot) in enumerate(
            (
                ("Adicionar segmento", self._on_add),
                ("Remover selecionado", self._on_remove),
                ("Subir", lambda: self._move_selected(-1)),
                ("Descer", lambda: self._move_selected(1)),
            )
        ):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            row_buttons.addWidget(btn, i // 2, i % 2)
        row_buttons.setColumnStretch(0, 1)
        row_buttons.setColumnStretch(1, 1)
        root.addLayout(row_buttons)

        # Validação e ações
        self.validation_label = QLabel()
        self.validation_label.setWordWrap(True)
        root.addWidget(self.validation_label)

        actions = QGridLayout()
        self.preview_btn = QPushButton("Prévia da curva")
        self.preview_btn.clicked.connect(self._on_preview)
        self.validate_btn = QPushButton("Validar")
        self.validate_btn.clicked.connect(self._on_validate_clicked)
        self.import_btn = QPushButton("Importar JSON...")
        self.import_btn.clicked.connect(self._on_import)
        self.export_btn = QPushButton("Exportar JSON...")
        self.export_btn.clicked.connect(self._on_export)
        self.save_btn = QPushButton("Salvar no repositório")
        self.save_btn.clicked.connect(self._on_save)
        actions.addWidget(self.preview_btn, 0, 0)
        actions.addWidget(self.validate_btn, 0, 1)
        actions.addWidget(self.save_btn, 0, 2)
        actions.addWidget(self.import_btn, 1, 0)
        actions.addWidget(self.export_btn, 1, 1)
        actions.setColumnStretch(0, 1)
        actions.setColumnStretch(1, 1)
        actions.setColumnStretch(2, 1)
        root.addLayout(actions)

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #51cf66;")
        root.addWidget(self.status_label)

    # ---- catálogo aberto e material -------------------------------------------
    def set_catalog(
        self,
        catalog: OpenCatalog | None,
        profiles: Mapping[str, Profile] | None = None,
    ) -> None:
        """Atualiza o catálogo de materiais e os perfis existentes disponíveis."""
        self._catalog = catalog
        self._profiles_by_file = dict(profiles or {})
        current_text = self.material_edit.text().strip() if hasattr(self, "material_edit") else ""
        self._loading = True
        try:
            self.material_combo.blockSignals(True)
            self.material_combo.clear()
            if catalog is not None:
                by_family: dict[str, list[Any]] = {}
                for material in catalog.materials:
                    by_family.setdefault(material.material_family, []).append(material)
                model = self.material_combo.model()
                for family_key in MATERIAL_FAMILY_ORDER:
                    materials = by_family.get(family_key) or []
                    if not materials:
                        continue
                    self.material_combo.addItem(
                        f"— {MATERIAL_FAMILY_LABELS_PT.get(family_key, family_key)} —", None
                    )
                    header = self.material_combo.count() - 1
                    item = model.item(header) if model is not None and hasattr(model, "item") else None
                    if item is not None:
                        item.setEnabled(False)
                        item.setSelectable(False)
                    by_app: dict[str, list[Any]] = {}
                    for material in materials:
                        by_app.setdefault(material.application_group, []).append(material)
                    for app_key in MATERIAL_APPLICATION_ORDER:
                        group = by_app.get(app_key) or []
                        if not group:
                            continue
                        self.material_combo.addItem(
                            f"   {MATERIAL_APPLICATION_LABELS_PT.get(app_key, app_key)}", None
                        )
                        app_header = self.material_combo.count() - 1
                        app_item = (
                            model.item(app_header)
                            if model is not None and hasattr(model, "item")
                            else None
                        )
                        if app_item is not None:
                            app_item.setEnabled(False)
                            app_item.setSelectable(False)
                        for material in sorted(group, key=lambda m: (m.canonical_name.lower(), m.id)):
                            self.material_combo.addItem(material.canonical_name, material.id)
                            idx = self.material_combo.count() - 1
                            self.material_combo.setItemData(
                                idx,
                                f"{material.canonical_name} ({material.id})\n"
                                f"Família: {material.material_family_label_pt}\n"
                                f"Aplicação: {MATERIAL_APPLICATION_LABELS_PT.get(material.application_group, material.application_group)}\n"
                                f"Densidade nominal: {material.nominal_density_kg_m3:g} kg/m³\n"
                                f"Faixa típica indicativa: {material.temp_min_c:g}–{material.temp_max_c:g} °C",
                                Qt.ItemDataRole.ToolTipRole,
                            )
            if current_text:
                self.material_combo.setEditText(current_text)
        finally:
            self.material_combo.blockSignals(False)
            self._loading = False
        self._refresh_material_context()

    def _resolved_material(self):
        catalog = self._catalog
        text = self.material_edit.text().strip() if hasattr(self, "material_edit") else ""
        if catalog is None or not text:
            return None
        return catalog.resolve_material(text)

    def _profile_material_matches(self, profile: Profile, material_text: str, resolved: Any) -> bool:
        profile_material = ""
        if profile.workpiece is not None and getattr(profile.workpiece, "material_liga", ""):
            profile_material = str(profile.workpiece.material_liga).strip()
        if not profile_material:
            profile_material = str(profile.material or "").strip()
        if not profile_material or not material_text:
            return False
        catalog = self._catalog
        if resolved is not None and catalog is not None:
            profile_resolved = catalog.resolve_material(profile_material)
            if profile_resolved is not None:
                return profile_resolved.id == resolved.id
            return normalize_material_key(profile_material) == normalize_material_key(
                resolved.canonical_name
            )
        return normalize_material_key(profile_material) == normalize_material_key(material_text)

    def _on_material_text_changed(self, _text: str) -> None:
        if self._loading:
            return
        self._refresh_material_context()

    def _refresh_existing_profiles(self, material_text: str, resolved: Any) -> None:
        previous_key = self.existing_profile_combo.currentData()
        self.existing_profile_combo.blockSignals(True)
        try:
            self.existing_profile_combo.clear()
            matches: list[tuple[str, Profile]] = []
            for key, profile in self._profiles_by_file.items():
                if not isinstance(profile, Profile):
                    continue
                if self._profile_material_matches(profile, material_text, resolved):
                    matches.append((str(key), profile))
            matches.sort(
                key=lambda item: (
                    str(item[1].name).casefold(),
                    Path(item[0]).name if item[0] and not item[0].startswith("restored:") else item[0],
                )
            )
            for key, profile in matches:
                label = profile.name
                if key and not key.startswith("restored:"):
                    label = f"{profile.name}  ({Path(key).name})"
                self.existing_profile_combo.addItem(label, key)
                self.existing_profile_combo.setItemData(
                    self.existing_profile_combo.count() - 1,
                    f"Arquivo: {Path(key).name if key and not key.startswith('restored:') else 'restaurado/em memória'}\n"
                    f"Material: {profile.material or '—'}\n"
                    f"Segmentos: {len(profile.segments)}\n"
                    f"Temperatura máxima: {profile.max_temp_c:g} °C",
                    Qt.ItemDataRole.ToolTipRole,
                )
            if matches:
                if previous_key is not None:
                    idx = self.existing_profile_combo.findData(previous_key)
                    if idx >= 0:
                        self.existing_profile_combo.setCurrentIndex(idx)
                if self.existing_profile_combo.currentIndex() < 0:
                    self.existing_profile_combo.setCurrentIndex(0)
            else:
                self.existing_profile_combo.addItem(
                    "(sem perfil existente para este material)" if material_text else "(selecione um material)",
                    None,
                )
                model = self.existing_profile_combo.model()
                item = model.item(0) if model is not None and hasattr(model, "item") else None
                if item is not None:
                    item.setEnabled(False)
                    item.setSelectable(False)
                self.existing_profile_combo.setCurrentIndex(0)
            self.load_existing_btn.setEnabled(bool(matches))
            self.create_new_btn.setEnabled(bool(material_text))
        finally:
            self.existing_profile_combo.blockSignals(False)

    def _refresh_material_context(self) -> None:
        text = self.material_edit.text().strip() if hasattr(self, "material_edit") else ""
        resolved = self._resolved_material()
        if resolved is not None:
            app_label = MATERIAL_APPLICATION_LABELS_PT.get(
                resolved.application_group, resolved.application_group
            )
            status = "indicativo — requer validação do usuário"
            if not resolved.is_indicative and resolved.requires_user_validation:
                status = "requer validação do usuário"
            elif not resolved.is_indicative and not resolved.requires_user_validation:
                status = "verificado no catálogo"
            source_short = resolved.source_name
            if len(source_short) > 180:
                source_short = source_short[:177].rstrip() + "…"
            meta = (
                f"Família: {resolved.material_family_label_pt} · Aplicação: {app_label}\n"
                f"Densidade nominal: {resolved.nominal_density_kg_m3:g} kg/m³ · "
                f"Faixa típica: {resolved.temp_min_c:g}–{resolved.temp_max_c:g} °C\n"
                f"Proveniência: catálogo aberto {self._catalog.catalog_version if self._catalog else ''} · "
                f"{resolved.license} · {status}\n"
                f"Fonte: {source_short}"
            )
            self.material_meta_label.setText(meta)
            self.material_meta_label.setToolTip(
                f"Material: {resolved.canonical_name} ({resolved.id})\n"
                f"Família: {resolved.material_family_label_pt}\n"
                f"Aplicação: {app_label}\n"
                f"Densidade nominal: {resolved.nominal_density_kg_m3:g} kg/m³\n"
                f"Faixa típica indicativa: {resolved.temp_min_c:g}–{resolved.temp_max_c:g} °C\n"
                f"Fonte: {resolved.source_name}\n"
                f"Referência: {resolved.standard_ref}\n"
                f"Licença: {resolved.license}\n"
                f"Notas: {resolved.notes}"
            )
            warnings: list[str] = []
            if resolved.material_family == "nonmetal":
                warnings.append(
                    "Material não metálico/vidro: o catálogo aberto não define perfil de "
                    "referência; temperaturas, taxas e patamares não são sugeridos. "
                    "Use dados do fabricante/norma e valide antes de usar."
                )
            warnings.extend(str(w) for w in resolved.safety_warnings if str(w).strip())
            if not warnings:
                warnings.append(
                    "Dados indicativos do catálogo aberto — valide temperaturas, taxas e "
                    "patamares em norma/fabricante antes de usar no forno."
                )
            if resolved.requires_user_validation:
                warnings.append(
                    "Este material exige validação do usuário e das normas aplicáveis; "
                    "o catálogo não certifica o processo."
                )
            self.material_warnings_label.setText("⚠ " + "\n⚠ ".join(warnings))
            self.material_warnings_label.setToolTip("\n".join(f"• {w}" for w in warnings))
        elif text:
            self.material_meta_label.setText(
                "Material fora do catálogo aberto — sem densidade, faixa ou proveniência "
                "catalogada. Dados personalizados exigem validação do usuário."
            )
            self.material_meta_label.setToolTip(self.material_meta_label.text())
            self.material_warnings_label.setText(
                "⚠ Material personalizado: nenhuma temperatura, taxa ou patamar é sugerido "
                "pelo editor; informe e valide todos os valores."
            )
            self.material_warnings_label.setToolTip(self.material_warnings_label.text())
        else:
            self.material_meta_label.setText(
                "Selecione um material do catálogo aberto ou digite um nome personalizado."
            )
            self.material_meta_label.setToolTip("")
            self.material_warnings_label.setText("")
            self.material_warnings_label.setToolTip("")
        self._refresh_existing_profiles(text, resolved)

    def _on_load_existing_profile(self) -> None:
        key = self.existing_profile_combo.currentData()
        if not key:
            return
        profile = self._profiles_by_file.get(str(key))
        if profile is None:
            return
        self.load_profile(profile)

    def _on_create_new_profile(self) -> None:
        material = self.material_edit.text().strip()
        self.new_profile_for_material(material)

    def new_profile_for_material(self, material: str) -> None:
        """Abre o editor em branco apenas com a identidade do material.

        Não preenche temperaturas, taxas, patamares nem segmentos: esses dados
        precisam vir do usuário, do fabricante ou da norma aplicável.
        """
        material_text = str(material or "").strip()
        resolved = self._resolved_material_for_text(material_text)
        display = resolved.canonical_name if resolved is not None else material_text
        self._workpiece = None
        self._scaling_policy = ScalingPolicy()
        self._sync_scaling_panel(self._scaling_policy)
        self._gain_profiles = []
        self._carburizing = None
        self._taxonomy_path = None
        self._catalog_version = None
        self._data_source_ref = None
        self._cooling_medium = None
        self._atmosphere = None
        self._soak_rule_min_per_mm = None
        self._blank_new_profile = True
        self.last_saved_path = None
        self._loading = True
        try:
            self.name_edit.setText("")
            self.desc_edit.setText("")
            self.material_combo.blockSignals(True)
            self.material_combo.setEditText(display)
            self.material_combo.blockSignals(False)
            self.max_temp_spin.setSpecialValueText("—")
            self.max_temp_spin.setValue(self.max_temp_spin.minimum())
            self.unit_combo.blockSignals(True)
            self.unit_combo.setCurrentIndex(0)  # °C/h
            self.unit_combo.blockSignals(False)
            self._unit = RateUnit.C_PER_H
            self.table.setHorizontalHeaderItem(COL_RATE, QTableWidgetItem("Taxa rampa (°C/h)"))
            self.table.setHorizontalHeaderItem(COL_COOL_RATE, QTableWidgetItem("Taxa resfr. (°C/h)"))
            self.table.setRowCount(0)
        finally:
            self._loading = False
        self._update_cooling_cells()
        self._refresh_material_context()
        self._update_validation_label()
        label = display or "material personalizado"
        self.status_label.setStyleSheet("color: #8ea1b5;")
        self.status_label.setText(
            f"Novo perfil em branco para {label} — informe nome, temperatura máxima, "
            "segmentos, taxas e patamares."
        )

    def _resolved_material_for_text(self, material_text: str):
        catalog = self._catalog
        if catalog is None or not material_text:
            return None
        return catalog.resolve_material(material_text)

    # ---- escalonamento (painel scaling_policy) -------------------------------
    def _make_scale_combo(self, mode: str) -> QComboBox:
        combo = QComboBox()
        combo.addItem("Fixo", "fixed")
        combo.addItem("Geometria", "geometry")
        combo.setToolTip(
            "Fixo = valores literais do perfil; Geometria = escalar pela peça "
            "(scaling_policy) quando o escalonamento está ativo."
        )
        idx = combo.findData("geometry" if str(mode).lower() in ("geometry", "geometria") else "fixed")
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.currentIndexChanged.connect(lambda *_a: self._update_validation_label())
        return combo

    def _sync_scaling_panel(self, policy: ScalingPolicy) -> None:
        if not hasattr(self, "scaling_enabled_check"):
            return
        was_loading = self._loading
        self._loading = True
        try:
            self.scaling_enabled_check.setChecked(bool(policy.enabled))
            self.scaling_soak_base_spin.setValue(float(policy.soak_base_min))
            self.scaling_soak_per_mm_spin.setValue(float(policy.soak_min_per_mm))
            self.scaling_soak_per_in_spin.setValue(float(policy.soak_min_per_in))
            self.scaling_ramp_cap_spin.setValue(float(policy.ramp_cap_base_c_h))
            self.scaling_cooling_cap_spin.setValue(float(policy.cooling_cap_base_c_h))
            self.scaling_delay_spin.setValue(float(policy.soak_delay_per_in_min))
            idx = self.scaling_preset_combo.findData(detect_scaling_preset(policy))
            self.scaling_preset_combo.blockSignals(True)
            try:
                if idx >= 0:
                    self.scaling_preset_combo.setCurrentIndex(idx)
            finally:
                self.scaling_preset_combo.blockSignals(False)
        finally:
            self._loading = was_loading
        self._refresh_scaling_soak_inputs()

    def _collect_scaling_policy(self) -> ScalingPolicy:
        policy = copy.deepcopy(self._scaling_policy) if self._scaling_policy is not None else ScalingPolicy()
        if not hasattr(self, "scaling_enabled_check"):
            return policy
        policy.enabled = bool(self.scaling_enabled_check.isChecked())
        policy.soak_base_min = float(self.scaling_soak_base_spin.value())
        policy.soak_min_per_mm = float(self.scaling_soak_per_mm_spin.value())
        policy.soak_min_per_in = float(self.scaling_soak_per_in_spin.value())
        policy.ramp_cap_base_c_h = float(self.scaling_ramp_cap_spin.value())
        policy.cooling_cap_base_c_h = float(self.scaling_cooling_cap_spin.value())
        policy.soak_delay_per_in_min = float(self.scaling_delay_spin.value())
        self._scaling_policy = policy
        return policy

    def _refresh_scaling_soak_inputs(self) -> None:
        """min/mm (> 0) tem prioridade sobre min/pol: desabilita o campo inativo."""
        if not hasattr(self, "scaling_soak_per_in_spin"):
            return
        per_mm_active = float(self.scaling_soak_per_mm_spin.value()) > 0.0
        self.scaling_soak_per_in_spin.setEnabled(not per_mm_active)
        self.scaling_soak_per_in_spin.setToolTip(
            "Desabilitado: 'Adicional por mm' (> 0) tem prioridade. Zere o min/mm para usar min/pol."
            if per_mm_active
            else "Usado quando 'Adicional por mm' está zerado."
        )

    def _on_scaling_panel_edited(self, *_args: Any) -> None:
        if self._loading:
            return
        self._refresh_scaling_soak_inputs()
        idx = self.scaling_preset_combo.findData("personalizado")
        self.scaling_preset_combo.blockSignals(True)
        try:
            if idx >= 0:
                self.scaling_preset_combo.setCurrentIndex(idx)
        finally:
            self.scaling_preset_combo.blockSignals(False)
        self._update_validation_label()

    def _on_scaling_preset_changed(self, _index: int = 0) -> None:
        if self._loading or not hasattr(self, "scaling_preset_combo"):
            return
        key = str(self.scaling_preset_combo.currentData() or "padrao")
        if key == "personalizado":
            return
        try:
            preset = scaling_preset_policy(key)
        except ValueError:
            return
        was_loading = self._loading
        self._loading = True
        try:
            self.scaling_soak_base_spin.setValue(float(preset.soak_base_min))
            self.scaling_soak_per_mm_spin.setValue(float(preset.soak_min_per_mm))
            self.scaling_soak_per_in_spin.setValue(float(preset.soak_min_per_in))
            self.scaling_ramp_cap_spin.setValue(float(preset.ramp_cap_base_c_h))
            self.scaling_cooling_cap_spin.setValue(float(preset.cooling_cap_base_c_h))
            self.scaling_delay_spin.setValue(float(preset.soak_delay_per_in_min))
        finally:
            self._loading = was_loading
        self._refresh_scaling_soak_inputs()
        self._update_validation_label()

    def _on_mark_all_geometry_segments(self) -> None:
        for row in range(self.table.rowCount()):
            combo = self.table.cellWidget(row, COL_SCALE)
            if isinstance(combo, QComboBox):
                idx = combo.findData("geometry")
                if idx >= 0:
                    combo.setCurrentIndex(idx)
            else:
                item = self.table.item(row, COL_SCALE)
                if item is not None:
                    item.setText("geometry")
                else:
                    self.table.setCellWidget(row, COL_SCALE, self._make_scale_combo("geometry"))
        self._update_validation_label()

    # ---- conversão de unidade -------------------------------------------------
    def _on_unit_changed(self, _index: int) -> None:
        new_unit: RateUnit = self.unit_combo.currentData()
        if new_unit == self._unit:
            return
        if self._unit == RateUnit.C_PER_H and new_unit == RateUnit.C_PER_MIN:
            factor = 1.0 / 60.0
        elif self._unit == RateUnit.C_PER_MIN and new_unit == RateUnit.C_PER_H:
            factor = 60.0
        else:
            factor = 1.0
        self._loading = True
        try:
            for row in range(self.table.rowCount()):
                for col in (COL_RATE, COL_COOL_RATE):
                    item = self.table.item(row, col)
                    if item is None:
                        continue
                    try:
                        value = _parse_number(item.text())
                        item.setText(_fmt_number(value * factor, 3))
                    except ValueError:
                        pass
        finally:
            self._loading = False
        self._unit = new_unit
        unit_text = "°C/min" if new_unit == RateUnit.C_PER_MIN else "°C/h"
        self.table.setHorizontalHeaderItem(COL_RATE, QTableWidgetItem(f"Taxa rampa ({unit_text})"))
        self.table.setHorizontalHeaderItem(COL_COOL_RATE, QTableWidgetItem(f"Taxa resfr. ({unit_text})"))
        self._update_validation_label()

    def _rate_in_current_unit(self, value_c_h: float) -> float:
        return value_c_h / 60.0 if self._unit == RateUnit.C_PER_MIN else value_c_h

    def _rate_to_c_h(self, value: float) -> float:
        return value * 60.0 if self._unit == RateUnit.C_PER_MIN else value

    # ---- manipulação de linhas ------------------------------------------------
    def _make_item(self, text: str, editable: bool = True) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        flags = item.flags()
        flags |= Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
        if editable:
            flags |= Qt.ItemFlag.ItemIsEditable
        else:
            flags &= ~Qt.ItemFlag.ItemIsEditable
        item.setFlags(flags)
        return item

    def _add_blank_row(self) -> int:
        """Adiciona linha vazia: o usuário informa alvo, taxa e patamar."""
        self._loading = True
        try:
            row = self.table.rowCount()
            self.table.insertRow(row)
            name_item = self._make_item(f"Segmento {row + 1}")
            self.table.setItem(row, COL_NAME, name_item)
            self.table.setItem(row, COL_TARGET, self._make_item(""))
            self.table.setItem(row, COL_RATE, self._make_item(""))
            self.table.setItem(row, COL_SOAK, self._make_item(""))
            ctrl = self._make_item("")
            ctrl.setFlags(ctrl.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            ctrl.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(row, COL_CONTROLLED, ctrl)
            self.table.setItem(row, COL_COOL_RATE, self._make_item(""))
            self.table.setItem(row, COL_COOL_END, self._make_item(""))
            self.table.setCellWidget(row, COL_SCALE, self._make_scale_combo("fixed"))
            self.table.setItem(row, COL_DELAY, self._make_item("0"))
        finally:
            self._loading = False
        self._update_cooling_cells()
        self._update_validation_label()
        return row

    def _add_row(self, segment: Segment | None = None) -> int:
        if segment is None and self._blank_new_profile:
            return self._add_blank_row()
        seg = segment or Segment(
            name=f"Segmento {self.table.rowCount() + 1}",
            target_c=min(500.0, float(self.max_temp_spin.value())),
            ramp_rate_c_h=300.0,
            soak_min=30.0,
            controlled_cooling=False,
            cooling_rate_c_h=120.0,
            cooling_end_c=80.0,
        )
        self._loading = True
        try:
            row = self.table.rowCount()
            self.table.insertRow(row)
            # Guarda o segmento completo no item de nome; campos de processo
            # sem coluna própria na tabela (estratégia de patamar, supervisão
            # multiponto etc.) sobrevivem ao roundtrip e à reordenação.
            name_item = self._make_item(seg.name)
            name_item.setData(Qt.ItemDataRole.UserRole, seg.to_dict())
            self.table.setItem(row, COL_NAME, name_item)
            self.table.setItem(row, COL_TARGET, self._make_item(_fmt_number(seg.target_c, 2)))
            self.table.setItem(row, COL_RATE, self._make_item(_fmt_number(self._rate_in_current_unit(seg.ramp_rate_c_h), 3)))
            self.table.setItem(row, COL_SOAK, self._make_item(_fmt_number(seg.soak_min, 2)))
            ctrl = self._make_item("")
            ctrl.setFlags(ctrl.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            ctrl.setCheckState(Qt.CheckState.Checked if seg.controlled_cooling else Qt.CheckState.Unchecked)
            self.table.setItem(row, COL_CONTROLLED, ctrl)
            self.table.setItem(row, COL_COOL_RATE, self._make_item(_fmt_number(self._rate_in_current_unit(seg.cooling_rate_c_h), 3)))
            self.table.setItem(row, COL_COOL_END, self._make_item(_fmt_number(seg.cooling_end_c, 2)))
            self.table.setCellWidget(row, COL_SCALE, self._make_scale_combo(str(getattr(seg, "scale_mode", "fixed"))))
            self.table.setItem(
                row,
                COL_DELAY,
                self._make_item(_fmt_number(float(getattr(seg, "soak_delay_min", 0.0)), 2)),
            )
        finally:
            self._loading = False
        self._update_cooling_cells()
        self._update_validation_label()
        return row

    def _on_add(self) -> None:
        row = self._add_row()
        self.table.setCurrentCell(row, COL_NAME)

    def _on_remove(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)
        if not rows:
            QMessageBox.information(self, "Remover segmento", "Selecione uma linha na tabela.")
            return
        for row in rows:
            self.table.removeRow(row)
        self._update_validation_label()

    def _move_selected(self, delta: int) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        if len(rows) != 1:
            return
        row = rows[0]
        new_row = row + delta
        if not (0 <= new_row < self.table.rowCount()):
            return
        # Lê os dados da linha atual antes de recriar
        segment = self._row_to_segment(row)
        self._loading = True
        try:
            self.table.removeRow(row)
        finally:
            self._loading = False
        self._add_row(segment)  # adiciona no fim
        # Reordena: move a última linha para new_row
        last = self.table.rowCount() - 1
        if last != new_row:
            self._loading = True
            try:
                items = [self.table.takeItem(last, c) for c in range(self.table.columnCount())]
                self.table.removeRow(last)
                self.table.insertRow(new_row)
                for c, item in enumerate(items):
                    if item is not None:
                        self.table.setItem(new_row, c, item)
                # O seletor de ajuste é cellWidget (não item): recría-o na nova linha.
                if self.table.cellWidget(new_row, COL_SCALE) is None:
                    self.table.setCellWidget(
                        new_row, COL_SCALE, self._make_scale_combo(segment.scale_mode)
                    )
            finally:
                self._loading = False
        self._update_cooling_cells()
        self.table.selectRow(new_row)
        self._update_validation_label()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        if item.column() == COL_CONTROLLED:
            self._update_cooling_cells()
        self._update_validation_label()

    def _update_cooling_cells(self) -> None:
        self._loading = True
        try:
            for row in range(self.table.rowCount()):
                ctrl = self.table.item(row, COL_CONTROLLED)
                checked = ctrl is not None and ctrl.checkState() == Qt.CheckState.Checked
                for col in (COL_COOL_RATE, COL_COOL_END):
                    item = self.table.item(row, col)
                    if item is None:
                        continue
                    flags = item.flags()
                    if checked:
                        flags |= Qt.ItemFlag.ItemIsEditable
                        item.setForeground(QColor("#dbe6f0"))
                    else:
                        flags &= ~Qt.ItemFlag.ItemIsEditable
                        item.setForeground(QColor("#5d7186"))
                    item.setFlags(flags)
        finally:
            self._loading = False

    # ---- modelo ---------------------------------------------------------------
    def _row_to_segment(self, row: int) -> Segment:
        def text(col: int) -> str:
            item = self.table.item(row, col)
            return item.text().strip() if item is not None else ""

        ctrl_item = self.table.item(row, COL_CONTROLLED)
        controlled = ctrl_item is not None and ctrl_item.checkState() == Qt.CheckState.Checked

        try:
            target = _parse_number(text(COL_TARGET))
        except ValueError as exc:
            raise ValueError(f"Segmento {row + 1}: temperatura alvo inválida ({exc})") from exc
        try:
            ramp = self._rate_to_c_h(_parse_number(text(COL_RATE)))
        except ValueError as exc:
            raise ValueError(f"Segmento {row + 1}: taxa de rampa inválida ({exc})") from exc
        try:
            soak = _parse_number(text(COL_SOAK))
        except ValueError as exc:
            raise ValueError(f"Segmento {row + 1}: tempo de patamar inválido ({exc})") from exc
        if controlled:
            try:
                cool_rate = self._rate_to_c_h(_parse_number(text(COL_COOL_RATE)))
            except ValueError as exc:
                raise ValueError(f"Segmento {row + 1}: taxa de resfriamento inválida ({exc})") from exc
            try:
                cool_end = _parse_number(text(COL_COOL_END))
            except ValueError as exc:
                raise ValueError(f"Segmento {row + 1}: temp. final de resfriamento inválida ({exc})") from exc
        else:
            try:
                cool_rate = self._rate_to_c_h(_parse_number(text(COL_COOL_RATE)))
            except ValueError:
                cool_rate = 120.0
            try:
                cool_end = _parse_number(text(COL_COOL_END))
            except ValueError:
                cool_end = 80.0

        scale_combo = self.table.cellWidget(row, COL_SCALE)
        if isinstance(scale_combo, QComboBox):
            raw_mode = str(scale_combo.currentData() or scale_combo.currentText() or "fixed").strip().lower()
        else:
            raw_mode = (text(COL_SCALE) or "fixed").strip().lower()
        if raw_mode in ("fixed", "fixo", "manual", "override"):
            scale_mode = "fixed"
        elif raw_mode in ("geometry", "geometria", "scaled", "escalonado", "auto"):
            scale_mode = "geometry"
        else:
            raise ValueError(
                f"Segmento {row + 1}: ajuste {raw_mode!r} inválido (use 'fixed' ou 'geometry')"
            )
        delay_text = text(COL_DELAY)
        if delay_text:
            try:
                soak_delay = _parse_number(delay_text)
            except ValueError as exc:
                raise ValueError(f"Segmento {row + 1}: atraso de patamar inválido ({exc})") from exc
        else:
            soak_delay = 0.0

        name_item = self.table.item(row, COL_NAME)
        stored = name_item.data(Qt.ItemDataRole.UserRole) if name_item is not None else None
        payload = dict(stored) if isinstance(stored, dict) else {}
        # As colunas editáveis prevalecem sobre os valores armazenados; a
        # duração exata é sincronizada com o patamar em minutos editado.
        payload.update(
            {
                "name": text(COL_NAME),
                "target_c": target,
                "ramp_rate_c_h": ramp,
                "soak_min": soak,
                "soak_duration_s": soak * 60.0,
                "soak_delay_min": soak_delay,
                "scale_mode": scale_mode,
                "controlled_cooling": controlled,
                "cooling_rate_c_h": cool_rate,
                "cooling_end_c": cool_end,
            }
        )
        try:
            return Segment.from_dict(payload)
        except ValueError as exc:
            raise ValueError(f"Segmento {row + 1}: {exc}") from exc

    def build_profile(self, validate: bool = True) -> Profile:
        self._collect_scaling_policy()
        segments = [self._row_to_segment(row) for row in range(self.table.rowCount())]
        profile = Profile(
            name=self.name_edit.text().strip(),
            description=self.desc_edit.text().strip(),
            material=self.material_edit.text().strip(),
            max_temp_c=float(self.max_temp_spin.value()),
            segments=segments,
            schema_version=PROFILE_SCHEMA_VERSION,
            workpiece=copy.deepcopy(self._workpiece),
            scaling_policy=copy.deepcopy(self._scaling_policy) if self._scaling_policy is not None else ScalingPolicy(),
            gain_profiles=copy.deepcopy(self._gain_profiles),
            carburizing=copy.deepcopy(self._carburizing),
            taxonomy_path=getattr(self, "_taxonomy_path", None),
            catalog_version=getattr(self, "_catalog_version", None),
            data_source_ref=getattr(self, "_data_source_ref", None),
            cooling_medium=getattr(self, "_cooling_medium", None),
            atmosphere=getattr(self, "_atmosphere", None),
            soak_rule_min_per_mm=getattr(self, "_soak_rule_min_per_mm", None),
        )
        if validate:
            errors = profile.validate()
            if errors:
                raise ValueError("\n".join(errors))
        return profile

    def load_profile(self, profile: Profile) -> None:
        self.last_saved_path = None
        self._workpiece = copy.deepcopy(profile.workpiece)
        self._scaling_policy = copy.deepcopy(profile.scaling_policy) if profile.scaling_policy is not None else ScalingPolicy()
        self._sync_scaling_panel(self._scaling_policy)
        self._gain_profiles = copy.deepcopy(list(profile.gain_profiles or []))
        self._carburizing = copy.deepcopy(getattr(profile, "carburizing", None))
        self._taxonomy_path = getattr(profile, "taxonomy_path", None)
        self._catalog_version = getattr(profile, "catalog_version", None)
        self._data_source_ref = getattr(profile, "data_source_ref", None)
        self._cooling_medium = getattr(profile, "cooling_medium", None)
        self._atmosphere = getattr(profile, "atmosphere", None)
        self._soak_rule_min_per_mm = getattr(profile, "soak_rule_min_per_mm", None)
        self._loading = True
        try:
            self.name_edit.setText(profile.name)
            self.desc_edit.setText(profile.description)
            self.material_combo.blockSignals(True)
            self.material_combo.setEditText(profile.material)
            self.material_combo.blockSignals(False)
            self.max_temp_spin.setSpecialValueText("")
            self.max_temp_spin.setValue(profile.max_temp_c)
            self._blank_new_profile = False
            self.unit_combo.blockSignals(True)
            self.unit_combo.setCurrentIndex(0)  # °C/h
            self.unit_combo.blockSignals(False)
            self._unit = RateUnit.C_PER_H
            self.table.setHorizontalHeaderItem(COL_RATE, QTableWidgetItem("Taxa rampa (°C/h)"))
            self.table.setHorizontalHeaderItem(COL_COOL_RATE, QTableWidgetItem("Taxa resfr. (°C/h)"))
            self.table.setRowCount(0)
        finally:
            self._loading = False
        for seg in profile.segments:
            self._add_row(seg)
        self._update_cooling_cells()
        self._refresh_material_context()
        self._update_validation_label()
        self.status_label.setStyleSheet("color: #51cf66;")
        self.status_label.setText(f"Perfil carregado: {profile.name}")

    def current_profile_or_none(self) -> Profile | None:
        try:
            return self.build_profile(validate=False)
        except ValueError:
            return None

    # ---- validação / ações ----------------------------------------------------
    def _update_validation_label(self) -> list[str]:
        if not hasattr(self, "validation_label"):
            return []
        try:
            profile = self.build_profile(validate=False)
            errors = profile.validate()
        except ValueError as exc:
            errors = [str(exc)]
        if errors:
            self.validation_label.setStyleSheet("color: #ff6b6b;")
            self.validation_label.setText("Perfil inválido:\n- " + "\n- ".join(errors))
        else:
            self.validation_label.setStyleSheet("color: #51cf66;")
            self.validation_label.setText("Perfil válido.")
        return errors

    def _on_validate_clicked(self) -> None:
        errors = self._update_validation_label()
        if errors:
            QMessageBox.warning(self, "Validação", "Perfil inválido:\n- " + "\n- ".join(errors))
        else:
            QMessageBox.information(self, "Validação", "Perfil válido.")

    def _on_preview(self) -> None:
        try:
            profile = self.build_profile(validate=True)
        except ValueError as exc:
            QMessageBox.warning(self, "Prévia da curva", str(exc))
            return
        dlg = ProfilePreviewDialog(profile, self)
        dlg.exec()

    def _on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importar perfil JSON", "", "Perfis JSON (*.json);;Todos (*)")
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8")
            profile = Profile.from_json(text)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Importar", f"Falha ao importar perfil:\n{exc}")
            return
        self.load_profile(profile)
        self.status_label.setStyleSheet("color: #51cf66;")
        self.status_label.setText(f"Importado: {path}")

    def _on_export(self) -> None:
        try:
            profile = self.build_profile(validate=True)
        except ValueError as exc:
            QMessageBox.warning(self, "Exportar", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Exportar perfil JSON", f"{profile.name}.json", "Perfis JSON (*.json)")
        if not path:
            return
        try:
            if not path.lower().endswith(".json"):
                path += ".json"
            target = Path(path)
            target.write_text(profile.to_json(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Exportar", f"Falha ao exportar perfil:\n{exc}")
            return
        self.status_label.setStyleSheet("color: #51cf66;")
        self.status_label.setText(f"Exportado: {path}")

    def _on_save(self) -> None:
        try:
            profile = self.build_profile(validate=True)
        except ValueError as exc:
            QMessageBox.warning(self, "Salvar perfil", str(exc))
            return
        if self.store is None:
            QMessageBox.warning(self, "Salvar perfil", "Diretório de perfis não configurado.")
            return
        try:
            path = self.store.save(profile)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Salvar perfil", f"Falha ao salvar:\n{exc}")
            return
        self.last_saved_path = Path(path)
        self._blank_new_profile = False
        if self.max_temp_spin.specialValueText():
            self.max_temp_spin.setSpecialValueText("")
            self.max_temp_spin.setValue(float(profile.max_temp_c))
        self.status_label.setStyleSheet("color: #51cf66;")
        self.status_label.setText(f"Salvo em: {path}")
        self.profileSaved.emit(profile)
