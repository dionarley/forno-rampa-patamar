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

from .carburizing import GUARD_ACTIONS, SOAK_STRATEGIES, CarburizingConfig
from .geometry import WorkpieceSpec
from .load_profiles import LoadGainProfile
from .profile_scaler import ScalingPolicy

# Limites físicos/operacionais do forno (podem ser ajustados no perfil até este teto).
HARD_MAX_TEMP_C = 1200.0
MAX_RAMP_RATE_C_H = 6000.0  # 100 °C/min
MAX_SOAK_MIN = 10000.0
MAX_SOAK_DURATION_S = MAX_SOAK_MIN * 60.0
MIN_COOL_END_C = 20.0
DEFAULT_PROFILE_MAX_C = 1100.0
DEFAULT_SOAK_TOLERANCE_C = 3.0
PROFILE_SCHEMA_VERSION = 2
SUPPORTED_PROFILE_SCHEMA_VERSIONS = (1, 2)
SCALE_MODES = ("fixed", "geometry")
# Metadados opcionais de processo (indicativos; não alteram a execução do forno).
COOLING_MEDIA = ("ar", "ar_forcado", "oleo", "agua", "salmoura", "sal", "gas", "forno")
ATMOSPHERES = ("ar", "protetora", "endotermica", "caixa", "vacuo", "gas", "sal")
MAX_SOAK_RULE_MIN_PER_MM = 20.0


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
    # --- cementação em caixa / processos longos (opcionais) -----------------
    # Duração exata do patamar em segundos; se None, usa soak_min*60. Quando
    # informada no JSON prevalece sobre soak_min (que é sincronizado em from_dict).
    soak_duration_s: float | None = None
    soak_strategy: str = "strict_soak"  # "strict_soak" | "accumulated_soak"
    soak_tolerance_c: float | None = None  # tolerância de contagem do patamar (°C)
    deviation_warn_c: float = 10.0
    deviation_crit_c: float = 25.0
    delta_t_max_c: float = 40.0
    max_dpvdt_c_min: float = 40.0
    sensor_lag_max_s: float = 600.0
    warn_action: str = "NOTIFY_AUDIO_CMD"
    crit_action: str = "HOLD_SOAK"
    runaway_action: str = "FAULT"
    delta_t_action: str = "FAULT"
    sensor_lag_action: str = "HOLD_SOAK"

    @property
    def soak_duration_effective_s(self) -> float:
        if self.soak_duration_s is not None:
            return max(0.0, float(self.soak_duration_s))
        return max(0.0, float(self.soak_min) * 60.0)

    def effective_soak_tolerance_c(self, default_c: float = 3.0) -> float:
        if self.soak_tolerance_c is not None:
            return max(0.0, float(self.soak_tolerance_c))
        return max(0.0, float(default_c))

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
    def validate(
        self,
        index: int = 0,
        is_last: bool = True,
        max_temp_c: float = DEFAULT_PROFILE_MAX_C,
        *,
        allow_intermediate_cooling: bool = False,
    ) -> list[str]:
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
        if self.soak_duration_s is not None:
            if not _is_finite(self.soak_duration_s):
                errors.append(f"{tag}: soak_duration_s inválido")
            elif not (0.0 <= float(self.soak_duration_s) <= MAX_SOAK_DURATION_S):
                errors.append(
                    f"{tag}: soak_duration_s {self.soak_duration_s:g} s fora de [0, {MAX_SOAK_DURATION_S:g}]"
                )
        if self.soak_strategy not in SOAK_STRATEGIES:
            errors.append(
                f"{tag}: soak_strategy {self.soak_strategy!r} inválido (use {', '.join(SOAK_STRATEGIES)})"
            )
        if self.soak_tolerance_c is not None:
            if not _is_finite(self.soak_tolerance_c) or not (0.0 < float(self.soak_tolerance_c) <= 100.0):
                errors.append(f"{tag}: soak_tolerance_c deve estar em (0, 100] °C")
        if not _is_finite(self.deviation_warn_c) or float(self.deviation_warn_c) <= 0.0:
            errors.append(f"{tag}: deviation_warn_c deve ser > 0")
        elif not _is_finite(self.deviation_crit_c) or float(self.deviation_crit_c) < float(self.deviation_warn_c):
            errors.append(f"{tag}: deviation_crit_c deve ser >= deviation_warn_c")
        if not _is_finite(self.delta_t_max_c) or float(self.delta_t_max_c) <= 0.0:
            errors.append(f"{tag}: delta_t_max_c deve ser > 0")
        if not _is_finite(self.max_dpvdt_c_min) or float(self.max_dpvdt_c_min) <= 0.0:
            errors.append(f"{tag}: max_dpvdt_c_min deve ser > 0")
        if not _is_finite(self.sensor_lag_max_s) or float(self.sensor_lag_max_s) < 0.0:
            errors.append(f"{tag}: sensor_lag_max_s deve ser >= 0")
        for field_name in (
            "warn_action",
            "crit_action",
            "runaway_action",
            "delta_t_action",
            "sensor_lag_action",
        ):
            value = getattr(self, field_name)
            if value not in GUARD_ACTIONS:
                errors.append(
                    f"{tag}: {field_name} {value!r} inválido (use {', '.join(GUARD_ACTIONS)})"
                )
        if self.scale_mode not in SCALE_MODES:
            errors.append(f"{tag}: scale_mode {self.scale_mode!r} inválido (use {', '.join(SCALE_MODES)})")
        if self.controlled_cooling:
            if not is_last and not allow_intermediate_cooling:
                errors.append(
                    f"{tag}: resfriamento controlado só é permitido no último segmento "
                    "(ou em segmento intermediário de perfil de cementação em caixa)"
                )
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
            "soak_duration_s": float(self.soak_duration_effective_s),
            "soak_delay_min": float(self.soak_delay_min),
            "soak_strategy": self.soak_strategy,
            "soak_tolerance_c": (
                float(self.soak_tolerance_c) if self.soak_tolerance_c is not None else None
            ),
            "deviation_warn_c": float(self.deviation_warn_c),
            "deviation_crit_c": float(self.deviation_crit_c),
            "delta_t_max_c": float(self.delta_t_max_c),
            "max_dpvdt_c_min": float(self.max_dpvdt_c_min),
            "sensor_lag_max_s": float(self.sensor_lag_max_s),
            "warn_action": self.warn_action,
            "crit_action": self.crit_action,
            "runaway_action": self.runaway_action,
            "delta_t_action": self.delta_t_action,
            "sensor_lag_action": self.sensor_lag_action,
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
            soak_duration_raw = data.get("soak_duration_s")
            soak_duration_s = (
                None
                if soak_duration_raw is None
                else _as_float(soak_duration_raw, "soak_duration_s")
            )
            if soak_duration_s is not None:
                # soak_duration_s é a fonte exata; soak_min acompanha para exibição.
                soak_min = soak_duration_s / 60.0
            soak_delay = _as_float(data.get("soak_delay_min", 0.0), "soak_delay_min")
            scale_mode = str(data.get("scale_mode", "fixed"))
            controlled = bool(data.get("controlled_cooling", False))
            cooling_rate = _as_float(data.get("cooling_rate_c_h", 120.0), "cooling_rate_c_h")
            cooling_end = _as_float(data.get("cooling_end_c", 80.0), "cooling_end_c")
            name = str(data.get("name", "Segmento"))
            soak_strategy = str(data.get("soak_strategy", "strict_soak"))
            tolerance_raw = data.get("soak_tolerance_c")
            soak_tolerance_c = (
                None if tolerance_raw is None else _as_float(tolerance_raw, "soak_tolerance_c")
            )
            deviation_warn = _as_float(data.get("deviation_warn_c", 10.0), "deviation_warn_c")
            deviation_crit = _as_float(data.get("deviation_crit_c", 25.0), "deviation_crit_c")
            delta_t_max = _as_float(data.get("delta_t_max_c", 40.0), "delta_t_max_c")
            max_dpvdt = _as_float(data.get("max_dpvdt_c_min", 40.0), "max_dpvdt_c_min")
            sensor_lag = _as_float(data.get("sensor_lag_max_s", 600.0), "sensor_lag_max_s")
            warn_action = str(data.get("warn_action", "NOTIFY_AUDIO_CMD"))
            crit_action = str(data.get("crit_action", "HOLD_SOAK"))
            runaway_action = str(data.get("runaway_action", "FAULT"))
            delta_t_action = str(data.get("delta_t_action", "FAULT"))
            sensor_lag_action = str(data.get("sensor_lag_action", "HOLD_SOAK"))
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
            soak_duration_s=soak_duration_s,
            soak_strategy=soak_strategy,
            soak_tolerance_c=soak_tolerance_c,
            deviation_warn_c=deviation_warn,
            deviation_crit_c=deviation_crit,
            delta_t_max_c=delta_t_max,
            max_dpvdt_c_min=max_dpvdt,
            sensor_lag_max_s=sensor_lag,
            warn_action=warn_action,
            crit_action=crit_action,
            runaway_action=runaway_action,
            delta_t_action=delta_t_action,
            sensor_lag_action=sensor_lag_action,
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
    carburizing: CarburizingConfig | None = None
    # Metadados opcionais de rastreabilidade (catálogo aberto/taxonomia).
    # Ausentes em perfis legados; só são serializados quando informados.
    taxonomy_path: str | None = None
    catalog_version: str | None = None
    data_source_ref: str | None = None
    # Metadados opcionais de processo (indicativos, exibidos na UI e relatórios).
    cooling_medium: str | None = None
    atmosphere: str | None = None
    soak_rule_min_per_mm: float | None = None

    @property
    def max_target_c(self) -> float:
        """Maior temperatura-alvo entre os segmentos (0 se não houver segmentos).

        É a temperatura que o processo realmente pede da liga; ``max_temp_c`` é o
        teto de segurança do forno/perfil (com folga) e não deve ser confundido
        com a temperatura de trabalho ao comparar com a faixa típica da liga.
        """
        return max((float(seg.target_c) for seg in self.segments), default=0.0)

    @property
    def is_carburizing(self) -> bool:
        """True para perfis com bloco ``carburizing`` ou regras de processo próprias.

        Não usa a mera presença de ``soak_duration_s`` (que :meth:`Segment.to_dict`
        sempre serializa): perfis comuns salvos/reabertos continuam sendo perfis
        comuns, sem pré-voo de cementação nem supervisão multiponto.
        """
        if self.carburizing is not None:
            return True
        defaults = Segment()
        for seg in self.segments:
            if seg.soak_tolerance_c is not None:
                return True
            for field_name in (
                "soak_strategy",
                "deviation_warn_c",
                "deviation_crit_c",
                "delta_t_max_c",
                "max_dpvdt_c_min",
                "sensor_lag_max_s",
                "warn_action",
                "crit_action",
                "runaway_action",
                "delta_t_action",
                "sensor_lag_action",
            ):
                if getattr(seg, field_name) != getattr(defaults, field_name):
                    return True
        return False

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
        allow_intermediate = self.carburizing is not None
        for i, seg in enumerate(self.segments):
            errors.extend(
                seg.validate(
                    i,
                    is_last=(i == len(self.segments) - 1),
                    max_temp_c=self.max_temp_c,
                    allow_intermediate_cooling=allow_intermediate,
                )
            )
        if self.carburizing is not None:
            for msg in self.carburizing.validate():
                errors.append(msg)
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
        for field_name in ("taxonomy_path", "catalog_version", "data_source_ref"):
            value = getattr(self, field_name)
            if value is not None and not isinstance(value, str):
                errors.append(f"{field_name} deve ser string ou null")
        if self.cooling_medium is not None and self.cooling_medium not in COOLING_MEDIA:
            errors.append(
                f"cooling_medium {self.cooling_medium!r} inválido (use {', '.join(COOLING_MEDIA)})"
            )
        if self.atmosphere is not None and self.atmosphere not in ATMOSPHERES:
            errors.append(
                f"atmosphere {self.atmosphere!r} inválido (use {', '.join(ATMOSPHERES)})"
            )
        if self.soak_rule_min_per_mm is not None:
            if not _is_finite(self.soak_rule_min_per_mm) or not (
                0.0 < float(self.soak_rule_min_per_mm) <= MAX_SOAK_RULE_MIN_PER_MM
            ):
                errors.append(
                    f"soak_rule_min_per_mm deve estar em (0, {MAX_SOAK_RULE_MIN_PER_MM:g}] min/mm"
                )
        return errors

    def validated(self) -> "Profile":
        errors = self.validate()
        if errors:
            raise ValueError("perfil inválido:\n- " + "\n- ".join(errors))
        return self

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema_version": int(self.schema_version),
            "name": self.name,
            "description": self.description,
            "material": self.material,
            "max_temp_c": float(self.max_temp_c),
            "workpiece": self.workpiece.to_dict() if self.workpiece is not None else None,
            "scaling_policy": self.scaling_policy.to_dict() if self.scaling_policy is not None else None,
            "gain_profiles": [gp.to_dict() for gp in (self.gain_profiles or [])],
            "carburizing": self.carburizing.to_dict() if self.carburizing is not None else None,
            "segments": [s.to_dict() for s in self.segments],
        }
        # Metadados opcionais: só entram no JSON quando informados (perfis
        # legados permanecem byte-a-byte compatíveis no roundtrip).
        for field_name in (
            "taxonomy_path",
            "catalog_version",
            "data_source_ref",
            "cooling_medium",
            "atmosphere",
        ):
            value = getattr(self, field_name)
            if isinstance(value, str) and value.strip():
                data[field_name] = value.strip()
        if self.soak_rule_min_per_mm is not None:
            data["soak_rule_min_per_mm"] = float(self.soak_rule_min_per_mm)
        return data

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
        carb_raw = data.get("carburizing")
        if carb_raw is None:
            carburizing = None
        elif isinstance(carb_raw, dict):
            carburizing = CarburizingConfig.from_dict(carb_raw)
        else:
            raise ValueError("'carburizing' deve ser um objeto JSON ou null")
        optional_meta: dict[str, str | None] = {}
        for field_name in ("taxonomy_path", "catalog_version", "data_source_ref"):
            raw_meta = data.get(field_name)
            if raw_meta is None:
                optional_meta[field_name] = None
            elif isinstance(raw_meta, str):
                optional_meta[field_name] = raw_meta.strip() or None
            else:
                raise ValueError(f"'{field_name}' deve ser string ou null")
        for field_name in ("cooling_medium", "atmosphere"):
            raw_meta = data.get(field_name)
            if raw_meta is None:
                optional_meta[field_name] = None
            elif isinstance(raw_meta, str):
                normalized = raw_meta.strip().lower()
                optional_meta[field_name] = normalized or None
            else:
                raise ValueError(f"'{field_name}' deve ser string ou null")
        soak_rule_raw = data.get("soak_rule_min_per_mm")
        if soak_rule_raw is None:
            soak_rule_min_per_mm = None
        else:
            soak_rule_min_per_mm = _as_float(soak_rule_raw, "soak_rule_min_per_mm")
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
            carburizing=carburizing,
            soak_rule_min_per_mm=soak_rule_min_per_mm,
            **optional_meta,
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
            soak_eff_s = seg.soak_duration_effective_s
            if soak_eff_s > 0.0:
                soak_s = soak_eff_s + max(0.0, float(seg.soak_delay_min)) * 60.0
                points.append((t, sp, idx))
                t += soak_s
                points.append((t, sp, idx))
            if seg.controlled_cooling:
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
