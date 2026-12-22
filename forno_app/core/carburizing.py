"""Supervisão de processos longos de cementação em caixa (pack carburizing).

Este módulo concentra o domínio específico de ciclos longos (12–48 h ou mais):

* estratégias de patamar ``strict_soak`` e ``accumulated_soak``;
* ações configuráveis ``LOG_ONLY``, ``HOLD_SOAK``, ``NOTIFY_AUDIO_CMD`` e
  ``FAULT`` (este último sempre com latch e reset manual no motor);
* supervisão multiponto ``PV_controle`` × ``PV_carga``/``PV_aux`` com limites
  por segmento (``deviation_warn``, ``deviation_crit``, ``delta_t_max``,
  ``runaway`` por ``dPV/dt`` e atraso de sensor);
* estimativa **indicativa** da profundidade de camada (``d ∝ √t``, com fator de
  Arrhenius aproximado), que nunca substitui metalografia/amostra de teste.

O núcleo é síncrono e sem dependência de Qt ou de relógio de parede: o motor
fornece ``dt_s`` e a leitura do sensor a cada passo.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .safety import FaultCode

GAS_CONSTANT_J_MOL_K = 8.314462618

CASE_DEPTH_DISCLAIMER_PT = (
    "Estimativa indicativa de camada (d ∝ √t): depende do meio cementante, "
    "temperatura real, teor de carbono e agitação. Confirmar por metalografia "
    "ou amostra de teste acompanhando a carga."
)

DEFAULT_PREFLIGHT_ITEMS = (
    "Caixa cementante vedada (pasta/argila refratária) e sem vazamento de carvão",
    "Folga de expansão térmica entre peças, caixa e resistências",
    "Termopar de controle íntegro e posicionado na câmara/carga",
    "Corte físico independente ativo (contator/termostato limite) testado",
)


class SoakStrategy(str, Enum):
    STRICT_SOAK = "strict_soak"
    ACCUMULATED_SOAK = "accumulated_soak"


SOAK_STRATEGIES = tuple(s.value for s in SoakStrategy)


class GuardAction(str, Enum):
    LOG_ONLY = "LOG_ONLY"
    HOLD_SOAK = "HOLD_SOAK"
    NOTIFY_AUDIO_CMD = "NOTIFY_AUDIO_CMD"
    FAULT = "FAULT"


GUARD_ACTIONS = tuple(a.value for a in GuardAction)

_ACTION_SEVERITY = {
    GuardAction.LOG_ONLY.value: 1,
    GuardAction.NOTIFY_AUDIO_CMD.value: 2,
    GuardAction.HOLD_SOAK.value: 3,
    GuardAction.FAULT.value: 4,
}


def action_severity(action: str | None) -> int:
    if not action:
        return 0
    return int(_ACTION_SEVERITY.get(str(action), 0))


@dataclass
class CarburizingConfig:
    """Bloco opcional ``carburizing`` de um perfil de cementação em caixa."""

    version: int = 1
    box_seal_required: bool = True
    case_depth_target_mm: float | None = None
    case_depth_k_mm_sqrt_h: float = 0.45
    case_depth_ref_temp_c: float = 900.0
    activation_energy_j_mol: float = 140000.0
    require_aux_sensor: bool = False
    preflight_items: list[str] = field(default_factory=lambda: list(DEFAULT_PREFLIGHT_ITEMS))

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.version != 1:
            errors.append(f"carburizing.version {self.version!r} não suportado (esperado 1)")
        if not _finite(self.case_depth_k_mm_sqrt_h) or self.case_depth_k_mm_sqrt_h <= 0.0:
            errors.append("carburizing.case_depth_k_mm_sqrt_h deve ser > 0")
        if not _finite(self.case_depth_ref_temp_c) or not (-50.0 <= self.case_depth_ref_temp_c <= 1200.0):
            errors.append("carburizing.case_depth_ref_temp_c fora da faixa (-50, 1200] °C")
        if not _finite(self.activation_energy_j_mol) or self.activation_energy_j_mol < 0.0:
            errors.append("carburizing.activation_energy_j_mol deve ser >= 0")
        if self.case_depth_target_mm is not None:
            if not _finite(self.case_depth_target_mm) or self.case_depth_target_mm <= 0.0:
                errors.append("carburizing.case_depth_target_mm deve ser > 0 quando informado")
        if not isinstance(self.preflight_items, list) or not all(
            isinstance(item, str) and item.strip() for item in self.preflight_items
        ):
            errors.append("carburizing.preflight_items deve ser uma lista de textos não vazios")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": int(self.version),
            "box_seal_required": bool(self.box_seal_required),
            "case_depth_target_mm": (
                float(self.case_depth_target_mm) if self.case_depth_target_mm is not None else None
            ),
            "case_depth_k_mm_sqrt_h": float(self.case_depth_k_mm_sqrt_h),
            "case_depth_ref_temp_c": float(self.case_depth_ref_temp_c),
            "activation_energy_j_mol": float(self.activation_energy_j_mol),
            "require_aux_sensor": bool(self.require_aux_sensor),
            "preflight_items": list(self.preflight_items),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CarburizingConfig":
        if not isinstance(data, dict):
            raise ValueError("carburizing deve ser um objeto JSON")
        try:
            cfg = cls(
                version=int(data.get("version", 1)),
                box_seal_required=bool(data.get("box_seal_required", True)),
                case_depth_target_mm=(
                    None
                    if data.get("case_depth_target_mm") is None
                    else float(data["case_depth_target_mm"])
                ),
                case_depth_k_mm_sqrt_h=float(data.get("case_depth_k_mm_sqrt_h", 0.45)),
                case_depth_ref_temp_c=float(data.get("case_depth_ref_temp_c", 900.0)),
                activation_energy_j_mol=float(data.get("activation_energy_j_mol", 140000.0)),
                require_aux_sensor=bool(data.get("require_aux_sensor", False)),
                preflight_items=(
                    list(data["preflight_items"])
                    if "preflight_items" in data and data["preflight_items"] is not None
                    else list(DEFAULT_PREFLIGHT_ITEMS)
                ),
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"carburizing inválido: {exc}") from exc
        errors = cfg.validate()
        if errors:
            raise ValueError("carburizing inválido: " + "; ".join(errors))
        return cfg


# ---------------------------------------------------------------------------
# Estimativa indicativa de camada cementada
# ---------------------------------------------------------------------------
def diffusion_factor(
    temp_c: float,
    ref_temp_c: float = 900.0,
    activation_energy_j_mol: float = 140000.0,
) -> float:
    """Fator relativo de difusão (√D) em relação à temperatura de referência."""
    if not _finite(temp_c) or not _finite(ref_temp_c):
        return 0.0
    t_k = float(temp_c) + 273.15
    ref_k = float(ref_temp_c) + 273.15
    if t_k <= 1.0 or ref_k <= 1.0:
        return 0.0
    q = max(0.0, float(activation_energy_j_mol))
    # d ∝ √(D t) e D ∝ exp(-Q/(R T)) -> fator = exp(-Q/(2R) * (1/T - 1/Tref))
    exponent = -(q / (2.0 * GAS_CONSTANT_J_MOL_K)) * (1.0 / t_k - 1.0 / ref_k)
    exponent = max(-50.0, min(50.0, exponent))
    return math.exp(exponent)


def estimate_case_depth_mm(
    duration_s: float,
    temp_c: float,
    *,
    k_mm_sqrt_h: float = 0.45,
    ref_temp_c: float = 900.0,
    activation_energy_j_mol: float = 140000.0,
) -> float:
    """Profundidade de camada estimada (mm) por ``d = k·√(t_h)·fator(T)``.

    É uma aproximação indicativa (não considera teor de carbono do meio,
    exaustão do carvão, geometria ou taxa de resfriamento). Use apenas como
    ordem de grandeza e confirme por metalografia.
    """
    if not _finite(duration_s) or not _finite(k_mm_sqrt_h) or duration_s <= 0.0 or k_mm_sqrt_h <= 0.0:
        return 0.0
    hours = float(duration_s) / 3600.0
    factor = diffusion_factor(temp_c, ref_temp_c, activation_energy_j_mol)
    return float(k_mm_sqrt_h) * math.sqrt(hours) * factor


def estimate_profile_case_depth_mm(profile: Any, start_temp_c: float = 25.0) -> float:
    """Integra a exposição difusiva dos patamares do perfil (estimativa indicativa)."""
    cfg = getattr(profile, "carburizing", None) or CarburizingConfig()
    k = float(getattr(cfg, "case_depth_k_mm_sqrt_h", 0.45))
    ref = float(getattr(cfg, "case_depth_ref_temp_c", 900.0))
    q = float(getattr(cfg, "activation_energy_j_mol", 140000.0))
    equivalent_s = 0.0
    for seg in list(getattr(profile, "segments", [])):
        soak_s = _segment_soak_duration_s(seg)
        if soak_s <= 0.0:
            continue
        factor = diffusion_factor(float(seg.target_c), ref, q)
        equivalent_s += soak_s * factor * factor
    return float(k) * math.sqrt(max(0.0, equivalent_s) / 3600.0)


def _segment_soak_duration_s(seg: Any) -> float:
    direct = getattr(seg, "soak_duration_s", None)
    if direct is not None:
        try:
            value = float(direct)
            if math.isfinite(value) and value >= 0.0:
                return value
        except (TypeError, ValueError):
            pass
    try:
        return max(0.0, float(getattr(seg, "soak_min", 0.0)) * 60.0)
    except (TypeError, ValueError):
        return 0.0


# ---------------------------------------------------------------------------
# Supervisão multiponto / desvios por segmento
# ---------------------------------------------------------------------------
@dataclass
class GuardAlarm:
    code: str
    action: str
    detail: str = ""


@dataclass
class GuardDecision:
    alarms: list[GuardAlarm] = field(default_factory=list)
    action: str = ""
    reason: str = ""
    hold: bool = False
    fault_code: FaultCode | None = None
    audio: bool = False
    is_new: bool = False
    slope_c_min: float = 0.0
    delta_t_c: float | None = None

    @property
    def active(self) -> bool:
        return bool(self.alarms)


class CarburizingSupervisor:
    """Avalia desvios, delta_t, atraso de sensor e runaway dPV/dt por segmento.

    Sempre retorna a ação mais severa entre os alarmes ativos, com precedência
    ``FAULT`` > ``HOLD_SOAK`` > ``NOTIFY_AUDIO_CMD`` > ``LOG_ONLY``.
    """

    SLOPE_TAU_S = 2.0

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._prev_pv: float | None = None
        self._slope_c_min = 0.0
        self._lag_time_s = 0.0
        self._active_codes: set[str] = set()

    @property
    def active_codes(self) -> set[str]:
        return set(self._active_codes)

    @property
    def slope_c_min(self) -> float:
        return self._slope_c_min

    @property
    def lag_time_s(self) -> float:
        return self._lag_time_s

    def evaluate(
        self,
        *,
        pv_control_c: float,
        pv_aux_c: float | None,
        aux_fault: str | None,
        dt_s: float,
        segment: Any,
        phase: str,
        state: str,
        setpoint_c: float,
        prev_duty_pct: float,
        auto_hold_latched: bool = False,
    ) -> GuardDecision:
        dt = max(0.0, float(dt_s)) if _finite(dt_s) else 0.0
        alarms: list[GuardAlarm] = []

        finite_pv = _finite(pv_control_c)
        aux_ok = pv_aux_c is not None and _finite(pv_aux_c)

        # --- gradiente dPV/dt (runaway com pouco/no aquecimento) -----------
        if finite_pv:
            pv = float(pv_control_c)
            if self._prev_pv is not None and dt > 0.0:
                raw_slope = (pv - self._prev_pv) / dt * 60.0
                alpha = min(1.0, dt / max(self.SLOPE_TAU_S, 1e-9))
                self._slope_c_min += alpha * (raw_slope - self._slope_c_min)
            elif self._prev_pv is None:
                self._slope_c_min = 0.0
            self._prev_pv = pv
        else:
            self._prev_pv = None
            self._slope_c_min = 0.0

        max_slope = float(getattr(segment, "max_dpvdt_c_min", 40.0))
        phase_norm = str(phase or "")
        low_power = float(prev_duty_pct) <= 5.0
        cooling_or_hold = phase_norm in ("COOL_CONTROLLED", "COOL_NATURAL") or state in ("COOL", "HOLD", "DONE")
        if finite_pv and self._slope_c_min > max_slope and (low_power or cooling_or_hold):
            alarms.append(
                GuardAlarm(
                    "RUNAWAY_DPVDT",
                    str(getattr(segment, "runaway_action", GuardAction.FAULT.value)),
                    f"dPV/dt={self._slope_c_min:.1f} °C/min > {max_slope:g} °C/min",
                )
            )

        # --- desvio do patamar ---------------------------------------------
        warn_c = float(getattr(segment, "deviation_warn_c", 10.0))
        crit_c = float(getattr(segment, "deviation_crit_c", 25.0))
        if finite_pv and phase_norm == "SOAK":
            target = float(getattr(segment, "target_c", setpoint_c))
            dev = abs(float(pv_control_c) - target)
            if crit_c > 0.0 and dev > crit_c:
                alarms.append(
                    GuardAlarm(
                        "DEVIATION_CRIT",
                        str(getattr(segment, "crit_action", GuardAction.HOLD_SOAK.value)),
                        f"|PV−SP|={dev:.1f} °C > {crit_c:g} °C",
                    )
                )
            elif warn_c > 0.0 and dev > warn_c:
                alarms.append(
                    GuardAlarm(
                        "DEVIATION_WARN",
                        str(getattr(segment, "warn_action", GuardAction.NOTIFY_AUDIO_CMD.value)),
                        f"|PV−SP|={dev:.1f} °C > {warn_c:g} °C",
                    )
                )

        # --- delta_t entre termopar de controle e carga/auxiliar -----------
        delta_t_c: float | None = None
        delta_ok = True
        delta_action = str(getattr(segment, "delta_t_action", GuardAction.FAULT.value))
        if aux_fault:
            alarms.append(
                GuardAlarm(
                    "AUX_SENSOR_FAULT",
                    delta_action,
                    f"falha no termopar de carga/auxiliar ({aux_fault})",
                )
            )
            delta_ok = False
        elif aux_ok and finite_pv:
            delta_t_c = abs(float(pv_control_c) - float(pv_aux_c))
            delta_t_max = float(getattr(segment, "delta_t_max_c", 40.0))
            if delta_t_max > 0.0 and delta_t_c > delta_t_max:
                alarms.append(
                    GuardAlarm(
                        "DELTA_T_MAX",
                        delta_action,
                        f"|PV_controle−PV_carga|={delta_t_c:.1f} °C > {delta_t_max:g} °C",
                    )
                )
                delta_ok = False
        elif not aux_ok and pv_aux_c is not None:
            # Leitura auxiliar presente porém não finita.
            alarms.append(
                GuardAlarm("AUX_SENSOR_FAULT", delta_action, "leitura do termopar auxiliar inválida")
            )
            delta_ok = False

        # --- atraso de sensor/carga: PV_aux muito atrás do controle --------
        lag_action = str(getattr(segment, "sensor_lag_action", GuardAction.HOLD_SOAK.value))
        lag_limit_s = float(getattr(segment, "sensor_lag_max_s", 600.0))
        if phase_norm not in ("SOAK", "RAMP") or not aux_ok or not finite_pv:
            self._lag_time_s = 0.0
        elif lag_limit_s > 0.0:
            lag_gap = float(pv_control_c) - float(pv_aux_c)
            if lag_gap > warn_c and delta_ok:
                self._lag_time_s += dt
                if self._lag_time_s >= lag_limit_s:
                    alarms.append(
                        GuardAlarm(
                            "SENSOR_LAG",
                            lag_action,
                            f"PV_carga {lag_gap:.1f} °C atrás do controle por {self._lag_time_s:.0f} s",
                        )
                    )
            else:
                self._lag_time_s = 0.0

        # --- agregação ------------------------------------------------------
        decision = GuardDecision(alarms=alarms, delta_t_c=delta_t_c, slope_c_min=self._slope_c_min)
        if alarms:
            best = max(alarms, key=lambda a: action_severity(a.action))
            decision.action = best.action
            decision.reason = ",".join(a.code for a in alarms)
            decision.audio = decision.action in (
                GuardAction.NOTIFY_AUDIO_CMD.value,
                GuardAction.HOLD_SOAK.value,
            )
            if decision.action == GuardAction.HOLD_SOAK.value:
                decision.hold = True
            if decision.action == GuardAction.FAULT.value:
                decision.fault_code = fault_code_for_alarm(best.code)
        codes = {a.code for a in decision.alarms}
        decision.is_new = bool(codes - self._active_codes)
        self._active_codes = codes
        return decision


def fault_code_for_alarm(code: str) -> FaultCode:
    mapping = {
        "DEVIATION_CRIT": FaultCode.PROCESS_DEVIATION,
        "DEVIATION_WARN": FaultCode.PROCESS_DEVIATION,
        "DELTA_T_MAX": FaultCode.LOAD_TEMP_DEVIATION,
        "AUX_SENSOR_FAULT": FaultCode.LOAD_TEMP_DEVIATION,
        "SENSOR_LAG": FaultCode.SENSOR_LAG,
        "RUNAWAY_DPVDT": FaultCode.RUNAWAY_RATE,
    }
    return mapping.get(code, FaultCode.PROCESS_DEVIATION)


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False
