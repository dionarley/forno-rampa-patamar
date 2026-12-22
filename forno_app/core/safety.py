"""Supervisão de segurança: detecção de falhas com travamento (latch).

Falhas detectadas:
  - termopar aberto / em curto (informado pelo backend de leitura);
  - leitura NaN/inf ou fora da faixa física;
  - sensor congelado (sem variação sob potência ativa, longe do setpoint);
  - runaway térmico (temperatura subindo com o aquecedor desligado);
  - sobretemperatura (limite absoluto ou max_temp_c do perfil + margem);
  - perda de comunicação serial (informada pelo backend).

Depois de qualquer falha, ``fault`` fica travado até ``reset()`` manual.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from enum import Enum


class FaultCode(str, Enum):
    NONE = ""
    SENSOR_OPEN = "SENSOR_OPEN"
    SENSOR_SHORT = "SENSOR_SHORT"
    SENSOR_RANGE = "SENSOR_RANGE"
    SENSOR_FREEZE = "SENSOR_FREEZE"
    THERMAL_RUNAWAY = "THERMAL_RUNAWAY"
    OVERTEMP = "OVERTEMP"
    COMM_LOSS = "COMM_LOSS"
    PROCESS_DEVIATION = "PROCESS_DEVIATION"
    LOAD_TEMP_DEVIATION = "LOAD_TEMP_DEVIATION"
    SENSOR_LAG = "SENSOR_LAG"
    RUNAWAY_RATE = "RUNAWAY_RATE"


FAULT_DESCRIPTIONS_PT: dict[str, str] = {
    "": "Sem falha",
    FaultCode.SENSOR_OPEN.value: "Termopar aberto",
    FaultCode.SENSOR_SHORT.value: "Termopar em curto",
    FaultCode.SENSOR_RANGE.value: "Leitura de temperatura inválida/fora de faixa",
    FaultCode.SENSOR_FREEZE.value: "Sensor congelado (sem variação sob potência)",
    FaultCode.THERMAL_RUNAWAY.value: "Runaway térmico (subida com aquecedor desligado)",
    FaultCode.OVERTEMP.value: "Sobretemperatura",
    FaultCode.COMM_LOSS.value: "Perda de comunicação com o controlador",
    FaultCode.PROCESS_DEVIATION.value: "Desvio térmico crítico do processo (cementação/patamar)",
    FaultCode.LOAD_TEMP_DEVIATION.value: "Delta T controle×carga acima do limite (delta_t_max)",
    FaultCode.SENSOR_LAG.value: "Atraso excessivo do sensor/termopar de carga",
    FaultCode.RUNAWAY_RATE.value: "Runaway térmico por taxa dPV/dt excessiva",
}


@dataclass
class SensorReading:
    temp_c: float = math.nan
    fault: str | None = None  # None | "open" | "short" | "comm"
    # Canal auxiliar/carga (multiponto) — opcional; None/NaN quando ausente.
    aux_temp_c: float | None = None
    aux_fault: str | None = None


@dataclass
class SafetyConfig:
    valid_min_c: float = -10.0
    valid_max_c: float = 1250.0
    hard_max_c: float = 1150.0          # teto absoluto do forno
    overtemp_margin_c: float = 20.0     # margem acima de profile.max_temp_c
    freeze_enabled: bool = True
    freeze_time_s: float = 120.0
    freeze_delta_c: float = 0.5
    freeze_min_duty_pct: float = 50.0
    runaway_enabled: bool = True
    runaway_rise_c: float = 8.0
    runaway_max_duty_pct: float = 5.0
    # Sobretemperatura relativa ao setpoint durante aquecimento/patamar:
    sp_overshoot_margin_c: float = 30.0
    sp_overshoot_time_s: float = 10.0
    # Escalonamento por massa/inércia da carga (cargas pesadas têm maior
    # atraso térmico e gradientes internos; os limites de detecção crescem
    # de forma limitada para evitar falsos alarmes sem perder proteção).
    load_reference_kg: float = 1.0
    load_lag_exponent: float = 0.35
    max_load_scale: float = 4.0

    def load_scale_for_mass(self, mass_kg: float | None) -> float:
        """Fator ≥ 1 aplicado aos limites dependentes de inércia/lag térmico."""
        if mass_kg is None:
            return 1.0
        try:
            mass = float(mass_kg)
        except (TypeError, ValueError):
            return 1.0
        if not math.isfinite(mass) or mass <= 0.0:
            return 1.0
        ref = max(float(self.load_reference_kg), 1e-9)
        exponent = max(0.0, float(self.load_lag_exponent))
        cap = max(1.0, float(self.max_load_scale))
        factor = (mass / ref) ** exponent
        if not math.isfinite(factor):
            return 1.0
        return max(1.0, min(cap, factor))

    def scaled_for_mass(self, mass_kg: float | None) -> "SafetyConfig":
        """Cópia da configuração com limites proporcionais à massa/inércia.

        - ``freeze_time_s`` (sensor lag/congelamento) × fator;
        - ``sp_overshoot_time_s`` (runaway sustentado) × fator;
        - ``runaway_rise_c`` (subida com aquecedor desligado) × fator;
        - ``sp_overshoot_margin_c`` cresce pela metade do fator (mais conservador).
        Cargas leves (≤ referência) mantêm os limites-base.
        """
        factor = self.load_scale_for_mass(mass_kg)
        if factor <= 1.0 + 1e-12:
            return replace(self, load_scale_applied=1.0)
        margin_factor = 1.0 + 0.5 * (factor - 1.0)
        return replace(
            self,
            freeze_time_s=self.freeze_time_s * factor,
            sp_overshoot_time_s=self.sp_overshoot_time_s * factor,
            runaway_rise_c=self.runaway_rise_c * factor,
            sp_overshoot_margin_c=self.sp_overshoot_margin_c * margin_factor,
            load_scale_applied=factor,
        )

    # Fator efetivamente aplicado (1.0 = limites-base).
    load_scale_applied: float = 1.0


class SafetyMonitor:
    def __init__(self, config: SafetyConfig | None = None) -> None:
        self.config = config or SafetyConfig()
        self._fault = FaultCode.NONE
        self.reset()

    @property
    def fault(self) -> FaultCode:
        return self._fault

    @property
    def latched(self) -> bool:
        return self._fault is not FaultCode.NONE

    def reset(self) -> None:
        """Limpa a falha travada e o histórico dos detectores. Uso manual apenas."""
        self._fault = FaultCode.NONE
        self._freeze_time_s = 0.0
        self._freeze_ref_c: float | None = None
        self._runaway_ref_c: float | None = None
        self._overshoot_time_s = 0.0

    def _latch(self, code: FaultCode) -> FaultCode:
        self._fault = code
        self._freeze_time_s = 0.0
        self._freeze_ref_c = None
        self._runaway_ref_c = None
        self._overshoot_time_s = 0.0
        return code

    def evaluate(
        self,
        reading: SensorReading,
        dt_s: float,
        state: str,
        setpoint_c: float,
        prev_duty_pct: float,
        profile_max_c: float | None,
        freeze_watch: bool,
        sp_overshoot_watch: bool = False,
    ) -> FaultCode | None:
        """Avalia uma leitura. Retorna o código de falha se houver (travado)."""
        if self._fault is not FaultCode.NONE:
            return self._fault

        dt = max(0.0, float(dt_s)) if math.isfinite(dt_s) else 0.0

        # 1) Falhas reportadas pelo backend (termopar aberto/curto, comunicação).
        if reading.fault:
            mapped = {
                "open": FaultCode.SENSOR_OPEN,
                "short": FaultCode.SENSOR_SHORT,
                "comm": FaultCode.COMM_LOSS,
            }.get(str(reading.fault).lower(), FaultCode.SENSOR_RANGE)
            return self._latch(mapped)

        pv = float(reading.temp_c)
        cfg = self.config

        # 2) NaN / inf / fora de faixa física.
        if not math.isfinite(pv) or pv < cfg.valid_min_c or pv > cfg.valid_max_c:
            return self._latch(FaultCode.SENSOR_RANGE)

        # 3) Sobretemperatura (teto absoluto ou max_temp_c do perfil + margem).
        if pv > cfg.hard_max_c:
            return self._latch(FaultCode.OVERTEMP)
        if profile_max_c is not None and pv > float(profile_max_c) + cfg.overtemp_margin_c:
            return self._latch(FaultCode.OVERTEMP)

        # 4a) Runaway térmico em aquecimento/patamar: PV acima do setpoint
        #     além da margem por tempo sustentado (ex.: SSR travado ligado).
        if cfg.runaway_enabled and sp_overshoot_watch and math.isfinite(setpoint_c):
            if pv > setpoint_c + cfg.sp_overshoot_margin_c:
                self._overshoot_time_s += dt
                if self._overshoot_time_s >= cfg.sp_overshoot_time_s:
                    return self._latch(FaultCode.THERMAL_RUNAWAY)
            else:
                self._overshoot_time_s = 0.0
        else:
            self._overshoot_time_s = 0.0

        # 4b) Runaway térmico com aquecedor desligado (resfriamento/concluído):
        #     subida relevante a partir do mínimo observado indica SSR preso
        #     fechado ou fonte de calor externa.
        if cfg.runaway_enabled and state in ("COOL", "DONE") and prev_duty_pct <= cfg.runaway_max_duty_pct:
            if self._runaway_ref_c is None or pv < self._runaway_ref_c:
                self._runaway_ref_c = pv
            if pv - self._runaway_ref_c >= cfg.runaway_rise_c:
                return self._latch(FaultCode.THERMAL_RUNAWAY)
        else:
            self._runaway_ref_c = None

        # 5) Sensor congelado: sob duty alto e fora de regime de patamar.
        freeze_cond = (
            cfg.freeze_enabled
            and freeze_watch
            and prev_duty_pct >= cfg.freeze_min_duty_pct
            and state in ("IDLE", "RAMP", "SOAK", "HOLD")
        )
        if freeze_cond:
            if self._freeze_ref_c is None:
                self._freeze_ref_c = pv
            if abs(pv - self._freeze_ref_c) >= cfg.freeze_delta_c:
                # Houve variação real: reinicia a janela de observação.
                self._freeze_ref_c = pv
                self._freeze_time_s = 0.0
            else:
                self._freeze_time_s += dt
                if self._freeze_time_s >= cfg.freeze_time_s:
                    return self._latch(FaultCode.SENSOR_FREEZE)
        else:
            self._freeze_time_s = 0.0
            self._freeze_ref_c = None

        return None
