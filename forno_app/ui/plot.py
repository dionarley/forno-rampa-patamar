"""Gráfico em tempo real leve com QPainter (sem Matplotlib/pyqtgraph).

Desenha PV (°C), SP (°C) e Duty (%) em função do tempo, com marcadores de
transição de segmento, zoom com roda do mouse, deslocamento com arrasto e
duplo clique para voltar ao acompanhamento ao vivo.
"""

from __future__ import annotations

import bisect
import math
from typing import Sequence

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.engine import TelemetrySample
from ..core.profile_scaler import format_hours_minutes

MARGIN_LEFT = 64
MARGIN_RIGHT = 56
MARGIN_TOP = 30
MARGIN_BOTTOM = 38


def format_clock(seconds: float | None) -> str:
    """Formata duração em h:mm:ss (ou '—')."""
    if seconds is None or not math.isfinite(seconds):
        return "—"
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def _axis_time(seconds: float, span_s: float) -> str:
    """Rótulo do eixo de tempo em hora/minuto (ex.: ``1h30min``), min ou s."""
    if span_s >= 3600:
        return format_hours_minutes(seconds, zero="0h")
    if span_s >= 120:
        minutes = seconds / 60.0
        if abs(minutes - round(minutes)) < 0.05:
            return f"{minutes:.0f}min"
        return f"{minutes:.1f}min"
    return f"{seconds:.0f}s"


class FurnacePlot(QWidget):
    probeChanged = Signal(dict)

    COLOR_PV = QColor("#ff922b")
    COLOR_SP = QColor("#4da3ff")
    COLOR_DUTY = QColor("#51cf66")
    COLOR_GRID = QColor("#1b2a3a")
    COLOR_AXIS = QColor("#7f96ad")
    COLOR_TEXT = QColor("#c4d2e0")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setToolTip("Roda: zoom  •  Arraste: deslocar  •  Duplo clique: acompanhar ao vivo")
        self._t: list[float] = []
        self._pv: list[float] = []
        self._sp: list[float] = []
        self._duty: list[float] = []
        self._markers: list[tuple[float, str]] = []
        # Faixas sombreadas de tolerância do patamar: (t0, t1, alvo, tolerância).
        self._bands: list[tuple[float, float, float, float]] = []
        self._last_seg_idx: int | None = None
        self._last_state: str | None = None
        self._last_alarm_key = ""
        self._last_fault_code = ""
        self._auto_follow = True
        self._auto_span_s = 3600.0
        self._view_t0 = 0.0
        self._view_t1 = 600.0
        self._drag: tuple[float, float, float] | None = None
        self._y_ceiling = 0.0
        self._profile_name = ""
        self._show_pv = True
        self._show_sp = True
        self._show_duty = True
        self._probe_x: float | None = None

    # ---- API pública --------------------------------------------------------
    def clear(self, profile_name: str = "", y_ceiling: float = 0.0) -> None:
        self._t.clear()
        self._pv.clear()
        self._sp.clear()
        self._duty.clear()
        self._markers.clear()
        self._bands.clear()
        self._last_seg_idx = None
        self._last_state = None
        self._last_alarm_key = ""
        self._last_fault_code = ""
        self._auto_follow = True
        self._view_t0 = 0.0
        self._view_t1 = 600.0
        self._drag = None
        self._profile_name = profile_name
        self._y_ceiling = float(y_ceiling) if y_ceiling and math.isfinite(y_ceiling) else 0.0
        self.update()

    @property
    def soak_bands(self) -> list[tuple[float, float, float, float]]:
        return list(self._bands)

    @property
    def markers(self) -> list[tuple[float, str]]:
        return list(self._markers)

    @property
    def has_samples(self) -> bool:
        return bool(self._t)

    def set_profile(self, profile) -> None:
        """Calcula as faixas sombreadas de tolerância dos patamares do perfil."""
        bands: list[tuple[float, float, float, float]] = []
        if profile is None:
            self._bands = bands
            self.update()
            return
        t = 0.0
        sp = 25.0
        for seg in getattr(profile, "segments", []):
            target = float(getattr(seg, "target_c", 0.0))
            if abs(target - sp) > 1e-9:
                rate = max(float(getattr(seg, "ramp_rate_c_h", 1.0)), 1e-9)
                t += abs(target - sp) / (rate / 3600.0)
            sp = target
            try:
                soak_s = float(seg.soak_duration_effective_s)
            except AttributeError:
                soak_s = max(0.0, float(getattr(seg, "soak_min", 0.0))) * 60.0
            if soak_s > 0.0:
                delay_s = max(0.0, float(getattr(seg, "soak_delay_min", 0.0))) * 60.0
                try:
                    tol = float(seg.effective_soak_tolerance_c(3.0))
                except AttributeError:
                    tol = float(getattr(seg, "soak_tolerance_c", None) or 3.0)
                bands.append((t + delay_s, t + delay_s + soak_s, target, max(0.0, tol)))
                t += delay_s + soak_s
            if bool(getattr(seg, "controlled_cooling", False)):
                end_c = float(getattr(seg, "cooling_end_c", sp))
                rate = max(float(getattr(seg, "cooling_rate_c_h", 1.0)), 1e-9)
                t += abs(sp - end_c) / (rate / 3600.0)
                sp = end_c
        self._bands = bands
        self.update()

    def add_sample(self, sample: TelemetrySample) -> None:
        t = float(sample.elapsed_s)
        self._t.append(t)
        self._pv.append(float(sample.pv_c))
        self._sp.append(float(sample.sp_c))
        self._duty.append(float(sample.duty_pct) if math.isfinite(sample.duty_pct) else 0.0)

        seg = int(sample.seg_idx)
        state = sample.state
        if self._last_seg_idx is not None and seg != self._last_seg_idx:
            self._markers.append((t, f"Seg {seg + 1}"))
        if state == "COOL" and self._last_state not in (None, "COOL"):
            self._markers.append((t, "Resfriamento"))
        elif (
            state in ("RAMP", "SOAK")
            and self._last_state in ("RAMP", "SOAK")
            and state != self._last_state
            and seg == self._last_seg_idx
        ):
            label = "Rampa" if state == "RAMP" else "Patamar"
            if not self._markers or t - self._markers[-1][0] > 1e-6:
                self._markers.append((t, label))
        if state == "HOLD" and self._last_state != "HOLD":
            reason = str(getattr(sample, "hold_reason", "") or "").strip()
            label = "HOLD" + (f" ({reason})" if reason else "")
            if not self._markers or t - self._markers[-1][0] > 1e-6:
                self._markers.append((t, label))
        alarm_key = f"{getattr(sample, 'guard_action', '')}:{getattr(sample, 'alarm_codes', '')}"
        if alarm_key != self._last_alarm_key:
            self._last_alarm_key = alarm_key
            if getattr(sample, "alarm_codes", ""):
                codes = str(sample.alarm_codes)
                prefix = {
                    "FAULT": "FALHA",
                    "HOLD_SOAK": "HOLD",
                    "NOTIFY_AUDIO_CMD": "ALARME",
                    "LOG_ONLY": "LOG",
                }.get(str(sample.guard_action), "ALARME")
                label = f"{prefix}: {codes}"
                if not self._markers or t - self._markers[-1][0] > 1e-6:
                    self._markers.append((t, label))
        fault_code = str(getattr(sample, "fault_code", "") or "")
        if fault_code != self._last_fault_code:
            self._last_fault_code = fault_code
            if fault_code and state != "HOLD":
                label = f"FALHA: {fault_code}"
                if not self._markers or t - self._markers[-1][0] > 1e-6:
                    self._markers.append((t, label))
        # Fim do ciclo: onde a telemetria se encerra (concluído ou falha).
        if state == "DONE" and self._last_state != "DONE":
            if not self._markers or t - self._markers[-1][0] > 1e-6:
                self._markers.append((t, "FIM"))
        elif state == "FAULT" and self._last_state != "FAULT":
            if not self._markers or t - self._markers[-1][0] > 1e-6:
                self._markers.append((t, "FIM · FALHA"))
        self._last_seg_idx = seg
        self._last_state = state

        if self._auto_follow:
            if t <= self._auto_span_s:
                self._view_t0 = 0.0
                self._view_t1 = max(600.0, t * 1.05)
            else:
                self._view_t1 = t
                self._view_t0 = t - self._auto_span_s
        self.update()

    def fit_all(self) -> None:
        if not self._t:
            return
        self._auto_follow = False
        self._view_t0 = 0.0
        self._view_t1 = max(600.0, self._t[-1] * 1.02)
        self.update()

    def follow_live(self) -> None:
        self._auto_follow = True
        if self._t:
            t = self._t[-1]
            if t <= self._auto_span_s:
                self._view_t0 = 0.0
                self._view_t1 = max(600.0, t * 1.05)
            else:
                self._view_t1 = t
                self._view_t0 = t - self._auto_span_s
        self.update()

    def set_series_visible(
        self, *, pv: bool | None = None, sp: bool | None = None, duty: bool | None = None
    ) -> None:
        if pv is not None:
            self._show_pv = bool(pv)
        if sp is not None:
            self._show_sp = bool(sp)
        if duty is not None:
            self._show_duty = bool(duty)
        self.update()

    @property
    def series_visible(self) -> dict[str, bool]:
        return {"pv": self._show_pv, "sp": self._show_sp, "duty": self._show_duty}

    @property
    def auto_follow(self) -> bool:
        return bool(self._auto_follow)

    def probe_at_x(self, x_px: float) -> dict[str, float]:
        """Amostra mais próxima da posição x (para leitura sob o cursor)."""
        if not self._t:
            return {}
        plot = self._plot_rect()
        t0, t1 = self._current_view()
        frac = max(0.0, min(1.0, (float(x_px) - plot.left()) / max(1.0, plot.width())))
        t_target = t0 + frac * (t1 - t0)
        idx = bisect.bisect_left(self._t, t_target)
        candidates = [i for i in (idx - 1, idx) if 0 <= i < len(self._t)]
        if not candidates:
            return {}
        best = min(candidates, key=lambda i: abs(self._t[i] - t_target))
        return {
            "t": float(self._t[best]),
            "pv": float(self._pv[best]),
            "sp": float(self._sp[best]),
            "duty": float(self._duty[best]),
            "index": int(best),
        }

    # ---- geometria ----------------------------------------------------------
    def _plot_rect(self) -> QRectF:
        w = max(10, self.width() - MARGIN_LEFT - MARGIN_RIGHT)
        h = max(10, self.height() - MARGIN_TOP - MARGIN_BOTTOM)
        return QRectF(MARGIN_LEFT, MARGIN_TOP, w, h)

    def _current_view(self) -> tuple[float, float]:
        return self._view_t0, max(self._view_t1, self._view_t0 + 1.0)

    def _y_max(self) -> float:
        finite = [v for v in self._pv if math.isfinite(v)] + [v for v in self._sp if math.isfinite(v)]
        data_max = max(finite) if finite else 100.0
        ymax = max(data_max * 1.08, 100.0, self._y_ceiling)
        # arredonda para cima em múltiplos de 50 °C
        return math.ceil(ymax / 50.0) * 50.0

    # ---- pintura ------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#0a0f17"))
        card = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        card_path = QPainterPath()
        card_path.addRoundedRect(card, 4, 4)
        painter.fillPath(card_path, QColor("#111923"))
        painter.setPen(QPen(QColor("#22303f"), 1))
        painter.drawPath(card_path)
        plot = self._plot_rect()
        plot_path = QPainterPath()
        plot_path.addRoundedRect(plot, 3, 3)

        font = QFont(painter.font())
        font.setPointSizeF(8.5)
        painter.setFont(font)

        if not self._t:
            painter.fillPath(plot_path, QColor("#080e15"))
            painter.setPen(QPen(QColor("#1d2c3c"), 1))
            painter.drawPath(plot_path)

            title_font = QFont(self.font())
            title_font.setPointSizeF(10.5)
            title_font.setBold(True)
            painter.setFont(title_font)
            painter.setPen(QPen(QColor("#8ea1b5")))
            center_y = plot.center().y()
            painter.drawText(
                QRectF(plot.left(), center_y - 28, plot.width(), 24),
                Qt.AlignmentFlag.AlignCenter,
                "Sem dados ao vivo",
            )
            sub_font = QFont(self.font())
            sub_font.setPointSizeF(8.5)
            painter.setFont(sub_font)
            painter.setPen(QPen(QColor("#5d7186")))
            painter.drawText(
                QRectF(plot.left() + 24, center_y + 2, plot.width() - 48, 22),
                int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                "Conecte o backend e inicie um perfil para acompanhar o ciclo.",
            )
            painter.end()
            return

        t0, t1 = self._current_view()
        span = t1 - t0
        ymax = self._y_max()

        def x_of(t: float) -> float:
            return plot.left() + (t - t0) / span * plot.width()

        def y_of(temp: float) -> float:
            return plot.bottom() - max(0.0, min(ymax, temp)) / ymax * plot.height()

        def yd_of(duty: float) -> float:
            return plot.bottom() - max(0.0, min(100.0, duty)) / 100.0 * plot.height()

        # Fundo da área de plot
        painter.fillPath(plot_path, QColor("#080e15"))

        # Grade e eixos
        grid_pen = QPen(self.COLOR_GRID, 1)
        painter.setPen(grid_pen)
        n_y = 5
        for i in range(n_y + 1):
            temp = ymax * i / n_y
            y = y_of(temp)
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QPen(self.COLOR_AXIS))
            painter.drawText(
                QRectF(0, y - 9, plot.left() - 8, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{temp:.0f}",
            )
        n_x = 5
        for i in range(n_x + 1):
            tv = t0 + span * i / n_x
            x = x_of(tv)
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QPen(self.COLOR_AXIS))
            painter.drawText(
                QRectF(x - 40, plot.bottom() + 6, 80, 18),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                _axis_time(tv, span),
            )
        # Eixo direito (duty %)
        duty_pen = QPen(self.COLOR_DUTY)
        painter.setPen(duty_pen)
        for pct in (0, 25, 50, 75, 100) if self._show_duty else ():
            y = yd_of(pct)
            painter.setPen(QPen(QColor(81, 207, 102, 90)))
            painter.drawLine(QPointF(plot.right(), y), QPointF(plot.right() + 4, y))
            painter.setPen(QPen(self.COLOR_DUTY))
            painter.drawText(
                QRectF(plot.right() + 7, y - 9, 42, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                f"{pct}%",
            )

        # Rótulos dos eixos
        painter.setPen(QPen(self.COLOR_AXIS))
        painter.drawText(QRectF(6, 6, 200, 18), Qt.AlignmentFlag.AlignLeft, "Temperatura (°C)")
        painter.drawText(
            QRectF(plot.right() - 80, 6, 80, 18),
            Qt.AlignmentFlag.AlignRight,
            "Duty (%)",
        )
        if self._profile_name:
            painter.drawText(
                QRectF(plot.left(), 6, plot.width() - 120, 18),
                Qt.AlignmentFlag.AlignHCenter,
                self._profile_name,
            )

        # Faixas sombreadas de tolerância dos patamares (cementação/ciclos longos)
        for b_start, b_end, target, tol in self._bands:
            if b_end < t0 or b_start > t1 or tol <= 0.0:
                continue
            vis_start = max(b_start, t0)
            vis_end = min(b_end, t1)
            if vis_end <= vis_start:
                continue
            x0 = x_of(vis_start)
            x1 = x_of(vis_end)
            y_hi = y_of(min(ymax, target + tol))
            y_lo = y_of(max(0.0, target - tol))
            band_rect = QRectF(x0, y_hi, max(1.0, x1 - x0), max(1.0, y_lo - y_hi))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(77, 163, 255, 28))
            painter.drawRect(band_rect)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            band_pen = QPen(QColor(77, 163, 255, 120), 1, Qt.PenStyle.DotLine)
            painter.setPen(band_pen)
            painter.drawRect(band_rect)

        # Janela de índices visível (com uma amostra de folga de cada lado)
        i0 = max(0, bisect.bisect_left(self._t, t0) - 1)
        i1 = min(len(self._t), bisect.bisect_right(self._t, t1) + 1)
        if i1 - i0 < 2:
            i0 = max(0, i0 - 1)
            i1 = min(len(self._t), max(i1, i0 + 2))

        # Duty preenchido (área translúcida + linha)
        if self._show_duty and i1 - i0 >= 2:
            stride = max(1, (i1 - i0) // max(50, int(plot.width() * 2)))
            fill_path = QPainterPath()
            line_path = QPainterPath()
            first = True
            for idx in range(i0, i1, stride):
                x = x_of(self._t[idx])
                y = yd_of(self._duty[idx])
                if first:
                    fill_path.moveTo(x, plot.bottom())
                    fill_path.lineTo(x, y)
                    line_path.moveTo(x, y)
                    first = False
                else:
                    fill_path.lineTo(x, y)
                    line_path.lineTo(x, y)
            if not first:
                last_x = x_of(self._t[min(i1 - 1, len(self._t) - 1)])
                fill_path.lineTo(last_x, plot.bottom())
                fill_path.closeSubpath()
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(81, 207, 102, 34))
                painter.drawPath(fill_path)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(81, 207, 102, 175), 1.2))
                painter.drawPath(line_path)

        def draw_series(values: Sequence[float], color: QColor, width: float, dashed: bool) -> None:
            pen = QPen(color, width)
            if dashed:
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if i1 - i0 < 2:
                return
            stride = max(1, (i1 - i0) // max(100, int(plot.width() * 2.5)))
            path = QPainterPath()
            pen_down = False
            last_idx = i0
            for idx in range(i0, i1, stride):
                v = values[idx]
                last_idx = idx
                if not math.isfinite(v):
                    pen_down = False
                    continue
                x = x_of(self._t[idx])
                y = y_of(v)
                if not pen_down:
                    path.moveTo(x, y)
                    pen_down = True
                else:
                    path.lineTo(x, y)
            # garante o último ponto visível
            if last_idx != i1 - 1 and math.isfinite(values[i1 - 1]):
                x = x_of(self._t[i1 - 1])
                y = y_of(values[i1 - 1])
                if pen_down:
                    path.lineTo(x, y)
                else:
                    path.moveTo(x, y)
            painter.drawPath(path)

        if self._show_sp:
            draw_series(self._sp, self.COLOR_SP, 1.7, True)
        if self._show_pv:
            draw_series(self._pv, self.COLOR_PV, 2.1, False)

        # Marcadores de transição
        marker_font = QFont(painter.font())
        marker_font.setPointSizeF(8.0)
        painter.setFont(marker_font)
        for tm, label in self._markers:
            if t0 <= tm <= t1:
                x = x_of(tm)
                upper = label.upper()
                if "FALHA" in upper or "FAULT" in upper:
                    marker_color = QColor("#ff6b6b")
                elif "HOLD" in upper:
                    marker_color = QColor("#ff922b")
                elif "ALARME" in upper or "LOG" in upper:
                    marker_color = QColor("#ffd43b")
                else:
                    marker_color = QColor("#7f96ad")
                pen = QPen(marker_color, 1, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
                painter.setPen(QPen(marker_color.darker(130)))
                if x > plot.right() - 70:
                    rect = QRectF(x - 85, plot.top() + 3, 82, 14)
                    align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop
                else:
                    rect = QRectF(x + 3, plot.top() + 3, 110, 14)
                    align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
                painter.drawText(rect, align, label)

        # Cursor de leitura (probe sob o mouse)
        if self._probe_x is not None and self._t:
            probe = self.probe_at_x(float(self._probe_x))
            if probe:
                px = x_of(float(probe["t"]))
                painter.setPen(QPen(QColor("#64748b"), 1, Qt.PenStyle.DashLine))
                painter.drawLine(QPointF(px, plot.top()), QPointF(px, plot.bottom()))
                for key, show, color, is_duty in (
                    ("pv", self._show_pv, self.COLOR_PV, False),
                    ("sp", self._show_sp, self.COLOR_SP, False),
                    ("duty", self._show_duty, self.COLOR_DUTY, True),
                ):
                    value = probe.get(key)
                    if not show or value is None or not math.isfinite(float(value)):
                        continue
                    py = yd_of(float(value)) if is_duty else y_of(float(value))
                    painter.setPen(QPen(color))
                    painter.setBrush(color)
                    painter.drawEllipse(QPointF(px, py), 3.5, 3.5)
                    painter.setBrush(Qt.BrushStyle.NoBrush)

        # Legenda
        legend_font = QFont(painter.font())
        legend_font.setPointSizeF(8.5)
        painter.setFont(legend_font)
        fm = painter.fontMetrics()
        legend_items = [
            item
            for item, visible in (
                (("PV (°C)", self.COLOR_PV, False), self._show_pv),
                (("SP (°C)", self.COLOR_SP, True), self._show_sp),
                (("Duty (%)", self.COLOR_DUTY, False), self._show_duty),
            )
            if visible
        ]
        box_w = 78
        box_h = 18
        y = plot.top() + 20
        legend_rect = QRectF(plot.left() + 2, y - 4, box_w * max(len(legend_items), 1) + 12, box_h)
        painter.setPen(QPen(QColor("#1d2c3c"), 1))
        painter.setBrush(QColor(11, 18, 27, 235))
        painter.drawRoundedRect(legend_rect, 3, 3)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        x = plot.left() + 10
        for text, color, dashed in legend_items:
            pen = QPen(color, 2.0)
            if dashed:
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(x, y + 6), QPointF(x + 18, y + 6))
            painter.setPen(QPen(self.COLOR_TEXT))
            painter.drawText(QPointF(x + 23, y + 10), text)
            x += box_w

        painter.setPen(QPen(QColor("#2a3c50")))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(plot_path)
        painter.end()

    # ---- interação (zoom/pan) ----------------------------------------------
    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self._t:
            return
        plot = self._plot_rect()
        t0, t1 = self._current_view()
        span = t1 - t0
        delta = event.angleDelta().y()
        factor = 0.8 if delta > 0 else 1.25
        new_span = max(30.0, min(7 * 24 * 3600.0, span * factor))
        pos_x = event.position().x()
        frac = (pos_x - plot.left()) / max(1.0, plot.width())
        frac = max(0.0, min(1.0, frac))
        t_mouse = t0 + frac * span
        new_t0 = t_mouse - frac * new_span
        new_t1 = new_t0 + new_span
        if new_t0 < 0.0:
            new_t0 = 0.0
            new_t1 = new_span
        self._auto_follow = False
        self._view_t0 = new_t0
        self._view_t1 = new_t1
        self.update()
        event.accept()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._t:
            t0, t1 = self._current_view()
            self._drag = (event.position().x(), t0, t1)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag is None and self._t:
            self._probe_x = float(event.position().x())
            self.probeChanged.emit(self.probe_at_x(self._probe_x))
            self.update()
        if self._drag is not None:
            x_start, t0, t1 = self._drag
            plot = self._plot_rect()
            dx = event.position().x() - x_start
            span = t1 - t0
            dt = -dx / max(1.0, plot.width()) * span
            new_t0 = t0 + dt
            new_t1 = t1 + dt
            if new_t0 < 0.0:
                new_t1 -= new_t0
                new_t0 = 0.0
            self._auto_follow = False
            self._view_t0 = new_t0
            self._view_t1 = new_t1
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag is not None:
            self._drag = None
            self.unsetCursor()
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._probe_x is not None:
            self._probe_x = None
            self.probeChanged.emit({})
            self.update()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.follow_live()
        super().mouseDoubleClickEvent(event)
