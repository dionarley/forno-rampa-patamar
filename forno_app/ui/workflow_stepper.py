"""Cabeçalho de workflow em etapas (Preparar → Conferir → Executar → Registrar).

Widget de pintura própria: cada etapa é uma pílula clicável; o estado visual
(atual/concluída/bloqueada/pronta) é definido pelo `MainWindow`, que também
valida as portas de avanço ao receber `stepClicked`.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

WORKFLOW_STEPS: tuple[tuple[str, str], ...] = (
    ("preparar", "1 · Preparar"),
    ("conferir", "2 · Conferir"),
    ("executar", "3 · Executar"),
    ("registrar", "4 · Registrar"),
)


class WorkflowStepper(QWidget):
    stepClicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._steps = [label for _key, label in WORKFLOW_STEPS]
        self._current = 0
        self._unlocked: set[int] = {0}
        self._ready: set[int] = set()
        self.setMinimumHeight(40)
        self.setToolTip(
            "Workflow da tarefa: Preparar (peça/perfil) → Conferir (prévia e alertas) → "
            "Executar (telemetria) → Registrar (documentos do ciclo). Clique numa etapa liberada."
        )

    @property
    def current_step(self) -> int:
        return self._current

    @property
    def step_count(self) -> int:
        return len(self._steps)

    def set_state(
        self, current: int, unlocked: set[int] | None = None, ready: set[int] | None = None
    ) -> None:
        self._current = int(current)
        self._unlocked = set(unlocked) if unlocked is not None else {self._current}
        self._ready = set(ready) if ready is not None else set()
        self.update()

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802 - assinatura Qt
        width = max(self.width(), 1)
        index = int(event.position().x() // (width / len(self._steps))) if event.position() else 0
        index = max(0, min(index, len(self._steps) - 1))
        self.stepClicked.emit(index)
        super().mousePressEvent(event)

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - assinatura Qt
        painter = QPainter(self)
        if painter is None:
            return
        try:
            width = max(self.width(), 1)
            height = max(self.height(), 1)
            painter.fillRect(self.rect(), QColor("#101926"))
            margin = 4
            gap = 6
            slot_w = (width - 2 * margin - gap * (len(self._steps) - 1)) / len(self._steps)
            font = QFont(self.font())
            font.setBold(True)
            font.setPointSize(10)
            painter.setFont(font)
            for idx, label in enumerate(self._steps):
                x = margin + idx * (slot_w + gap)
                rect = (int(x), 5, int(slot_w), height - 10)
                is_current = idx == self._current
                is_done = idx < self._current
                is_ready = idx in self._ready and not is_current
                is_unlocked = idx in self._unlocked or idx <= self._current
                if is_done:
                    fill, border, text = QColor("#2b8a3e"), QColor("#2b8a3e"), QColor("#ffffff")
                    display = "✓ " + label
                elif is_current:
                    fill, border, text = QColor("#274156"), QColor("#74c0fc"), QColor("#dbe6f0")
                    display = label
                elif is_ready:
                    fill, border, text = QColor("#101926"), QColor("#ffd43b"), QColor("#ffd43b")
                    display = label + " ●"
                elif is_unlocked:
                    fill, border, text = QColor("#16222f"), QColor("#64748b"), QColor("#b6c6d8")
                    display = label
                else:
                    fill, border, text = QColor("#101926"), QColor("#2a3644"), QColor("#64748b")
                    display = label
                pen = QPen(border)
                pen.setWidth(2 if is_current or is_ready else 1)
                painter.setPen(pen)
                painter.setBrush(fill)
                painter.drawRoundedRect(*rect, 10, 10)
                painter.setPen(text)
                painter.drawText(
                    rect[0], rect[1], rect[2], rect[3],
                    Qt.AlignmentFlag.AlignCenter, display,
                )
                if idx < len(self._steps) - 1:
                    arrow_pen = QPen(QColor("#64748b"))
                    painter.setPen(arrow_pen)
                    ax = rect[0] + rect[2] + gap // 2
                    painter.drawText(ax - 4, 6, 8, height - 12, Qt.AlignmentFlag.AlignCenter, "›")
        finally:
            painter.end()
