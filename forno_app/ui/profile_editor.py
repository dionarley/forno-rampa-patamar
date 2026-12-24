"""Editor de perfis Ramp/Soak (tabela editável + validação + prévia teórica)."""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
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

from ..core.geometry import WorkpieceSpec
from ..core.load_profiles import LoadGainProfile
from ..core.profile import PROFILE_SCHEMA_VERSION, Profile, RateUnit, Segment
from ..core.profile_scaler import (
    ScalingPolicy,
    estimate_profile_duration_s,
    format_duration_pt,
    format_hours_minutes,
    scale_profile,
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

SEGMENT_COLORS = ["#1971c2", "#2b8a3e", "#e8590c", "#9c36b5", "#0c8599", "#c2255c"]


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
        painter.fillRect(self.rect(), QColor("#ffffff"))
        font = QFont(painter.font())
        font.setPointSizeF(8.5)
        painter.setFont(font)

        ml, mr, mt, mb = 64, 24, 28, 38
        plot = QRectF(ml, mt, max(10, self.width() - ml - mr), max(10, self.height() - mt - mb))
        plot_path = QPainterPath()
        plot_path.addRoundedRect(plot, 8, 8)
        painter.fillPath(plot_path, QColor("#f8fafc"))

        points = self._points
        if not points or self._profile is None:
            painter.setPen(QPen(QColor("#64748b")))
            painter.drawText(
                plot.adjusted(12, 12, -12, -12),
                int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                "Selecione um perfil para ver o preview geral do ciclo",
            )
            painter.setPen(QPen(QColor("#dbe3ec")))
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

        painter.setPen(QPen(QColor("#e7edf3"), 1))
        for i in range(6):
            y = plot.top() + plot.height() * i / 5.0
            temp = y_max * (5 - i) / 5.0
            painter.setPen(QPen(QColor("#e7edf3"), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QPen(QColor("#475569")))
            painter.drawText(
                QRectF(0, y - 9, plot.left() - 8, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{temp:.0f}",
            )
        for i in range(7):
            tv = t_max * i / 6.0
            x = x_of(tv)
            painter.setPen(QPen(QColor("#e7edf3"), 1))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QPen(QColor("#475569")))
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
            color = QColor("#e8590c" if idx in self._adjusted else SEGMENT_COLORS[idx % len(SEGMENT_COLORS)])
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
                    painter.setPen(QPen(QColor("#868e96"), 1, Qt.PenStyle.DashLine))
                    painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
                    painter.setPen(QPen(QColor("#343a40")))
                    suffix = " ●" if last_seg in self._adjusted else ""
                    painter.drawText(QPointF(x + 3, plot.top() + 12), f"Seg {sidx + 1}{suffix}")
                last_seg = sidx

        painter.setPen(QPen(QColor("#64748b")))
        painter.drawText(QRectF(6, 4, 200, 18), Qt.AlignmentFlag.AlignLeft, "Temperatura (°C)")
        painter.setPen(QPen(QColor("#dbe3ec")))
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
            error_text = f"<span style='color:#c92a2a;'>Prévia sem escalonamento: {exc}</span>"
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
            mark = " <span style='color:#e8590c;'><b>● ajustado</b></span>" if i in adjusted else ""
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
            lines.append(f"<span style='color:#c92a2a;'><b>⚠ {result.quench_alert}</b></span>")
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
        self._build_ui()
        self._add_row()
        self._update_validation_label()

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
        self.material_edit = QLineEdit("SAE 4140")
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
        grid.addWidget(self.material_edit, 1, 1, 1, 2)
        grid.addWidget(QLabel("Descrição:"), 2, 0)
        grid.addWidget(self.desc_edit, 2, 1, 1, 2)
        grid.addWidget(QLabel("Temp. máx. do perfil:"), 3, 0)
        grid.addWidget(self.max_temp_spin, 3, 1)
        grid.addWidget(QLabel("Unidade das taxas:"), 4, 0)
        grid.addWidget(self.unit_combo, 4, 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        root.addWidget(info_box)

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
        self.status_label.setStyleSheet("color: #2b8a3e;")
        root.addWidget(self.status_label)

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

    def _add_row(self, segment: Segment | None = None) -> int:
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
            scale_item = self._make_item(getattr(seg, "scale_mode", "fixed"))
            scale_item.setToolTip("'fixed' = override explícito (não escalonar); 'geometry' = escalonar pela peça ativa")
            self.table.setItem(row, COL_SCALE, scale_item)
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
                        item.setForeground(QColor("#212529"))
                    else:
                        flags &= ~Qt.ItemFlag.ItemIsEditable
                        item.setForeground(QColor("#adb5bd"))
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
        self._workpiece = copy.deepcopy(profile.workpiece)
        self._scaling_policy = copy.deepcopy(profile.scaling_policy) if profile.scaling_policy is not None else ScalingPolicy()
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
            self.material_edit.setText(profile.material)
            self.max_temp_spin.setValue(profile.max_temp_c)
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
        self._update_validation_label()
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
            self.validation_label.setStyleSheet("color: #c92a2a;")
            self.validation_label.setText("Perfil inválido:\n- " + "\n- ".join(errors))
        else:
            self.validation_label.setStyleSheet("color: #2b8a3e;")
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
        self.status_label.setStyleSheet("color: #2b8a3e;")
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
        self.status_label.setStyleSheet("color: #2b8a3e;")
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
        self.status_label.setStyleSheet("color: #2b8a3e;")
        self.status_label.setText(f"Salvo em: {path}")
        self.profileSaved.emit(profile)
