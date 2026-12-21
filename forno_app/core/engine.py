"""Motor de controle: integra máquina de estados, PID, SSR e seguranças.

API síncrona e determinística (sem Qt, sem relógio interno): o chamador
(worker da UI ou teste) fornece a leitura do sensor e o intervalo ``dt_s`` a
cada passo e recebe uma amostra de telemetria + comando liga/desliga do SSR.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .load_profiles import LoadGainProfile, resolve_load_tuning
from .pid import PIDController, PIDGains
from .profile import Profile
from .profile_scaler import ScaledProfileResult, scale_profile
from .safety import FaultCode, SafetyConfig, SafetyMonitor, SensorReading
from .ssr import TimeProportioner
from .state_machine import FurnaceState, ProfileRunner


@dataclass
class EngineConfig:
    pid_gains: PIDGains = field(default_factory=PIDGains)
    ssr_window_s: float = 2.0
    soak_tolerance_c: float = 3.0
    safety: SafetyConfig = field(default_factory=SafetyConfig)


@dataclass
class TelemetrySample:
    timestamp_iso: str
    elapsed_s: float
    state: str
    seg_idx: int
    sp_c: float
    pv_c: float
    duty_pct: float
    fault_code: str
    # Campos auxiliares (não entram no CSV de 8 colunas):
    heater_on: bool = False
    remaining_s: float | None = None
    event: str = ""


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


class ControlEngine:
    def __init__(self, config: EngineConfig | None = None) -> None:
        self.config = config or EngineConfig()
        self.pid = PIDController(self.config.pid_gains)
        self.ssr = TimeProportioner(self.config.ssr_window_s)
        self.safety = SafetyMonitor(self.config.safety)
        self.runner = ProfileRunner(soak_tolerance_c=self.config.soak_tolerance_c)

        self.state: FurnaceState = FurnaceState.IDLE
        self.profile: Profile | None = None
        self.base_profile: Profile | None = None
        self.scaling_result: ScaledProfileResult | None = None
        self.active_gain_profile: LoadGainProfile | None = None
        self.effective_safety_config: SafetyConfig = self.config.safety.scaled_for_mass(None)
        self.fault_code: FaultCode = FaultCode.NONE
        self.elapsed_s: float = 0.0

        self.manual_override_enabled: bool = False
        self.manual_duty_pct: float = 0.0

        self._last_pv_c: float = math.nan
        self._last_sp_c: float = math.nan
        self._last_duty_pct: float = 0.0
        self._last_heater_on: bool = False
        self._last_remaining_s: float | None = None

    # ---- configuração em tempo de execução ----------------------------------
    @property
    def last_pv_c(self) -> float:
        return self._last_pv_c

    @property
    def last_sp_c(self) -> float:
        return self._last_sp_c

    @property
    def last_duty_pct(self) -> float:
        return self._last_duty_pct

    @property
    def last_heater_on(self) -> bool:
        return self._last_heater_on

    def set_pid_gains(self, gains: PIDGains) -> None:
        self.pid.configure(gains)
        self.config.pid_gains = gains

    def set_ssr_window(self, window_s: float) -> None:
        self.ssr.set_window(window_s)
        self.config.ssr_window_s = float(window_s)

    def set_manual_override(self, enabled: bool, duty_pct: float | None = None) -> None:
        if self.state is not FurnaceState.IDLE:
            raise RuntimeError("override manual de duty só é permitido no estado IDLE")
        if duty_pct is not None:
            duty = float(duty_pct)
            if not math.isfinite(duty) or not (0.0 <= duty <= 100.0):
                raise ValueError("duty manual deve estar entre 0 e 100 %")
            self.manual_duty_pct = duty
        self.manual_override_enabled = bool(enabled)
        if not self.manual_override_enabled:
            self.manual_duty_pct = 0.0 if duty_pct is None else self.manual_duty_pct

    # ---- comandos de execução ------------------------------------------------
    def start(self, profile: Profile, current_temp_c: float) -> None:
        if self.state is FurnaceState.FAULT:
            raise RuntimeError("falha ativa: é necessário reset manual antes de iniciar")
        if not math.isfinite(current_temp_c):
            raise ValueError("temperatura atual inválida para iniciar o perfil")
        profile.validated()
        self.base_profile = profile
        # Ajuste automático por geometria/massa (cópia; não altera o perfil base).
        self.scaling_result = scale_profile(profile)
        effective_profile = self.scaling_result.profile
        effective_profile.validated()

        # Perfis de ganho PID/SSR por faixa de carga / WorkpieceSpec ativo.
        # A configuração-base do usuário fica preservada em ``self.config`` para
        # que um ciclo seguinte sem peça (ou com outra faixa) não herde ganhos
        # do ciclo anterior.
        base_gains = self.config.pid_gains
        base_window = float(self.config.ssr_window_s)
        gains, window, band = resolve_load_tuning(profile, base_gains, base_window)
        self.active_gain_profile = band
        self.pid.configure(gains)
        self.ssr.set_window(window)

        # Limites de segurança proporcionais à massa/inércia da carga.
        workpiece = effective_profile.workpiece
        mass_kg = workpiece.massa_efetiva_kg if workpiece is not None else None
        self.effective_safety_config = self.config.safety.scaled_for_mass(mass_kg)
        self.safety.config = self.effective_safety_config
        self.safety.reset()
        self.fault_code = FaultCode.NONE
        self.profile = effective_profile
        self.elapsed_s = 0.0
        self.manual_override_enabled = False
        self.manual_duty_pct = 0.0
        self.runner = ProfileRunner(soak_tolerance_c=self.config.soak_tolerance_c)
        self.runner.start(effective_profile, float(current_temp_c))
        self.ssr.reset()
        self.pid.reset(float(current_temp_c))
        self._last_pv_c = float(current_temp_c)
        self._last_sp_c = float(current_temp_c)
        self._last_duty_pct = 0.0
        self._last_heater_on = False
        initial = self.runner.tick(float(current_temp_c), 0.0)
        self.state = initial.state
        self._last_sp_c = initial.setpoint_c
        self._last_remaining_s = initial.remaining_s

    def pause(self) -> bool:
        if self.state not in (FurnaceState.RAMP, FurnaceState.SOAK, FurnaceState.COOL):
            return False
        if not self.runner.pause():
            return False
        self.state = FurnaceState.HOLD
        return True

    def resume(self) -> bool:
        if self.state is not FurnaceState.HOLD:
            return False
        if not self.runner.resume():
            return False
        pv = self._last_pv_c if math.isfinite(self._last_pv_c) else 0.0
        out = self.runner.tick(pv, 0.0)
        self.state = out.state
        return True

    def next_segment(self) -> bool:
        if self.state not in (FurnaceState.RAMP, FurnaceState.SOAK, FurnaceState.COOL, FurnaceState.HOLD):
            return False
        pv = self._last_pv_c if math.isfinite(self._last_pv_c) else 0.0
        self.runner.advance_segment(pv)
        out = self.runner.tick(pv, 0.0)
        self.state = out.state
        if out.state is FurnaceState.DONE:
            self._last_duty_pct = 0.0
        return True

    def abort(self) -> None:
        if self.state is FurnaceState.FAULT:
            return  # em FAULT só sai com reset_fault()
        self.runner.abort()
        self.safety.config = self.config.safety
        self.safety.reset()
        self.pid.reset(self._last_pv_c if math.isfinite(self._last_pv_c) else None)
        self.ssr.reset()
        self.state = FurnaceState.IDLE
        self.manual_override_enabled = False
        self.manual_duty_pct = 0.0
        self._last_duty_pct = 0.0
        self._last_heater_on = False
        self._last_remaining_s = None

    def reset_fault(self) -> bool:
        """Confirmação manual de falha. Volta para IDLE sem retomar o perfil."""
        if self.state is not FurnaceState.FAULT:
            return False
        self.safety.config = self.config.safety
        self.safety.reset()
        self.fault_code = FaultCode.NONE
        self.runner.abort()
        self.pid.reset(self._last_pv_c if math.isfinite(self._last_pv_c) else None)
        self.state = FurnaceState.IDLE
        self.manual_override_enabled = False
        self.manual_duty_pct = 0.0
        self._last_duty_pct = 0.0
        self._last_heater_on = False
        self._last_remaining_s = None
        return True

    # ---- configuração efetiva do ciclo ---------------------------------------
    def effective_config_dict(self) -> dict[str, Any]:
        """Ganhos/janela/limites efetivamente aplicados no ciclo atual."""
        eff = self.effective_safety_config
        return {
            "kp": float(self.pid.gains.kp),
            "ki": float(self.pid.gains.ki),
            "kd": float(self.pid.gains.kd),
            "ssr_window_s": float(self.ssr.window_s),
            "gain_profile": self.active_gain_profile.name if self.active_gain_profile is not None else None,
            "load_scale_factor": float(eff.load_scale_applied),
            "safety": {
                "freeze_time_s": float(eff.freeze_time_s),
                "sp_overshoot_margin_c": float(eff.sp_overshoot_margin_c),
                "sp_overshoot_time_s": float(eff.sp_overshoot_time_s),
                "runaway_rise_c": float(eff.runaway_rise_c),
            },
            "workpiece": (
                self.profile.workpiece.to_dict()
                if self.profile is not None and self.profile.workpiece is not None
                else None
            ),
        }

    def cycle_metadata(self) -> dict[str, Any]:
        """Metadados iniciais do ciclo para o arquivo lateral do CSV."""
        base = self.base_profile
        effective = self.profile
        return {
            "timestamp_iso": _iso_now(),
            "controller_version": "0.1.0",
            "profile": {
                "name": base.name if base is not None else "",
                "material": base.material if base is not None else "",
                "schema_version": base.schema_version if base is not None else None,
                "max_temp_c": base.max_temp_c if base is not None else None,
            },
            "workpiece": (
                effective.workpiece.to_dict()
                if effective is not None and effective.workpiece is not None
                else None
            ),
            "scaling": (
                self.scaling_result.to_dict()
                if self.scaling_result is not None
                else {"policy_enabled": False, "diffs": [], "changed_diffs": [], "warnings": []}
            ),
            "effective_profile": effective.to_dict() if effective is not None else None,
            "effective_config": self.effective_config_dict(),
        }

    # ---- snapshot para recuperação de estado --------------------------------
    def snapshot(self) -> dict[str, Any]:
        pv = self._last_pv_c
        sp = self._last_sp_c
        base = self.base_profile if self.base_profile is not None else self.profile
        return {
            "timestamp_iso": _iso_now(),
            "state": self.state.value,
            "profile": base.to_dict() if base is not None else None,
            "effective_profile": self.profile.to_dict() if self.profile is not None else None,
            "seg_idx": self.runner.seg_idx if self.runner.active else 0,
            "elapsed_s": self.elapsed_s,
            "pv_c": pv if math.isfinite(pv) else None,
            "sp_c": sp if math.isfinite(sp) else None,
            "pid": {
                "kp": self.pid.gains.kp,
                "ki": self.pid.gains.ki,
                "kd": self.pid.gains.kd,
            },
            "ssr_window_s": self.ssr.window_s,
            "manual_duty_pct": self.manual_duty_pct,
            "effective_config": self.effective_config_dict(),
            "scaling": self.scaling_result.to_dict() if self.scaling_result is not None else None,
        }

    def restore_config_from_snapshot(self, snap: dict[str, Any]) -> None:
        """Restaura apenas ganhos/janela (nunca religa o forno automaticamente)."""
        pid_data = snap.get("pid") or {}
        try:
            gains = PIDGains(
                kp=float(pid_data.get("kp", self.pid.gains.kp)),
                ki=float(pid_data.get("ki", self.pid.gains.ki)),
                kd=float(pid_data.get("kd", self.pid.gains.kd)),
            )
            gains.validate()
            self.set_pid_gains(gains)
        except (TypeError, ValueError):
            pass
        try:
            window = float(snap.get("ssr_window_s", self.ssr.window_s))
            if TimeProportioner.MIN_WINDOW_S <= window <= TimeProportioner.MAX_WINDOW_S:
                self.set_ssr_window(window)
        except (TypeError, ValueError):
            pass

    # ---- passo de controle ---------------------------------------------------
    def step(self, reading: SensorReading, dt_s: float, timestamp: datetime | None = None) -> TelemetrySample:
        dt = float(dt_s) if math.isfinite(dt_s) and dt_s > 0.0 else 0.0
        self.elapsed_s += dt
        ts = timestamp if timestamp is not None else datetime.now(timezone.utc).astimezone()
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        iso = ts.isoformat(timespec="milliseconds")

        pv = float(reading.temp_c) if reading.temp_c is not None else math.nan
        pv_finite = math.isfinite(pv)

        # --- FAULT: saída forçada a 0%, latched até reset manual ------------
        if self.state is FurnaceState.FAULT:
            return self._emit(iso, pv, self._last_sp_c, 0.0, False, self.fault_code.value, None, "")

        # --- Supervisão de segurança (usa o duty comandado no passo anterior)
        freeze_watch = False
        if self.runner.active and pv_finite:
            if self.runner.phase == "RAMP":
                freeze_watch = True
            elif self.runner.phase == "SOAK":
                freeze_watch = (self._last_sp_c - pv) > 10.0
        if self.manual_override_enabled:
            freeze_watch = True
        profile_max = self.profile.max_temp_c if (self.runner.active and self.profile is not None) else None

        sp_overshoot_watch = self.runner.active and self.runner.heating_watch
        fault = self.safety.evaluate(
            reading=reading,
            dt_s=dt,
            state=self.state.value,
            setpoint_c=self._last_sp_c if math.isfinite(self._last_sp_c) else pv,
            prev_duty_pct=self._last_duty_pct,
            profile_max_c=profile_max,
            freeze_watch=freeze_watch,
            sp_overshoot_watch=sp_overshoot_watch,
        )
        if fault is not None:
            self.state = FurnaceState.FAULT
            self.fault_code = fault
            self.runner.abort()
            self.pid.reset(pv if pv_finite else None)
            self.manual_override_enabled = False
            self.manual_duty_pct = 0.0
            self._last_duty_pct = 0.0
            self._last_heater_on = False
            self._last_remaining_s = None
            return self._emit(iso, pv, self._last_sp_c, 0.0, False, fault.value, None, "fault")

        # --- DONE (perfil concluído, aguardando novo início/abort) -----------
        if self.state is FurnaceState.DONE:
            sp = self._last_sp_c
            self._last_duty_pct = 0.0
            self._last_heater_on = False
            self._last_pv_c = pv
            self._last_remaining_s = 0.0
            return self._emit(iso, pv, sp, 0.0, False, "", 0.0, "")

        # --- Perfil ativo (RAMP/SOAK/COOL/HOLD) ------------------------------
        if self.runner.active:
            out = self.runner.tick(pv, dt)
            self.state = out.state
            sp = float(out.setpoint_c)
            event = out.event
            if out.state is FurnaceState.DONE:
                duty = 0.0
                heater_on = False
                self.pid.reset(pv if pv_finite else None)
                self.manual_override_enabled = False
                self._last_duty_pct = 0.0
                self._last_heater_on = False
                self._last_pv_c = pv
                self._last_sp_c = sp
                self._last_remaining_s = 0.0
                return self._emit(iso, pv, sp, duty, heater_on, "", 0.0, "profile_complete")
            if out.heater_allowed:
                if dt > 0.0:
                    duty = self.pid.update(sp, pv, dt)
                else:
                    duty = self._last_duty_pct
                enabled = True
            else:
                duty = 0.0
                enabled = False
                self.pid.reset(pv if pv_finite else None)
            heater_on = self.ssr.command(duty, self.elapsed_s, enabled)
            self._last_sp_c = sp
            self._last_pv_c = pv
            self._last_duty_pct = float(duty)
            self._last_heater_on = heater_on
            self._last_remaining_s = out.remaining_s
            return self._emit(iso, pv, sp, float(duty), heater_on, "", out.remaining_s, event)

        # --- IDLE (manual override opcional) ---------------------------------
        self.state = FurnaceState.IDLE
        sp = pv if pv_finite else self._last_sp_c
        if self.manual_override_enabled:
            duty = self.manual_duty_pct
            heater_on = self.ssr.command(duty, self.elapsed_s, True)
            enabled = True
        else:
            duty = 0.0
            heater_on = False
            enabled = False
        _ = enabled
        self._last_sp_c = sp
        self._last_pv_c = pv
        self._last_duty_pct = float(duty)
        self._last_heater_on = heater_on
        self._last_remaining_s = None
        return self._emit(iso, pv, sp, float(duty), heater_on, "", None, "")

    def _emit(
        self,
        iso: str,
        pv_c: float,
        sp_c: float,
        duty_pct: float,
        heater_on: bool,
        fault_code: str,
        remaining_s: float | None,
        event: str,
    ) -> TelemetrySample:
        pv_out = pv_c if math.isfinite(pv_c) else math.nan
        sp_out = sp_c if math.isfinite(sp_c) else math.nan
        seg_idx = self.runner.seg_idx if (self.runner.active or self.state is FurnaceState.DONE) else 0
        return TelemetrySample(
            timestamp_iso=iso,
            elapsed_s=float(self.elapsed_s),
            state=self.state.value,
            seg_idx=int(seg_idx),
            sp_c=float(sp_out),
            pv_c=float(pv_out),
            duty_pct=float(duty_pct),
            fault_code=str(fault_code),
            heater_on=bool(heater_on),
            remaining_s=remaining_s,
            event=event,
        )
