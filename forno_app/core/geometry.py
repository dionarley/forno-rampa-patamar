"""Modelo geométrico e de carga térmica da peça (WorkpieceSpec).

A geometria entra no escalonamento de perfis (``profile_scaler``) por meio de
duas grandezas físicas principais:

* ``espessura_secao_mm`` / ``secao_critica_in`` — distância característica de
  difusão térmica até o núcleo.  Para um cilindro sólido é o raio (D/2); para
  um tubo é a espessura da parede ((D - d)/2); para um bloco é metade da menor
  dimensão.  Pode ser informada explicitamente para geometrias ``custom`` ou
  para sobrescrever a convenção geométrica.
* ``massa_efetiva_kg`` / ``massa_termica_relativa`` — massa da carga (calculada
  pelo volume e densidade, ou sobrescrita explicitamente), usada para limitar
  a taxa de rampa/resfriamento e escalar limites de segurança/PID.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

INCH_MM = 25.4
DEFAULT_DENSITY_KG_M3 = 7850.0  # aços liga / aço-carbono
REFERENCE_MASS_KG = 1.0         # massa de referência para inércia relativa

GEOMETRY_TYPES: tuple[str, ...] = ("cilindro_solido", "tubo_oco", "bloco", "custom")

GEOMETRY_LABELS_PT: dict[str, str] = {
    "cilindro_solido": "Cilindro sólido (eixo/barrar)",
    "tubo_oco": "Tubo oco (parede)",
    "bloco": "Bloco / seção retangular",
    "custom": "Personalizado",
}


def _finite_positive(value: Any) -> bool:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v > 0.0


def _as_optional_float(value: Any, name: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"'{name}' deve ser número")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"'{name}' deve ser número") from exc
    if not math.isfinite(result):
        raise ValueError(f"'{name}' deve ser finito")
    return result


@dataclass
class WorkpieceSpec:
    """Geometria, liga e massa da peça carregada no forno."""

    material_liga: str = "SAE_4140"
    geometria: str = "cilindro_solido"
    diametro_mm: float = 0.0
    diametro_interno_mm: float | None = None
    comprimento_mm: float = 0.0
    espessura_secao_mm: float | None = None
    densidade_kg_m3: float = DEFAULT_DENSITY_KG_M3
    # Sobrescrita explícita da massa. None/0 => massa calculada pela geometria.
    massa_kg: float | None = None
    # Opcionais para bloco (se omitidos, usa diametro_mm como lado quadrado)
    # e para geometria custom (volume informado diretamente).
    largura_mm: float | None = None
    altura_mm: float | None = None
    volume_mm3: float | None = None
    # Nome de um perfil de ganhos específico (opcional).
    gain_profile: str | None = None

    # ---- geometria efetiva --------------------------------------------------
    @property
    def _bloco_lado_a_mm(self) -> float:
        return float(self.largura_mm) if self.largura_mm is not None else float(self.diametro_mm)

    @property
    def _bloco_lado_b_mm(self) -> float:
        return float(self.altura_mm) if self.altura_mm is not None else float(self.diametro_mm)

    def volume_calculado_mm3(self) -> float:
        geom = self.geometria
        if geom == "custom":
            return float(self.volume_mm3) if self.volume_mm3 is not None else 0.0
        if geom == "cilindro_solido":
            d = float(self.diametro_mm)
            return math.pi * (d ** 2) / 4.0 * float(self.comprimento_mm)
        if geom == "tubo_oco":
            d = float(self.diametro_mm)
            di = float(self.diametro_interno_mm or 0.0)
            return math.pi * (d ** 2 - di ** 2) / 4.0 * float(self.comprimento_mm)
        if geom == "bloco":
            return self._bloco_lado_a_mm * self._bloco_lado_b_mm * float(self.comprimento_mm)
        return 0.0

    @property
    def espessura_secao_efetiva_mm(self) -> float:
        """Distância característica de difusão térmica até o núcleo (mm)."""
        if self.espessura_secao_mm is not None:
            return float(self.espessura_secao_mm)
        geom = self.geometria
        if geom == "cilindro_solido":
            return float(self.diametro_mm) / 2.0
        if geom == "tubo_oco":
            return (float(self.diametro_mm) - float(self.diametro_interno_mm or 0.0)) / 2.0
        if geom == "bloco":
            dims = [self._bloco_lado_a_mm, self._bloco_lado_b_mm, float(self.comprimento_mm)]
            return min(dims) / 2.0
        # custom sem espessura explícita: usa raio equivalente do diâmetro se houver.
        return float(self.diametro_mm) / 2.0

    @property
    def secao_critica_in(self) -> float:
        """Seção crítica em polegadas (regra de encharque dos perfis)."""
        return self.espessura_secao_efetiva_mm / INCH_MM

    @property
    def massa_calculada_kg(self) -> float:
        vol_mm3 = self.volume_calculado_mm3()
        return vol_mm3 * float(self.densidade_kg_m3) * 1e-9

    @property
    def massa_efetiva_kg(self) -> float:
        """Massa usada nos cálculos: sobrescrita explícita ou calculada."""
        if self.massa_kg is not None and float(self.massa_kg) > 0.0:
            return float(self.massa_kg)
        return self.massa_calculada_kg

    @property
    def massa_override(self) -> bool:
        return self.massa_kg is not None and float(self.massa_kg) > 0.0

    @property
    def massa_termica_relativa(self) -> float:
        """Massa efetiva em relação à carga de referência de 1 kg."""
        return self.massa_efetiva_kg / REFERENCE_MASS_KG

    @property
    def inercia_termica(self) -> float:
        """Alias descritivo para :attr:`massa_termica_relativa`."""
        return self.massa_termica_relativa

    # ---- validação ----------------------------------------------------------
    def validate(self) -> list[str]:
        errors: list[str] = []
        if not isinstance(self.material_liga, str) or not self.material_liga.strip():
            errors.append("material_liga não pode ser vazio")
        if self.geometria not in GEOMETRY_TYPES:
            errors.append(
                f"geometria {self.geometria!r} inválida (use {', '.join(GEOMETRY_TYPES)})"
            )
        if not _finite_positive(self.densidade_kg_m3):
            errors.append("densidade_kg_m3 deve ser finita e > 0")
        if self.densidade_kg_m3 is not None and (
            not math.isfinite(float(self.densidade_kg_m3)) or not (100.0 <= float(self.densidade_kg_m3) <= 25000.0)
        ):
            errors.append("densidade_kg_m3 fora da faixa plausível [100, 25000] kg/m³")

        geom = self.geometria
        if geom in ("cilindro_solido", "tubo_oco"):
            if not _finite_positive(self.diametro_mm):
                errors.append("diametro_mm deve ser > 0")
            if not _finite_positive(self.comprimento_mm):
                errors.append("comprimento_mm deve ser > 0")
            if geom == "tubo_oco":
                if self.diametro_interno_mm is None or not _finite_positive(self.diametro_interno_mm):
                    errors.append("tubo_oco exige diametro_interno_mm > 0")
                elif _finite_positive(self.diametro_mm) and float(self.diametro_interno_mm) >= float(self.diametro_mm):
                    errors.append("diametro_interno_mm deve ser menor que diametro_mm")
        elif geom == "bloco":
            if self.diametro_mm is not None and float(self.diametro_mm) < 0:
                errors.append("diametro_mm (lado do bloco) não pode ser negativo")
            if self.largura_mm is not None and not _finite_positive(self.largura_mm):
                errors.append("largura_mm deve ser > 0")
            if self.altura_mm is not None and not _finite_positive(self.altura_mm):
                errors.append("altura_mm deve ser > 0")
            if not _finite_positive(self._bloco_lado_a_mm) or not _finite_positive(self._bloco_lado_b_mm):
                errors.append("bloco exige dimensões positivas (diametro_mm ou largura/altura)")
            if not _finite_positive(self.comprimento_mm):
                errors.append("comprimento_mm deve ser > 0")
        elif geom == "custom":
            if self.volume_mm3 is not None and not _finite_positive(self.volume_mm3):
                errors.append("volume_mm3 deve ser > 0 quando informado")
            if not self.massa_override and not _finite_positive(self.volume_mm3):
                errors.append("geometria custom exige volume_mm3 ou massa_kg de sobrescrita")

        if self.espessura_secao_mm is not None:
            if not _finite_positive(self.espessura_secao_mm):
                errors.append("espessura_secao_mm deve ser > 0 quando informada")
        elif geom == "custom" and not _finite_positive(self.diametro_mm):
            errors.append("geometria custom exige espessura_secao_mm (ou diametro_mm como fallback)")

        if self.massa_kg is not None:
            if not _finite_positive(self.massa_kg):
                errors.append("massa_kg deve ser > 0 quando informada (use null/0 para calcular)")
        if not errors:
            if not (self.massa_efetiva_kg > 0.0 and math.isfinite(self.massa_efetiva_kg)):
                errors.append("massa efetiva resultou inválida (<= 0)")
            if not (self.espessura_secao_efetiva_mm > 0.0 and math.isfinite(self.espessura_secao_efetiva_mm)):
                errors.append("espessura de seção efetiva resultou inválida (<= 0)")
        return errors

    def validated(self) -> "WorkpieceSpec":
        errors = self.validate()
        if errors:
            raise ValueError("peça inválida:\n- " + "\n- ".join(errors))
        return self

    # ---- (de)serialização ---------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "material_liga": self.material_liga,
            "geometria": self.geometria,
            "diametro_mm": float(self.diametro_mm),
            "diametro_interno_mm": (
                float(self.diametro_interno_mm) if self.diametro_interno_mm is not None else None
            ),
            "comprimento_mm": float(self.comprimento_mm),
            "largura_mm": float(self.largura_mm) if self.largura_mm is not None else None,
            "altura_mm": float(self.altura_mm) if self.altura_mm is not None else None,
            "volume_mm3": float(self.volume_mm3) if self.volume_mm3 is not None else None,
            "espessura_secao_mm": (
                float(self.espessura_secao_mm) if self.espessura_secao_mm is not None else None
            ),
            "densidade_kg_m3": float(self.densidade_kg_m3),
            # massa_kg no JSON é informativa (efetiva); massa_override diz se
            # deve ser tratada como sobrescrita ao recarregar.
            "massa_kg": round(float(self.massa_efetiva_kg), 6),
            "massa_override": bool(self.massa_override),
            "massa_calculada_kg": round(float(self.massa_calculada_kg), 6),
            "espessura_secao_efetiva_mm": round(float(self.espessura_secao_efetiva_mm), 4),
            "secao_critica_in": round(float(self.secao_critica_in), 6),
            "massa_termica_relativa": round(float(self.massa_termica_relativa), 6),
            "gain_profile": self.gain_profile,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkpieceSpec":
        if not isinstance(data, dict):
            raise ValueError("workpiece deve ser um objeto JSON")
        try:
            massa_raw = data.get("massa_kg")
            massa_val = _as_optional_float(massa_raw, "massa_kg")
            if massa_val is not None and massa_val <= 0.0:
                massa_val = None
            if "massa_override" in data:
                massa_override = bool(data.get("massa_override"))
                massa_val = massa_val if massa_override else None
            spec = cls(
                material_liga=str(data.get("material_liga", "SAE_4140")),
                geometria=str(data.get("geometria", "cilindro_solido")),
                diametro_mm=_as_optional_float(data.get("diametro_mm", 0.0), "diametro_mm") or 0.0,
                diametro_interno_mm=_as_optional_float(data.get("diametro_interno_mm"), "diametro_interno_mm"),
                comprimento_mm=_as_optional_float(data.get("comprimento_mm", 0.0), "comprimento_mm") or 0.0,
                largura_mm=_as_optional_float(data.get("largura_mm"), "largura_mm"),
                altura_mm=_as_optional_float(data.get("altura_mm"), "altura_mm"),
                volume_mm3=_as_optional_float(data.get("volume_mm3"), "volume_mm3"),
                espessura_secao_mm=_as_optional_float(data.get("espessura_secao_mm"), "espessura_secao_mm"),
                densidade_kg_m3=_as_optional_float(
                    data.get("densidade_kg_m3", DEFAULT_DENSITY_KG_M3), "densidade_kg_m3"
                )
                or DEFAULT_DENSITY_KG_M3,
                massa_kg=massa_val,
                gain_profile=(
                    str(data.get("gain_profile")) if data.get("gain_profile") not in (None, "") else None
                ),
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"workpiece inválido: {exc}") from exc
        spec.validated()
        return spec

    def summary_pt(self) -> str:
        section = self.espessura_secao_efetiva_mm
        return (
            f"{self.material_liga} — {GEOMETRY_LABELS_PT.get(self.geometria, self.geometria)} — "
            f"massa {self.massa_efetiva_kg:.3f} kg — seção {section:.1f} mm ({self.secao_critica_in:.3f} in)"
        )
