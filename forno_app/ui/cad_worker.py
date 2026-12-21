"""Worker Qt para carregar arquivos CAD fora da thread da interface."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal

from ..core.geometry import DEFAULT_DENSITY_KG_M3, DEFAULT_SHAPE_FACTOR
from ..io.cad_loader import inspect_cad, workpiece_from_inspection


class CadLoadWorker(QThread):
    """Lê/inspeciona um arquivo CAD em segundo plano.

    Emite ``inspected`` quando o arquivo é 2D (DXF/SVG) e ainda não há
    extrusão informada (a UI habilita o campo de extrusão e aguarda o valor),
    ``loaded`` com um ``CadLoadResult`` quando o workpiece está completo, ou
    ``failed`` com uma mensagem legível.
    """

    loaded = Signal(object)     # CadLoadResult
    inspected = Signal(object)  # CadInspection (2D aguardando extrusão)
    failed = Signal(str)        # mensagem legível

    def __init__(
        self,
        path: str | Path,
        *,
        unit: str = "mm",
        extrusion_mm: float | None = None,
        body_index: int | None = None,
        densidade_kg_m3: float = DEFAULT_DENSITY_KG_M3,
        material_liga: str = "SAE_4140",
        fator_forma_secao: float = DEFAULT_SHAPE_FACTOR,
        secao_override_mm: float | None = None,
        gain_profile: str | None = None,
        request_id: int = 0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.path = str(path)
        self.request_id = int(request_id)
        self.kwargs = dict(
            unit=unit,
            extrusion_mm=extrusion_mm,
            body_index=body_index,
            densidade_kg_m3=float(densidade_kg_m3),
            material_liga=material_liga,
            fator_forma_secao=float(fator_forma_secao),
            secao_override_mm=secao_override_mm,
            gain_profile=gain_profile,
        )

    def run(self) -> None:  # noqa: D401
        try:
            inspection = inspect_cad(self.path, unit=str(self.kwargs["unit"]))
            extrusion = self.kwargs.get("extrusion_mm")
            if inspection.is_2d and (extrusion is None or float(extrusion) <= 0.0):
                self.inspected.emit(inspection)
                return
            result = workpiece_from_inspection(
                inspection,
                extrusion_mm=extrusion if inspection.is_2d else None,
                body_index=self.kwargs.get("body_index"),
                densidade_kg_m3=float(self.kwargs["densidade_kg_m3"]),
                material_liga=str(self.kwargs["material_liga"]),
                fator_forma_secao=float(self.kwargs["fator_forma_secao"]),
                secao_override_mm=self.kwargs.get("secao_override_mm"),
                gain_profile=self.kwargs.get("gain_profile"),
            )
        except Exception as exc:  # nunca deixa exceção matar a thread
            self.failed.emit(str(exc))
            return
        self.loaded.emit(result)
