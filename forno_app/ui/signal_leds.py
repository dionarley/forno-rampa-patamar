"""Indicadores LED de sinalização (verde, laranja e vermelho) desenhados em QPainter.

O widget espelha o estado lógico de :class:`forno_app.core.signaling.SignalCommand`
e pode ser usado compacto na barra de status ou ampliado na bancada de teste.
Quando o comando ainda não foi confirmado no hardware (modo simulado), os LEDs
são exibidos com um anel tracejado e o tooltip informa o motivo.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.signaling import BEACON_BY_MODE, OFF_SIGNAL, SignalCommand

_LED_ORDER: tuple[tuple[str, str, str], ...] = (
    ("green", "verde", "#2fb344"),
    ("amber", "laranja", "#f08c00"),
    ("red", "vermelho", "#e03131"),
)
_LABELS_COMPACT: dict[str, str] = {
    "green": "verde (conclusão)",
    "amber": "laranja (aviso)",
    "red": "vermelho (falha)",
}


class SignalLedWidget(QWidget):
    """Três LEDs físicos/lógicos: verde, laranja e vermelho."""

    def __init__(self, parent: QWidget | None = None, *, compact: bool = True) -> None:
        super().__init__(parent)
        self._compact = bool(compact)
        self._mode = "off"
        self._simulated = False
        self._detail = ""
        self._command: SignalCommand | None = None
        if self._compact:
            self.setFixedSize(60, 22)
            self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        else:
            self.setMinimumSize(260, 78)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip("LEDs de sinalização desligados")
        self.setAccessibleName("LEDs de sinalização: verde desligado, laranja desligado, vermelho desligado")

    # ---- estado ---------------------------------------------------------------
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def green(self) -> bool:
        return self._mode in ("run", "notice")

    @property
    def amber(self) -> bool:
        return self._mode in ("hold", "warning")

    @property
    def red(self) -> bool:
        return self._mode == "danger"

    # Aliases explícitos para leitura em testes e integrações.
    green_on = green
    amber_on = amber
    red_on = red

    @property
    def simulated(self) -> bool:
        return self._simulated

    @property
    def command(self) -> SignalCommand | None:
        return self._command

    def set_command(
        self,
        command: SignalCommand | None,
        *,
        sent: bool = False,
        detail: str = "",
    ) -> None:
        self._command = command if isinstance(command, SignalCommand) else None
        self._mode = self._command.mode if self._command is not None else "off"
        self._simulated = not bool(sent)
        self._detail = str(detail or "")
        if self._mode in ("run", "notice"):
            state_txt = "verde aceso"
        elif self._mode in ("hold", "warning"):
            state_txt = "laranja aceso"
        elif self._mode == "danger":
            state_txt = "vermelho aceso"
        else:
            state_txt = "todos apagados"
        self.setAccessibleName(f"LEDs de sinalização: {state_txt}")
        if self._command is not None and self._command.active:
            tip = self._command.label_pt()
        else:
            tip = "LEDs de sinalização desligados"
        if self._detail:
            tip = f"{tip}\n{self._detail}"
        if self._simulated and self._command is not None and self._command.active:
            tip += "\n(modo simulado — ainda não confirmado no hardware)"
        self.setToolTip(tip)
        self.update()

    def set_mode(self, mode: str) -> None:
        """Atalho para estados sem detalhe (usado em testes e pré-visualização)."""
        normalized = str(mode or "off").strip().lower()
        if normalized not in ("off", "run", "hold", "notice", "warning", "danger"):
            raise ValueError(f"modo de LED inválido: {mode!r}")
        if normalized == "off":
            self.set_command(OFF_SIGNAL, sent=True, detail="")
            return
        cmd = SignalCommand(
            mode=normalized,
            buzzer=False,
            beacon=BEACON_BY_MODE[normalized],
        )
        self.set_command(cmd, sent=True, detail="")

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(60, 22) if self._compact else QSize(320, 78)

    # ---- desenho --------------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width = self.width()
        height = self.height()
        active = {"green": self.green, "amber": self.amber, "red": self.red}
        if self._compact:
            diameter = 12.0
            gap = 6.0
            total = len(_LED_ORDER) * diameter + (len(_LED_ORDER) - 1) * gap
            x = (width - total) / 2.0
            y = (height - diameter) / 2.0
            for key, _label, color_hex in _LED_ORDER:
                self._paint_led(painter, QRectF(x, y, diameter, diameter), color_hex, active[key])
                x += diameter + gap
            return
        margin = 8.0
        col_w = (width - 2.0 * margin) / len(_LED_ORDER)
        diameter = 36.0
        text_color = self.palette().color(self.foregroundRole())
        for index, (key, label, color_hex) in enumerate(_LED_ORDER):
            cx = margin + col_w * index + col_w / 2.0
            rect = QRectF(cx - diameter / 2.0, 8.0, diameter, diameter)
            self._paint_led(painter, rect, color_hex, active[key])
            painter.setPen(text_color)
            font = painter.font()
            font.setPointSize(8)
            font.setBold(bool(active[key]))
            painter.setFont(font)
            text_rect = QRectF(margin + col_w * index, 48.0, col_w, 22.0)
            painter.drawText(
                text_rect,
                int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop),
                label.upper(),
            )

    def _paint_led(self, painter: QPainter, rect: QRectF, color_hex: str, on: bool) -> None:
        if on:
            color = QColor(color_hex)
        elif self._simulated and self._mode != "off":
            color = QColor("#3f4854")
        else:
            color = QColor("#343b44")
        painter.setBrush(color)
        if on:
            border = QColor("#f8fafc")
            border.setAlpha(180)
        else:
            border = QColor("#6b7280")
        pen = QPen(border)
        pen.setWidthF(1.2)
        painter.setPen(pen)
        painter.drawEllipse(rect)
        if on:
            highlight = QRectF(
                rect.x() + rect.width() * 0.22,
                rect.y() + rect.height() * 0.16,
                rect.width() * 0.30,
                rect.height() * 0.24,
            )
            glow = QColor("#ffffff")
            glow.setAlpha(120)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(highlight)
        if self._simulated:
            ring_pen = QPen(QColor("#94a3b8"))
            ring_pen.setWidthF(1.0)
            ring_pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(ring_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            outer = rect.adjusted(-2.0, -2.0, 2.0, 2.0)
            painter.drawEllipse(outer)
