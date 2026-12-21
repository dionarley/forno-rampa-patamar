"""Preview 2D leve (QPainter) para contornos CAD — sem OpenGL."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..io.cad_loader import CadPreview


class CadPreviewWidget(QWidget):
    """Desenha contornos/polilinha de um :class:`CadPreview` escalados na caixa."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(110)
        self.setMaximumHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._preview: CadPreview | None = None
        self._placeholder = "Sem arquivo CAD carregado"
        self.setToolTip("Prévia 2D leve do contorno CAD (projeção em QPainter)")

    # ---- API ---------------------------------------------------------------
    def preview(self) -> CadPreview | None:
        return self._preview

    def set_preview(self, preview: CadPreview | None, placeholder: str | None = None) -> None:
        self._preview = preview
        if placeholder is not None:
            self._placeholder = placeholder
        self.update()

    def clear(self, placeholder: str = "Sem arquivo CAD carregado") -> None:
        self._preview = None
        self._placeholder = placeholder
        self.update()

    # ---- desenho -----------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802 (API Qt)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = self.rect()
            painter.fillRect(rect, QColor("#f8f9fa"))
            painter.setPen(QPen(QColor("#ced4da"), 1))
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
            preview = self._preview
            if preview is None or not preview.loops:
                painter.setPen(QColor("#868e96"))
                text = self._placeholder
                if preview is not None and preview.label:
                    text = f"{preview.label} — sem contornos 2D"
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)
                return
            xs = [p[0] for loop in preview.loops for p in loop if len(loop) >= 2]
            ys = [p[1] for loop in preview.loops for p in loop if len(loop) >= 2]
            if not xs or not ys:
                return
            min_x, max_x = min(xs), max(xs)
            min_y, max_y = min(ys), max(ys)
            bw = max(max_x - min_x, 1e-9)
            bh = max(max_y - min_y, 1e-9)
            margin_left, margin_right, margin_top, margin_bottom = 10.0, 10.0, 18.0, 16.0
            avail_w = max(10.0, rect.width() - margin_left - margin_right)
            avail_h = max(10.0, rect.height() - margin_top - margin_bottom)
            scale = min(avail_w / bw, avail_h / bh)
            origin_x = margin_left + (avail_w - bw * scale) / 2.0
            origin_y = margin_top + (avail_h - bh * scale) / 2.0

            def to_widget(x: float, y: float) -> tuple[float, float]:
                return (
                    origin_x + (x - min_x) * scale,
                    # Inverte Y para manter orientação matemática (para cima).
                    origin_y + (max_y - y) * scale,
                )

            pen = QPen(QColor("#1971c2"), 1.6)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            for loop in preview.loops:
                if len(loop) < 2:
                    continue
                points = [to_widget(x, y) for x, y in loop]
                for (x1, y1), (x2, y2) in zip(points, points[1:]):
                    painter.drawLine(round(x1), round(y1), round(x2), round(y2))
                if len(points) >= 2 and points[0] != points[-1]:
                    painter.drawLine(round(points[-1][0]), round(points[-1][1]), round(points[0][0]), round(points[0][1]))

            # Rótulo e dimensões da bbox 2D.
            painter.setPen(QColor("#495057"))
            label = preview.label or "Prévia CAD"
            painter.drawText(6, 12, label)
            dims = f"{bw:.1f} × {bh:.1f} mm"
            painter.setPen(QColor("#868e96"))
            painter.drawText(rect.adjusted(0, 0, -6, -2), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, dims)
        finally:
            painter.end()
