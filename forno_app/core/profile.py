"""Perfil de tratamento térmico: modelo, validação e (de)serialização JSON.

Um perfil é uma lista de segmentos. Cada segmento executa:
  1. rampa de temperatura desde o setpoint atual até ``target_c`` na taxa
     ``ramp_rate_c_h`` (°C/h);
  2. patamar opcional em ``target_c`` por ``soak_min`` minutos;
  3. ao final do último segmento, resfriamento:
       - ``controlled_cooling=True`` -> descida controlada a ``cooling_rate_c_h``
         até ``cooling_end_c`` (o forno só aquece; o PID segura a queda);
       - ``controlled_cooling=False`` -> forno desliga (duty 0) e aguarda
         ``pv <= cooling_end_c`` (resfriamento natural).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .geometry import WorkpieceSpec
from .load_profiles import LoadGainProfile
from .profile_scaler import ScalingPolicy

# Limites físicos/operacionais do forno (podem ser ajustados no perfil até este teto).
HARD_MAX_TEMP_C = 1200.0
MAX_RAMP_RATE_C_H = 6000.0  # 100 °C/min
MAX_SOAK_MIN = 10000.0
MIN_COOL_END_C = 20.0
DEFAULT_PROFILE_MAX_C = 1100.0
DEFAULT_SOAK_TOLERANCE_C = 3.0
PROFILE_SCHEMA_VERSION = 2
SUPPORTED_PROFILE_SCHEMA_VERSIONS = (1, 2)
SCALE_MODES = ("fixed", "geometry")


class RateUnit(str, Enum):
    C_PER_H = "c_h"      # °C por hora
    C_PER_MIN = "c_min"  # °C por minuto


def c_min_to_c_h(value_c_min: float) -> float:
    """Converte °C/min para °C/h."""
    return float(value_c_min) * 60.0


def c_h_to_c_min(value_c_h: float) -> float:
    """Converte °C/h para °C/min."""
    return float(value_c_h) / 60.0


@dataclass
class Segment:
    name: str = "Segmento"
    target_c: float = 100.0
    ramp_rate_c_h: float = 300.0
    soak_min: float = 0.0
    soak_delay_min: float = 0.0
    scale_mode: str = "fixed"  # "fixed" (literal/override) ou "geometry"
    controlled_cooling: bool = False
    cooling_rate_c_h: float = 120.0
    cooling_end_c: float = 80.0

    # ---- taxa em unidades alternativas -------------------------------------
    @property
    def ramp_rate_c_min(self) -> float:
        return c_h_to_c_min(self.ramp_rate_c_h)

    @property
    def cooling_rate_c_min(self) -> float:
        return c_h_to_c_min(self.cooling_rate_c_h)

    def get_ramp_rate(self, unit: RateUnit) -> float:
        if unit == RateUnit.C_PER_MIN:
            return self.ramp_rate_c_min
        return self.ramp_rate_c_h

    def set_ramp_rate(self, value: float, unit: RateUnit) -> None:
        self.ramp_rate_c_h = c_min_to_c_h(value) if unit == RateUnit.C_PER_MIN else float(value)

    def get_cooling_rate(self, unit: RateUnit) -> float:
        if unit == RateUnit.C_PER_MIN:
            return self.cooling_rate_c_min
        return self.cooling_rate_c_h

    def set_cooling_rate(self, value: float, unit: RateUnit) -> None:
        self.cooling_rate_c_h = c_min_to_c_h(value) if unit == RateUnit.C_PER_MIN else float(value)

    # ---- validação ----------------------------------------------------------
    def validate(self, index: int = 0, is_last: bool = True, max_temp_c: float = DEFAULT_PROFILE_MAX_C) -> list[str]:
        errors: list[str] = []
        tag = f"Segmento {index + 1}"
        if not isinstance(self.name, str) or not self.name.strip():
            errors.append(f"{tag}: nome não pode ser vazio")
        if not _is_finite(self.target_c):
            errors.append(f"{tag}: temperatura alvo inválida")
        elif not (0.0 < self.target_c <= max_temp_c + 1e-9):
            errors.append(f"{tag}: temperatura alvo {self.target_c:g} °C fora da faixa (0, {max_temp_c:g}] °C")
        if not _is_finite(self.ramp_rate_c_h):
            errors.append(f"{tag}: taxa de rampa inválida")
        elif not (0.0 < self.ramp_rate_c_h <= MAX_RAMP_RATE_C_H):
            errors.append(f"{tag}: taxa de rampa {self.ramp_rate_c_h:g} °C/h fora da faixa (0, {MAX_RAMP_RATE_C_H:g}]")
        if not _is_finite(self.soak_min):
            errors.append(f"{tag}: tempo de patamar inválido")
        elif not (0.0 <= self.soak_min <= MAX_SOAK_MIN):
            errors.append(f"{tag}: tempo de patamar {self.soak_min:g} min fora de [0, {MAX_SOAK_MIN:g}]")
        if not _is_finite(self.soak_delay_min):
            errors.append(f"{tag}: atraso de patamar inválido")
        elif not (0.0 <= self.soak_delay_min <= MAX_SOAK_MIN):
            errors.append(
                f"{tag}: atraso de patamar {self.soak_delay_min:g} min fora de [0, {MAX_SOAK_MIN:g}]"
            )
        if self.scale_mode not in SCALE_MODES:
            errors.append(f"{tag}: scale_mode {self.scale_mode!r} inválido (use {', '.join(SCALE_MODES)})")
        if self.controlled_cooling:
            if not is_last:
                errors.append(f"{tag}: resfriamento controlado só é permitido no último segmento")
            if not _is_finite(self.cooling_rate_c_h):
                errors.append(f"{tag}: taxa de resfriamento inválida")
            elif not (0.0 < self.cooling_rate_c_h <= MAX_RAMP_RATE_C_H):
                errors.append(f"{tag}: taxa de resfriamento {self.cooling_rate_c_h:g} °C/h fora da faixa (0, {MAX_RAMP_RATE_C_H:g}]")
            if not _is_finite(self.cooling_end_c):
                errors.append(f"{tag}: temperatura final de resfriamento inválida")
            elif not (MIN_COOL_END_C <= self.cooling_end_c < self.target_c):
                errors.append(
                    f"{tag}: temperatura final de resfriamento {self.cooling_end_c:g} °C deve estar em "
                    f"[{MIN_COOL_END_C:g}, {self.target_c:g}) °C"
                )
        else:
            if not _is_finite(self.cooling_end_c):
                errors.append(f"{tag}: temperatura final de resfriamento inválida")
            elif not (MIN_COOL_END_C <= self.cooling_end_c <= HARD_MAX_TEMP_C):
                errors.append(f"{tag}: temperatura final de resfriamento {self.cooling_end_c:g} °C inválida")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "target_c": float(self.target_c),
            "ramp_rate_c_h": float(self.ramp_rate_c_h),
            "soak_min": float(self.soak_min),
            "soak_delay_min": float(self.soak_delay_min),
            "scale_mode": self.scale_mode,
            "controlled_cooling": bool(self.controlled_cooling),
            "cooling_rate_c_h": float(self.cooling_rate_c_h),
            "cooling_end_c": float(self.cooling_end_c),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Segment":
        if not isinstance(data, dict):
            raise ValueError("segmento deve ser um objeto JSON")
        try:
            target_c = _as_float(data.get("target_c", 100.0), "target_c")
            ramp_rate_c_h = _as_float(data.get("ramp_rate_c_h", 300.0), "ramp_rate_c_h")
            soak_min = _as_float(data.get("soak_min", 0.0), "soak_min")
            soak_delay = _as_float(data.get("soak_delay_min", 0.0), "soak_delay_min")
            scale_mode = str(data.get("scale_mode", "fixed"))
            controlled = bool(data.get("controlled_cooling", False))
            cooling_rate = _as_float(data.get("cooling_rate_c_h", 120.0), "cooling_rate_c_h")
            cooling_end = _as_float(data.get("cooling_end_c", 80.0), "cooling_end_c")
            name = str(data.get("name", "Segmento"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"segmento inválido: {exc}") from exc
        return cls(
            name=name,
            target_c=target_c,
            ramp_rate_c_h=ramp_rate_c_h,
            soak_min=soak_min,
            soak_delay_min=soak_delay,
            scale_mode=scale_mode,
            controlled_cooling=controlled,
            cooling_rate_c_h=cooling_rate,
            cooling_end_c=cooling_end,
        )


@dataclass
class Profile:
    name: str = "Novo perfil"
    description: str = ""
    material: str = "SAE 4140"
    max_temp_c: float = DEFAULT_PROFILE_MAX_C
    segments: list[Segment] = field(default_factory=list)
    schema_version: int = PROFILE_SCHEMA_VERSION
    workpiece: WorkpieceSpec | None = None
    scaling_policy: ScalingPolicy = field(default_factory=ScalingPolicy)
    gain_profiles: list[LoadGainProfile] = field(default_factory=list)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.schema_version not in SUPPORTED_PROFILE_SCHEMA_VERSIONS:
            errors.append(
                f"schema_version {self.schema_version!r} não suportado "
                f"(esperado {SUPPORTED_PROFILE_SCHEMA_VERSIONS})"
            )
        if not isinstance(self.name, str) or not self.name.strip():
            errors.append("nome do perfil não pode ser vazio")
        if not _is_finite(self.max_temp_c):
            errors.append("max_temp_c inválido")
        elif not (50.0 <= self.max_temp_c <= HARD_MAX_TEMP_C):
            errors.append(f"max_temp_c {self.max_temp_c:g} °C fora da faixa [50, {HARD_MAX_TEMP_C:g}] °C")
        if not self.segments:
            errors.append("perfil precisa de ao menos 1 segmento")
        for i, seg in enumerate(self.segments):
            errors.extend(seg.validate(i, is_last=(i == len(self.segments) - 1), max_temp_c=self.max_temp_c))
        if self.workpiece is not None:
            for msg in self.workpiece.validate():
                errors.append(f"workpiece: {msg}")
        if self.scaling_policy is None:
            errors.append("scaling_policy ausente")
        else:
            for msg in self.scaling_policy.validate():
                errors.append(msg)
        if self.gain_profiles is not None:
            for i, gp in enumerate(self.gain_profiles):
                for msg in gp.validate():
                    errors.append(f"gain_profiles[{i}]: {msg}")
        if self.scaling_policy is not None and self.scaling_policy.enabled and self.workpiece is None:
            errors.append("scaling_policy.enabled=true exige bloco 'workpiece' válido")
        return errors

    def validated(self) -> "Profile":
        errors = self.validate()
        if errors:
            raise ValueError("perfil inválido:\n- " + "\n- ".join(errors))
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": int(self.schema_version),
            "name": self.name,
            "description": self.description,
            "material": self.material,
            "max_temp_c": float(self.max_temp_c),
            "workpiece": self.workpiece.to_dict() if self.workpiece is not None else None,
            "scaling_policy": self.scaling_policy.to_dict() if self.scaling_policy is not None else None,
            "gain_profiles": [gp.to_dict() for gp in (self.gain_profiles or [])],
            "segments": [s.to_dict() for s in self.segments],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Profile":
        if not isinstance(data, dict):
            raise ValueError("perfil JSON deve ser um objeto")
        segments_raw = data.get("segments", [])
        if not isinstance(segments_raw, list):
            raise ValueError("'segments' deve ser uma lista")
        try:
            max_temp = _as_float(data.get("max_temp_c", DEFAULT_PROFILE_MAX_C), "max_temp_c")
            segments = [Segment.from_dict(item) for item in segments_raw]
        except (TypeError, ValueError) as exc:
            raise ValueError(str(exc)) from exc
        try:
            version = int(data.get("schema_version", 1))
        except (TypeError, ValueError) as exc:
            raise ValueError("schema_version inválido") from exc
        if version not in SUPPORTED_PROFILE_SCHEMA_VERSIONS:
            raise ValueError(
                f"schema_version {version!r} não suportado (esperado {SUPPORTED_PROFILE_SCHEMA_VERSIONS})"
            )
        # Migração transparente de perfis legados (schema 1) para o schema atual.
        workpiece_data = data.get("workpiece")
        workpiece: WorkpieceSpec | None = None
        if workpiece_data is not None:
            if not isinstance(workpiece_data, dict):
                raise ValueError("'workpiece' deve ser um objeto JSON ou null")
            workpiece = WorkpieceSpec.from_dict(workpiece_data)
        scaling_data = data.get("scaling_policy")
        if scaling_data is None:
            scaling_policy = ScalingPolicy()
        elif isinstance(scaling_data, dict):
            scaling_policy = ScalingPolicy.from_dict(scaling_data)
        else:
            raise ValueError("'scaling_policy' deve ser um objeto JSON ou null")
        gain_raw = data.get("gain_profiles", [])
        if gain_raw is None:
            gain_raw = []
        if not isinstance(gain_raw, list):
            raise ValueError("'gain_profiles' deve ser uma lista")
        gain_profiles = [LoadGainProfile.from_dict(item) for item in gain_raw]
        profile = cls(
            name=str(data.get("name", "")),
            description=str(data.get("description", "")),
            material=str(data.get("material", "")),
            max_temp_c=max_temp,
            segments=segments,
            schema_version=PROFILE_SCHEMA_VERSION,
            workpiece=workpiece,
            scaling_policy=scaling_policy,
            gain_profiles=gain_profiles,
        )
        profile.validated()
        return profile

    @classmethod
    def from_json(cls, text: str) -> "Profile":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON inválido: {exc}") from exc
        return cls.from_dict(data)

    def preview_curve(self, start_temp_c: float = 25.0, dt_s: float = 10.0) -> list[tuple[float, float, int]]:
        """Prévia teórica da curva SP (t_s, sp_c, seg_idx).

        Inclui rampas, patamares e, se o último segmento tiver resfriamento
        controlado, a rampa de resfriamento. Resfriamento natural não é
        extrapolado (o forno depende da inércia térmica).
        """
        points: list[tuple[float, float, int]] = []
        t = 0.0
        sp = float(start_temp_c)
        points.append((t, sp, 0))
        for idx, seg in enumerate(self.segments):
            target = float(seg.target_c)
            if abs(target - sp) > 1e-9:
                rate_per_s = max(seg.ramp_rate_c_h, 1e-9) / 3600.0
                duration = abs(target - sp) / rate_per_s
                steps = max(2, int(math.ceil(duration / max(dt_s, 0.1))) + 1)
                sp0 = sp
                for k in range(1, steps + 1):
                    tk = t + duration * k / steps
                    spk = sp0 + (target - sp0) * k / steps
                    points.append((tk, spk, idx))
                t += duration
                sp = target
            if float(seg.soak_min) > 0.0:
                soak_s = (float(seg.soak_min) + max(0.0, float(seg.soak_delay_min))) * 60.0
                points.append((t, sp, idx))
                t += soak_s
                points.append((t, sp, idx))
            if idx == len(self.segments) - 1 and seg.controlled_cooling:
                end_c = float(seg.cooling_end_c)
                rate_per_s = max(seg.cooling_rate_c_h, 1e-9) / 3600.0
                duration = abs(sp - end_c) / rate_per_s
                steps = max(2, int(math.ceil(duration / max(dt_s, 0.1))) + 1)
                sp0 = sp
                for k in range(1, steps + 1):
                    tk = t + duration * k / steps
                    spk = sp0 + (end_c - sp0) * k / steps
                    points.append((tk, spk, idx))
                t += duration
                sp = end_c
        return points


def _is_finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _as_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"'{name}' deve ser número")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"'{name}' deve ser número") from exc
    if not math.isfinite(result):
        raise ValueError(f"'{name}' deve ser finito")
    return result
