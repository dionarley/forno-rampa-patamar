"""Ajuste automático de perfis de tratamento térmico pela geometria/massa da peça.

Cada segmento pode estar em modo ``fixed`` (valores literais do JSON — override
explícito) ou ``geometry`` (aplicar a :class:`ScalingPolicy`).  O resultado é um
novo perfil com os valores ajustados, mais uma lista de diferenças
(``valor_base -> valor_ajustado``), avisos e alerta de meio de têmpera.

Regras implementadas
--------------------
* **Patamar/encharque:** ``soak_base_min + soak_min_per_in * secao_critica_in``,
  limitado a ``[soak_floor_min, soak_ceiling_min]`` e, por padrão, nunca abaixo
  do patamar literal do segmento (piso de segurança).
* **Rampa e resfriamento controlado:** teto automático de °C/h que diminui com
  a espessura da seção e a massa da peça::

      teto = cap_base * (ref_espessura / espessura_mm) ** exp_espessura
                     * (ref_massa / massa_kg) ** exp_massa

  limitado a ``[floor_c_h, ceiling_c_h]``; a taxa ajustada é ``min(base, teto)``
  (a política nunca acelera além do valor original do segmento).
* **Atraso de início de patamar:** ``soak_delay_per_in_min * secao_critica_in``
  (limitado a ``soak_delay_max_min``), opcional.
* **Alerta de meio de têmpera:** seção crítica grande o suficiente para exigir
  óleo aquecido/agitação em vez de resfriamento rápido ou ar calmo.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field, replace
from typing import Any

from .geometry import INCH_MM, WorkpieceSpec

SCALING_POLICY_VERSION = 1
SUPPORTED_SCALING_POLICY_VERSIONS = (1,)


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


@dataclass
class ScalingPolicy:
    version: int = SCALING_POLICY_VERSION
    enabled: bool = False

    # --- patamar / encharque ------------------------------------------------
    soak_base_min: float = 20.0
    soak_min_per_in: float = 15.0
    # Regra alternativa em min/mm (ex.: austenitização 2 min/mm aço-carbono,
    # 3 min/mm aço-liga; PWHT ~1 h/25,4 mm ≈ 2,36 min/mm).  > 0 tem prioridade
    # sobre ``soak_min_per_in``; 0 mantém a regra histórica em min/in.
    soak_min_per_mm: float = 0.0
    soak_floor_min: float = 10.0
    soak_ceiling_min: float = 480.0
    soak_respect_base_min: bool = True  # nunca reduzir o patamar literal

    # --- teto de rampa ------------------------------------------------------
    ramp_cap_base_c_h: float = 600.0
    ramp_ref_thickness_mm: float = 25.0
    ramp_ref_mass_kg: float = 1.0
    ramp_thickness_exponent: float = 0.7
    ramp_mass_exponent: float = 0.25
    ramp_floor_c_h: float = 20.0
    ramp_ceiling_c_h: float = 6000.0

    # --- teto de resfriamento controlado ------------------------------------
    cooling_cap_base_c_h: float = 300.0
    cooling_ref_thickness_mm: float = 25.0
    cooling_ref_mass_kg: float = 1.0
    cooling_thickness_exponent: float = 0.7
    cooling_mass_exponent: float = 0.25
    cooling_floor_c_h: float = 10.0
    cooling_ceiling_c_h: float = 6000.0

    # --- atraso de patamar (estabilização do núcleo) ------------------------
    soak_delay_per_in_min: float = 0.0
    soak_delay_max_min: float = 60.0

    # --- alerta de meio de têmpera ------------------------------------------
    quench_air_max_in: float = 0.25
    quench_oil_threshold_in: float = 0.60

    # --- ganhos PID por faixa de carga --------------------------------------
    use_load_gain_profiles: bool = True

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.version not in SUPPORTED_SCALING_POLICY_VERSIONS:
            errors.append(
                f"scaling_policy.version {self.version!r} não suportado "
                f"(esperado {SUPPORTED_SCALING_POLICY_VERSIONS})"
            )
        numeric_fields = (
            "soak_base_min",
            "soak_min_per_in",
            "soak_min_per_mm",
            "soak_floor_min",
            "soak_ceiling_min",
            "ramp_cap_base_c_h",
            "ramp_ref_thickness_mm",
            "ramp_ref_mass_kg",
            "ramp_thickness_exponent",
            "ramp_mass_exponent",
            "ramp_floor_c_h",
            "ramp_ceiling_c_h",
            "cooling_cap_base_c_h",
            "cooling_ref_thickness_mm",
            "cooling_ref_mass_kg",
            "cooling_thickness_exponent",
            "cooling_mass_exponent",
            "cooling_floor_c_h",
            "cooling_ceiling_c_h",
            "soak_delay_per_in_min",
            "soak_delay_max_min",
            "quench_air_max_in",
            "quench_oil_threshold_in",
        )
        for name in numeric_fields:
            if not _finite(getattr(self, name)):
                errors.append(f"scaling_policy.{name} inválido")
        if errors:
            return errors
        if self.soak_base_min < 0.0 or self.soak_min_per_in < 0.0 or self.soak_min_per_mm < 0.0:
            errors.append("scaling_policy: regra de patamar não pode ser negativa")
        if self.soak_floor_min < 0.0 or self.soak_ceiling_min <= 0.0 or self.soak_floor_min > self.soak_ceiling_min:
            errors.append("scaling_policy: piso/teto de patamar inválidos (exige 0 ≤ piso ≤ teto)")
        if self.ramp_cap_base_c_h <= 0.0 or self.ramp_ref_thickness_mm <= 0.0 or self.ramp_ref_mass_kg <= 0.0:
            errors.append("scaling_policy: parâmetros de teto de rampa devem ser > 0")
        if self.ramp_floor_c_h <= 0.0 or self.ramp_ceiling_c_h < self.ramp_floor_c_h:
            errors.append("scaling_policy: piso/teto de rampa inválidos")
        if self.ramp_thickness_exponent < 0.0 or self.ramp_mass_exponent < 0.0:
            errors.append("scaling_policy: expoentes de rampa não podem ser negativos")
        if self.cooling_cap_base_c_h <= 0.0 or self.cooling_ref_thickness_mm <= 0.0 or self.cooling_ref_mass_kg <= 0.0:
            errors.append("scaling_policy: parâmetros de teto de resfriamento devem ser > 0")
        if self.cooling_floor_c_h <= 0.0 or self.cooling_ceiling_c_h < self.cooling_floor_c_h:
            errors.append("scaling_policy: piso/teto de resfriamento inválidos")
        if self.cooling_thickness_exponent < 0.0 or self.cooling_mass_exponent < 0.0:
            errors.append("scaling_policy: expoentes de resfriamento não podem ser negativos")
        if self.soak_delay_per_in_min < 0.0 or self.soak_delay_max_min < 0.0:
            errors.append("scaling_policy: atraso de patamar não pode ser negativo")
        if self.quench_air_max_in <= 0.0 or self.quench_oil_threshold_in <= 0.0:
            errors.append("scaling_policy: limites de meio de têmpera devem ser > 0")
        if self.quench_oil_threshold_in < self.quench_air_max_in:
            errors.append("scaling_policy: quench_oil_threshold_in deve ser ≥ quench_air_max_in")
        return errors

    def validated(self) -> "ScalingPolicy":
        errors = self.validate()
        if errors:
            raise ValueError("scaling_policy inválida:\n- " + "\n- ".join(errors))
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": int(self.version),
            "enabled": bool(self.enabled),
            "soak_base_min": float(self.soak_base_min),
            "soak_min_per_in": float(self.soak_min_per_in),
            "soak_min_per_mm": float(self.soak_min_per_mm),
            "soak_floor_min": float(self.soak_floor_min),
            "soak_ceiling_min": float(self.soak_ceiling_min),
            "soak_respect_base_min": bool(self.soak_respect_base_min),
            "ramp_cap_base_c_h": float(self.ramp_cap_base_c_h),
            "ramp_ref_thickness_mm": float(self.ramp_ref_thickness_mm),
            "ramp_ref_mass_kg": float(self.ramp_ref_mass_kg),
            "ramp_thickness_exponent": float(self.ramp_thickness_exponent),
            "ramp_mass_exponent": float(self.ramp_mass_exponent),
            "ramp_floor_c_h": float(self.ramp_floor_c_h),
            "ramp_ceiling_c_h": float(self.ramp_ceiling_c_h),
            "cooling_cap_base_c_h": float(self.cooling_cap_base_c_h),
            "cooling_ref_thickness_mm": float(self.cooling_ref_thickness_mm),
            "cooling_ref_mass_kg": float(self.cooling_ref_mass_kg),
            "cooling_thickness_exponent": float(self.cooling_thickness_exponent),
            "cooling_mass_exponent": float(self.cooling_mass_exponent),
            "cooling_floor_c_h": float(self.cooling_floor_c_h),
            "cooling_ceiling_c_h": float(self.cooling_ceiling_c_h),
            "soak_delay_per_in_min": float(self.soak_delay_per_in_min),
            "soak_delay_max_min": float(self.soak_delay_max_min),
            "quench_air_max_in": float(self.quench_air_max_in),
            "quench_oil_threshold_in": float(self.quench_oil_threshold_in),
            "use_load_gain_profiles": bool(self.use_load_gain_profiles),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ScalingPolicy":
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError("scaling_policy deve ser um objeto JSON")
        defaults = cls()
        kwargs: dict[str, Any] = {}
        bool_fields = ("enabled", "soak_respect_base_min", "use_load_gain_profiles")
        float_fields = (
            "soak_base_min",
            "soak_min_per_in",
            "soak_min_per_mm",
            "soak_floor_min",
            "soak_ceiling_min",
            "ramp_cap_base_c_h",
            "ramp_ref_thickness_mm",
            "ramp_ref_mass_kg",
            "ramp_thickness_exponent",
            "ramp_mass_exponent",
            "ramp_floor_c_h",
            "ramp_ceiling_c_h",
            "cooling_cap_base_c_h",
            "cooling_ref_thickness_mm",
            "cooling_ref_mass_kg",
            "cooling_thickness_exponent",
            "cooling_mass_exponent",
            "cooling_floor_c_h",
            "cooling_ceiling_c_h",
            "soak_delay_per_in_min",
            "soak_delay_max_min",
            "quench_air_max_in",
            "quench_oil_threshold_in",
        )
        try:
            for name in bool_fields:
                if name in data:
                    kwargs[name] = bool(data[name])
            for name in float_fields:
                if name in data:
                    raw = data[name]
                    if isinstance(raw, bool):
                        raise ValueError(f"'{name}' deve ser número")
                    value = float(raw)
                    if not math.isfinite(value):
                        raise ValueError(f"'{name}' deve ser finito")
                    kwargs[name] = value
            if "version" in data:
                kwargs["version"] = int(data["version"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"scaling_policy inválida: {exc}") from exc
        policy = cls(**kwargs)
        policy.validated()
        return policy


SCALING_PRESET_LABELS_PT: dict[str, str] = {
    "padrao": "Padrão",
    "conservador": "Conservador (peça grande)",
    "rapido": "Rápido (peça pequena)",
    "personalizado": "Personalizado",
}

_PRESET_OVERRIDES: dict[str, dict[str, Any]] = {
    "padrao": {},
    "conservador": {
        "soak_min_per_mm": 2.0,
        "soak_min_per_in": 50.0,
        "ramp_cap_base_c_h": 400.0,
        "ramp_thickness_exponent": 0.9,
        "ramp_mass_exponent": 0.35,
        "ramp_floor_c_h": 10.0,
        "cooling_cap_base_c_h": 200.0,
        "cooling_thickness_exponent": 0.9,
        "cooling_mass_exponent": 0.35,
        "cooling_floor_c_h": 5.0,
        "soak_delay_per_in_min": 3.0,
        "soak_delay_max_min": 120.0,
    },
    "rapido": {
        "soak_base_min": 15.0,
        "soak_min_per_mm": 1.0,
        "soak_min_per_in": 25.0,
        "soak_floor_min": 5.0,
        "ramp_cap_base_c_h": 900.0,
        "ramp_thickness_exponent": 0.5,
        "ramp_mass_exponent": 0.15,
        "cooling_cap_base_c_h": 450.0,
        "cooling_thickness_exponent": 0.5,
        "cooling_mass_exponent": 0.15,
        "soak_delay_per_in_min": 0.0,
    },
}

_PRESET_FIELDS = (
    "soak_base_min", "soak_min_per_in", "soak_min_per_mm", "soak_floor_min",
    "soak_ceiling_min", "soak_respect_base_min", "ramp_cap_base_c_h",
    "ramp_ref_thickness_mm", "ramp_ref_mass_kg", "ramp_thickness_exponent",
    "ramp_mass_exponent", "ramp_floor_c_h", "ramp_ceiling_c_h",
    "cooling_cap_base_c_h", "cooling_ref_thickness_mm", "cooling_ref_mass_kg",
    "cooling_thickness_exponent", "cooling_mass_exponent", "cooling_floor_c_h",
    "cooling_ceiling_c_h", "soak_delay_per_in_min", "soak_delay_max_min",
    "quench_air_max_in", "quench_oil_threshold_in", "use_load_gain_profiles",
)


def scaling_preset_policy(name: str, *, enabled: bool = False) -> ScalingPolicy:
    """Política dos presets da UI (``padrao``/``conservador``/``rapido``)."""
    key = str(name or "padrao")
    if key not in _PRESET_OVERRIDES:
        raise ValueError(f"preset de escalonamento desconhecido: {name!r}")
    policy = ScalingPolicy(enabled=bool(enabled), **_PRESET_OVERRIDES[key])
    return policy.validated()


def detect_scaling_preset(policy: ScalingPolicy | None) -> str:
    """Nome do preset igual à política (comparando os campos da fórmula) ou ``personalizado``."""
    if policy is None:
        return "padrao"
    for name in _PRESET_OVERRIDES:
        preset = scaling_preset_policy(name)
        match = True
        for field_name in _PRESET_FIELDS:
            preset_value = getattr(preset, field_name)
            value = getattr(policy, field_name)
            if isinstance(preset_value, bool):
                if bool(value) != preset_value:
                    match = False
                    break
            elif abs(float(value) - float(preset_value)) > 1e-9:
                match = False
                break
        if match:
            return name
    return "personalizado"


@dataclass
class FieldDiff:
    segment_index: int
    segment_name: str
    field: str
    label: str
    unit: str
    base_value: float
    adjusted_value: float
    changed: bool
    rule: str = ""
    clamped: str = ""

    def format_pt(self) -> str:
        arrow = "→" if self.changed else "="
        text = (
            f"Seg {self.segment_index + 1} ({self.segment_name}) — {self.label}: "
            f"{_fmt(self.base_value)} {arrow} {_fmt(self.adjusted_value)} {self.unit}"
        )
        if self.rule:
            text += f" [{self.rule}]"
        if self.clamped:
            text += f" (limitado: {self.clamped})"
        return text

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_index": int(self.segment_index),
            "segment_name": self.segment_name,
            "field": self.field,
            "label": self.label,
            "unit": self.unit,
            "base_value": float(self.base_value),
            "adjusted_value": float(self.adjusted_value),
            "changed": bool(self.changed),
            "rule": self.rule,
            "clamped": self.clamped,
        }


def _fmt(value: float) -> str:
    return f"{float(value):.4g}"


@dataclass
class ScaledProfileResult:
    base_profile: Any
    profile: Any
    diffs: list[FieldDiff] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    quench_alert: str = ""
    quench_medium: str = "indefinido"
    total_duration_s: float = 0.0
    base_duration_s: float = 0.0
    adjusted_segments: list[int] = field(default_factory=list)

    @property
    def changed_diffs(self) -> list[FieldDiff]:
        return [d for d in self.diffs if d.changed]

    def diff_lines_pt(self) -> list[str]:
        return [d.format_pt() for d in self.diffs]

    def changed_lines_pt(self) -> list[str]:
        return [d.format_pt() for d in self.diffs if d.changed]

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_enabled": bool(getattr(self.profile.scaling_policy, "enabled", False)),
            "adjusted_segments": list(self.adjusted_segments),
            "diffs": [d.to_dict() for d in self.diffs],
            "changed_diffs": [d.to_dict() for d in self.changed_diffs],
            "warnings": list(self.warnings),
            "quench_alert": self.quench_alert,
            "quench_medium": self.quench_medium,
            "total_duration_s": float(self.total_duration_s),
            "base_duration_s": float(self.base_duration_s),
        }


def compute_rate_cap(policy: ScalingPolicy, spec: WorkpieceSpec, *, cooling: bool = False) -> float:
    """Teto de °C/h por espessura e massa, já limitado a piso/teto da política."""
    if cooling:
        base = policy.cooling_cap_base_c_h
        ref_t = policy.cooling_ref_thickness_mm
        ref_m = policy.cooling_ref_mass_kg
        exp_t = policy.cooling_thickness_exponent
        exp_m = policy.cooling_mass_exponent
        floor = policy.cooling_floor_c_h
        ceiling = policy.cooling_ceiling_c_h
    else:
        base = policy.ramp_cap_base_c_h
        ref_t = policy.ramp_ref_thickness_mm
        ref_m = policy.ramp_ref_mass_kg
        exp_t = policy.ramp_thickness_exponent
        exp_m = policy.ramp_mass_exponent
        floor = policy.ramp_floor_c_h
        ceiling = policy.ramp_ceiling_c_h
    thickness = max(float(spec.espessura_secao_efetiva_mm), 1e-6)
    mass = max(float(spec.massa_efetiva_kg), 1e-9)
    raw = base * (ref_t / thickness) ** exp_t * (ref_m / mass) ** exp_m
    return max(floor, min(ceiling, raw))


def compute_soak_min(policy: ScalingPolicy, spec: WorkpieceSpec) -> tuple[float, str]:
    if policy.soak_min_per_mm > 0.0:
        raw = policy.soak_base_min + policy.soak_min_per_mm * float(spec.espessura_secao_efetiva_mm)
    else:
        raw = policy.soak_base_min + policy.soak_min_per_in * float(spec.secao_critica_in)
    clamped = ""
    value = raw
    if raw < policy.soak_floor_min:
        value = policy.soak_floor_min
        clamped = "piso"
    elif raw > policy.soak_ceiling_min:
        value = policy.soak_ceiling_min
        clamped = "teto"
    return float(value), clamped


def compute_soak_delay_min(policy: ScalingPolicy, spec: WorkpieceSpec) -> float:
    if policy.soak_delay_per_in_min <= 0.0:
        return 0.0
    raw = policy.soak_delay_per_in_min * float(spec.secao_critica_in)
    return float(max(0.0, min(policy.soak_delay_max_min, raw)))


def quench_advice(policy: ScalingPolicy, spec: WorkpieceSpec) -> tuple[str, str]:
    """Classifica o meio de têmpera e devolve ``(meio, alerta)``.

    ``meio`` é um de: ``ar_calmo``, ``resfriamento_rapido``, ``oleo_aquecido_agitado``.
    ``alerta`` é vazio quando não há exigência de óleo/agitação.
    """
    section_in = float(spec.secao_critica_in)
    if section_in >= policy.quench_oil_threshold_in:
        message = (
            f"Seção crítica {spec.espessura_secao_efetiva_mm:.1f} mm ({section_in:.3f} in) ≥ "
            f"{policy.quench_oil_threshold_in:g} in: usar óleo aquecido e agitado (ou meio de "
            "têmpera indicado para a liga) em vez de resfriamento rápido em água ou ar calmo; "
            "peças grossas têm risco de trinca/empenamento e gradiente centro-superfície."
        )
        return "oleo_aquecido_agitado", message
    if section_in <= policy.quench_air_max_in:
        return "ar_calmo", ""
    return "resfriamento_rapido", ""


def estimate_profile_duration_s(profile: Any, start_temp_c: float = 25.0) -> float:
    """Duração estimada das fases controladas (rampas, atraso, patamares, resfr. controlado)."""
    total = 0.0
    sp = float(start_temp_c)
    segments = list(getattr(profile, "segments", []))
    for idx, seg in enumerate(segments):
        target = float(seg.target_c)
        if abs(target - sp) > 1e-9:
            rate = max(float(seg.ramp_rate_c_h), 1e-9)
            total += abs(target - sp) / (rate / 3600.0)
        sp = target
        soak_eff_s = 0.0
        if hasattr(seg, "soak_duration_effective_s"):
            soak_eff_s = float(seg.soak_duration_effective_s)
        else:
            soak_eff_s = max(0.0, float(getattr(seg, "soak_min", 0.0))) * 60.0
        if soak_eff_s > 0.0:
            total += soak_eff_s + max(0.0, float(getattr(seg, "soak_delay_min", 0.0))) * 60.0
        if bool(seg.controlled_cooling):
            end = float(seg.cooling_end_c)
            rate = max(float(seg.cooling_rate_c_h), 1e-9)
            total += abs(sp - end) / (rate / 3600.0)
            sp = end
    return float(total)


def scale_profile(
    profile: Any,
    workpiece: WorkpieceSpec | None = None,
    policy: ScalingPolicy | None = None,
) -> ScaledProfileResult:
    """Aplica a política de escalonamento e devolve cópia ajustada + diffs.

    Não modifica o perfil de entrada.  Se a política estiver desabilitada, a
    cópia é idêntica (exceto normalização de campos) e ``diffs`` fica vazio.
    """
    # Imports locais evitam ciclo profile <-> profile_scaler.
    from .profile import Profile, Segment

    base = profile
    base.validated()
    eff_spec = workpiece if workpiece is not None else getattr(profile, "workpiece", None)
    eff_policy = policy if policy is not None else getattr(profile, "scaling_policy", None)
    if eff_policy is None:
        eff_policy = ScalingPolicy()
    if isinstance(eff_policy, dict):
        eff_policy = ScalingPolicy.from_dict(eff_policy)
    if isinstance(eff_spec, dict):
        eff_spec = WorkpieceSpec.from_dict(eff_spec)
    eff_policy.validated()
    if eff_spec is not None:
        eff_spec.validated()

    new_segments: list[Segment] = []
    diffs: list[FieldDiff] = []
    warnings: list[str] = []
    adjusted_rows: set[int] = set()

    active = bool(eff_policy.enabled) and eff_spec is not None
    if eff_policy.enabled and eff_spec is None:
        raise ValueError("escalonamento por geometria ativo, mas o perfil não tem workpiece válido")

    for idx, seg in enumerate(base.segments):
        new_seg = Segment(
            name=seg.name,
            target_c=float(seg.target_c),
            ramp_rate_c_h=float(seg.ramp_rate_c_h),
            soak_min=float(seg.soak_min),
            soak_delay_min=float(getattr(seg, "soak_delay_min", 0.0)),
            scale_mode=str(getattr(seg, "scale_mode", "fixed")),
            controlled_cooling=bool(seg.controlled_cooling),
            cooling_rate_c_h=float(seg.cooling_rate_c_h),
            cooling_end_c=float(seg.cooling_end_c),
            soak_duration_s=copy.deepcopy(getattr(seg, "soak_duration_s", None)),
            soak_strategy=str(getattr(seg, "soak_strategy", "strict_soak")),
            soak_tolerance_c=getattr(seg, "soak_tolerance_c", None),
            deviation_warn_c=float(getattr(seg, "deviation_warn_c", 10.0)),
            deviation_crit_c=float(getattr(seg, "deviation_crit_c", 25.0)),
            delta_t_max_c=float(getattr(seg, "delta_t_max_c", 40.0)),
            max_dpvdt_c_min=float(getattr(seg, "max_dpvdt_c_min", 40.0)),
            sensor_lag_max_s=float(getattr(seg, "sensor_lag_max_s", 600.0)),
            warn_action=str(getattr(seg, "warn_action", "NOTIFY_AUDIO_CMD")),
            crit_action=str(getattr(seg, "crit_action", "HOLD_SOAK")),
            runaway_action=str(getattr(seg, "runaway_action", "FAULT")),
            delta_t_action=str(getattr(seg, "delta_t_action", "FAULT")),
            sensor_lag_action=str(getattr(seg, "sensor_lag_action", "HOLD_SOAK")),
        )
        if not active or new_seg.scale_mode != "geometry":
            new_segments.append(new_seg)
            continue
        assert eff_spec is not None

        # --- rampa ----------------------------------------------------------
        ramp_cap = compute_rate_cap(eff_policy, eff_spec, cooling=False)
        raw_cap = (
            eff_policy.ramp_cap_base_c_h
            * (eff_policy.ramp_ref_thickness_mm / max(eff_spec.espessura_secao_efetiva_mm, 1e-6))
            ** eff_policy.ramp_thickness_exponent
            * (eff_policy.ramp_ref_mass_kg / max(eff_spec.massa_efetiva_kg, 1e-9))
            ** eff_policy.ramp_mass_exponent
        )
        clamped_ramp = "" if abs(raw_cap - ramp_cap) < 1e-9 else ("piso" if raw_cap < ramp_cap else "teto")
        new_ramp = min(float(seg.ramp_rate_c_h), ramp_cap)
        diffs.append(
            FieldDiff(
                segment_index=idx,
                segment_name=seg.name,
                field="ramp_rate_c_h",
                label="Taxa de rampa",
                unit="°C/h",
                base_value=float(seg.ramp_rate_c_h),
                adjusted_value=float(new_ramp),
                changed=abs(new_ramp - float(seg.ramp_rate_c_h)) > 1e-9,
                rule=f"teto geométrico {ramp_cap:.1f} °C/h",
                clamped=clamped_ramp,
            )
        )
        new_seg.ramp_rate_c_h = float(new_ramp)
        if abs(new_ramp - seg.ramp_rate_c_h) > 1e-9:
            adjusted_rows.add(idx)

        # --- patamar / atraso ----------------------------------------------
        soak_calc, soak_clamped = compute_soak_min(eff_policy, eff_spec)
        if float(seg.soak_min) > 0.0:
            if eff_policy.soak_respect_base_min:
                new_soak = max(float(seg.soak_min), soak_calc)
            else:
                new_soak = soak_calc
            diffs.append(
                FieldDiff(
                    segment_index=idx,
                    segment_name=seg.name,
                    field="soak_min",
                    label="Patamar",
                    unit="min",
                    base_value=float(seg.soak_min),
                    adjusted_value=float(new_soak),
                    changed=abs(new_soak - float(seg.soak_min)) > 1e-9,
                    rule=(
                        f"{eff_policy.soak_base_min:g} + {eff_policy.soak_min_per_mm:g}×"
                        f"{eff_spec.espessura_secao_efetiva_mm:.3f} mm = {soak_calc:.1f} min"
                        if eff_policy.soak_min_per_mm > 0.0
                        else (
                            f"{eff_policy.soak_base_min:g} + {eff_policy.soak_min_per_in:g}×"
                            f"{eff_spec.secao_critica_in:.3f} in = {soak_calc:.1f} min"
                        )
                    ),
                    clamped=soak_clamped,
                )
            )
            new_seg.soak_min = float(new_soak)
            if new_seg.soak_duration_s is not None:
                new_seg.soak_duration_s = float(new_soak) * 60.0
            if abs(new_soak - seg.soak_min) > 1e-9:
                adjusted_rows.add(idx)

            delay = compute_soak_delay_min(eff_policy, eff_spec)
            base_delay = float(getattr(seg, "soak_delay_min", 0.0))
            diffs.append(
                FieldDiff(
                    segment_index=idx,
                    segment_name=seg.name,
                    field="soak_delay_min",
                    label="Atraso de patamar",
                    unit="min",
                    base_value=base_delay,
                    adjusted_value=float(delay),
                    changed=abs(delay - base_delay) > 1e-9,
                    rule=(
                        f"{eff_policy.soak_delay_per_in_min:g} min/in × {eff_spec.secao_critica_in:.3f} in"
                        if eff_policy.soak_delay_per_in_min > 0.0
                        else "atraso automático desativado"
                    ),
                )
            )
            new_seg.soak_delay_min = float(delay)
            if abs(delay - base_delay) > 1e-9:
                adjusted_rows.add(idx)
        else:
            # Segmento sem patamar não ganha patamar/atraso automáticos.
            new_seg.soak_delay_min = 0.0

        # --- resfriamento controlado ---------------------------------------
        if bool(seg.controlled_cooling):
            cool_cap = compute_rate_cap(eff_policy, eff_spec, cooling=True)
            raw_cool_cap = (
                eff_policy.cooling_cap_base_c_h
                * (eff_policy.cooling_ref_thickness_mm / max(eff_spec.espessura_secao_efetiva_mm, 1e-6))
                ** eff_policy.cooling_thickness_exponent
                * (eff_policy.cooling_ref_mass_kg / max(eff_spec.massa_efetiva_kg, 1e-9))
                ** eff_policy.cooling_mass_exponent
            )
            clamped_cool = "" if abs(raw_cool_cap - cool_cap) < 1e-9 else ("piso" if raw_cool_cap < cool_cap else "teto")
            new_cool = min(float(seg.cooling_rate_c_h), cool_cap)
            diffs.append(
                FieldDiff(
                    segment_index=idx,
                    segment_name=seg.name,
                    field="cooling_rate_c_h",
                    label="Taxa de resfriamento",
                    unit="°C/h",
                    base_value=float(seg.cooling_rate_c_h),
                    adjusted_value=float(new_cool),
                    changed=abs(new_cool - float(seg.cooling_rate_c_h)) > 1e-9,
                    rule=f"teto geométrico {cool_cap:.1f} °C/h",
                    clamped=clamped_cool,
                )
            )
            new_seg.cooling_rate_c_h = float(new_cool)
            if abs(new_cool - seg.cooling_rate_c_h) > 1e-9:
                adjusted_rows.add(idx)

        new_segments.append(new_seg)

    quench_medium = "indefinido"
    quench_alert = ""
    if eff_spec is not None:
        quench_medium, quench_alert = quench_advice(eff_policy, eff_spec)
        if quench_alert:
            warnings.append(quench_alert)

    eff_profile = Profile(
        name=base.name,
        description=base.description,
        material=base.material,
        max_temp_c=float(base.max_temp_c),
        segments=new_segments,
        schema_version=base.schema_version,
        workpiece=copy.deepcopy(eff_spec),
        scaling_policy=copy.deepcopy(eff_policy),
        gain_profiles=copy.deepcopy(getattr(base, "gain_profiles", [])),
        carburizing=copy.deepcopy(getattr(base, "carburizing", None)),
        taxonomy_path=getattr(base, "taxonomy_path", None),
        catalog_version=getattr(base, "catalog_version", None),
        data_source_ref=getattr(base, "data_source_ref", None),
        cooling_medium=getattr(base, "cooling_medium", None),
        atmosphere=getattr(base, "atmosphere", None),
        soak_rule_min_per_mm=getattr(base, "soak_rule_min_per_mm", None),
    )
    # Validação final (garante que valores ajustados respeitam limites absolutos).
    eff_profile.validated()
    total_s = estimate_profile_duration_s(eff_profile)
    return ScaledProfileResult(
        base_profile=base,
        profile=eff_profile,
        diffs=diffs,
        warnings=warnings,
        quench_alert=quench_alert,
        quench_medium=quench_medium,
        total_duration_s=total_s,
        base_duration_s=float(estimate_profile_duration_s(base)),
        adjusted_segments=sorted(adjusted_rows),
    )


def scale_profile_all_segments(
    profile: Any,
    workpiece: WorkpieceSpec | None = None,
    policy: ScalingPolicy | None = None,
) -> ScaledProfileResult:
    """Escala **todos** os segmentos (runtime da UI), sem alterar o perfil recebido.

    Força ``enabled=True`` e ``scale_mode='geometry'`` em todos os segmentos da
    cópia efetiva; regras de segurança da política (nunca acelerar rampa, pisos)
    continuam valendo. O JSON/perfil original não é modificado.
    """
    effective = copy.deepcopy(profile)
    eff_policy = copy.deepcopy(policy) if policy is not None else (
        copy.deepcopy(getattr(effective, "scaling_policy", None)) or ScalingPolicy()
    )
    if isinstance(eff_policy, dict):
        eff_policy = ScalingPolicy.from_dict(eff_policy)
    eff_policy.enabled = True
    eff_policy.validated()
    if workpiece is not None:
        effective.workpiece = copy.deepcopy(workpiece)
    for seg in effective.segments:
        seg.scale_mode = "geometry"
    effective.scaling_policy = eff_policy
    return scale_profile(effective, workpiece=effective.workpiece, policy=eff_policy)


def format_hours_minutes(seconds: float, *, zero: str = "0min") -> str:
    """Formata duração em hora/minuto compacto: ``1h30min``, ``2h``, ``45min``."""
    if not _finite(seconds):
        return "—"
    total_min = max(0, int(round(float(seconds) / 60.0)))
    h, m = divmod(total_min, 60)
    if h and m:
        return f"{h}h{m:02d}min"
    if h:
        return f"{h}h"
    if m:
        return f"{m}min"
    return zero


def format_duration_pt(seconds: float) -> str:
    if not _finite(seconds):
        return "—"
    total = max(0, int(round(float(seconds))))
    if total < 60:
        return f"{total} s"
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h{m:02d}min" if m else f"{h}h"
    if s:
        return f"{m}min{s:02d}s"
    return f"{m}min"
