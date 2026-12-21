"""Máquina de estados e gerador de setpoint (rampa / patamar / resfriamento).

Estados: IDLE, RAMP, SOAK, COOL, HOLD, DONE, FAULT.

O ProfileRunner cuida apenas de IDLE/RAMP/SOAK/COOL/HOLD/DONE (trajetória do
setpoint). O estado FAULT e o travamento de segurança ficam no ControlEngine,
que também é dono do PID e do time-proportioning.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .profile import Profile, Segment

STATE_LABELS_PT: dict[str, str] = {
    "IDLE": "Aguardando",
    "RAMP": "Rampa",
    "SOAK": "Patamar",
    "COOL": "Resfriamento",
    "HOLD": "Pausado",
    "DONE": "Concluído",
    "FAULT": "Falha",
}


class FurnaceState(str, Enum):
    IDLE = "IDLE"
    RAMP = "RAMP"
    SOAK = "SOAK"
    COOL = "COOL"
    HOLD = "HOLD"
    DONE = "DONE"
    FAULT = "FAULT"


@dataclass
class RunnerOutput:
    state: FurnaceState
    setpoint_c: float
    seg_idx: int
    heater_allowed: bool
    soak_remaining_s: float
    remaining_s: float | None
    event: str = ""


class ProfileRunner:
    """Executa a trajetória de setpoint de um perfil validado."""

    def __init__(self, soak_tolerance_c: float = 3.0, cool_tolerance_c: float = 2.0) -> None:
        self.soak_tolerance_c = float(soak_tolerance_c)
        self.cool_tolerance_c = float(cool_tolerance_c)
        self._profile: Profile | None = None
        self._active = False
        self._done = False
        self._seg_idx = 0
        self._phase = ""          # RAMP, SOAK, COOL_CONTROLLED, COOL_NATURAL
        self._setpoint_c = 0.0
        self._soak_accum_s = 0.0
        self._soak_delay_accum_s = 0.0
        self._paused = False
        self._phase_before_pause = ""
        self._held_sp = 0.0
        self._ramp_heating = False

    # ---- consultas ----------------------------------------------------------
    @property
    def active(self) -> bool:
        return self._active and not self._done

    @property
    def done(self) -> bool:
        return self._done

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def profile(self) -> Profile | None:
        return self._profile

    @property
    def phase(self) -> str:
        return self._phase

    @property
    def active_phase(self) -> str:
        """Fase ativa (ou a fase congelada quando em HOLD)."""
        return self._phase_before_pause if self._paused else self._phase

    @property
    def ramp_heating(self) -> bool:
        return self._ramp_heating

    @property
    def heating_watch(self) -> bool:
        """True em rampa de aquecimento ou patamar (para detecção de sobretemperatura)."""
        phase = self.active_phase
        if phase == "SOAK":
            return True
        if phase == "RAMP":
            return self._ramp_heating
        return False

    @property
    def seg_idx(self) -> int:
        return self._seg_idx

    @property
    def setpoint_c(self) -> float:
        return self._held_sp if self._paused else self._setpoint_c

    # ---- controle -----------------------------------------------------------
    def start(self, profile: Profile, start_temp_c: float) -> None:
        profile.validated()
        self._profile = profile
        self._active = True
        self._done = False
        self._paused = False
        self._phase_before_pause = ""
        self._seg_idx = 0
        self._setpoint_c = float(start_temp_c)
        self._soak_accum_s = 0.0
        self._soak_delay_accum_s = 0.0
        self._phase = ""
        self._begin_segment(0, float(start_temp_c))
        if not self._phase:
            # Caso degenerado: último segmento sem rampa, sem patamar e sem
            # resfriamento controlado (já cai em COOL_NATURAL em _complete_segment).
            pass

    def abort(self) -> None:
        self._active = False
        self._done = False
        self._paused = False
        self._phase = ""
        self._profile = None
        self._soak_accum_s = 0.0
        self._soak_delay_accum_s = 0.0

    def pause(self) -> bool:
        if not self.active or self._paused:
            return False
        self._paused = True
        self._phase_before_pause = self._phase
        self._held_sp = self._setpoint_c
        return True

    def resume(self) -> bool:
        if not self.active or not self._paused:
            return False
        self._paused = False
        return True

    def advance_segment(self, pv_c: float) -> None:
        """Pula o restante do segmento atual (Avançar segmento)."""
        if not self.active or self._profile is None:
            return
        if self._paused:
            self._paused = False
        if self._phase in ("COOL_CONTROLLED", "COOL_NATURAL"):
            self._finish_profile()
            return
        self._complete_segment(pv_c)

    # ---- passo de integração ------------------------------------------------
    def tick(self, pv_c: float, dt_s: float) -> RunnerOutput:
        if self._profile is None:
            return RunnerOutput(FurnaceState.IDLE, pv_c, 0, False, 0.0, None)

        if self._done:
            return RunnerOutput(FurnaceState.DONE, self._setpoint_c, self._seg_idx, False, 0.0, 0.0)

        if not self._active:
            return RunnerOutput(FurnaceState.IDLE, pv_c, 0, False, 0.0, None)

        if self._paused:
            heater_allowed = self._phase_before_pause != "COOL_NATURAL"
            return RunnerOutput(
                state=FurnaceState.HOLD,
                setpoint_c=self._held_sp,
                seg_idx=self._seg_idx,
                heater_allowed=heater_allowed,
                soak_remaining_s=self._soak_remaining_s(),
                remaining_s=self._estimate_remaining_s(),
            )

        dt = max(0.0, float(dt_s))
        event = ""
        seg = self._profile.segments[self._seg_idx]

        if self._phase == "RAMP":
            target = float(seg.target_c)
            step = (seg.ramp_rate_c_h / 3600.0) * dt
            if self._setpoint_c < target:
                self._setpoint_c = min(target, self._setpoint_c + step)
            elif self._setpoint_c > target:
                self._setpoint_c = max(target, self._setpoint_c - step)
            if abs(self._setpoint_c - target) <= 1e-9:
                self._setpoint_c = target
                event = "ramp_complete"
                if seg.soak_min > 0.0:
                    self._phase = "SOAK"
                    self._soak_accum_s = 0.0
                else:
                    self._complete_segment(pv_c)
                    event = "segment_complete"

        elif self._phase == "SOAK":
            self._setpoint_c = float(seg.target_c)
            if abs(pv_c - seg.target_c) <= self.soak_tolerance_c:
                remaining_dt = dt
                # Atraso opcional de estabilização do núcleo antes de contar o
                # patamar (ex.: peças espessas com gradiente centro-superfície).
                delay_s = max(0.0, float(getattr(seg, "soak_delay_min", 0.0))) * 60.0
                if self._soak_delay_accum_s < delay_s and remaining_dt > 0.0:
                    consume = min(remaining_dt, delay_s - self._soak_delay_accum_s)
                    self._soak_delay_accum_s += consume
                    remaining_dt -= consume
                if self._soak_delay_accum_s >= delay_s - 1e-9:
                    self._soak_accum_s += remaining_dt
                    if self._soak_accum_s >= seg.soak_min * 60.0:
                        event = "segment_complete"
                        self._complete_segment(pv_c)

        elif self._phase == "COOL_CONTROLLED":
            end_c = float(seg.cooling_end_c)
            step = (seg.cooling_rate_c_h / 3600.0) * dt
            if self._setpoint_c > end_c:
                self._setpoint_c = max(end_c, self._setpoint_c - step)
            if abs(self._setpoint_c - end_c) <= 1e-9 and pv_c <= end_c + self.cool_tolerance_c:
                event = "cool_complete"
                self._finish_profile()

        elif self._phase == "COOL_NATURAL":
            self._setpoint_c = float(seg.cooling_end_c)
            if pv_c <= seg.cooling_end_c:
                event = "cool_complete"
                self._finish_profile()

        return RunnerOutput(
            state=self._state_from_phase(),
            setpoint_c=self._setpoint_c,
            seg_idx=self._seg_idx,
            heater_allowed=self._heater_allowed(),
            soak_remaining_s=self._soak_remaining_s(),
            remaining_s=self._estimate_remaining_s(),
            event=event,
        )

    # ---- interno ------------------------------------------------------------
    def _begin_segment(self, idx: int, current_sp_c: float) -> None:
        assert self._profile is not None
        seg = self._profile.segments[idx]
        self._seg_idx = idx
        self._soak_accum_s = 0.0
        self._soak_delay_accum_s = 0.0
        self._setpoint_c = float(current_sp_c)
        self._ramp_heating = False
        if abs(seg.target_c - current_sp_c) > 1e-9:
            self._phase = "RAMP"
            self._ramp_heating = seg.target_c > current_sp_c
            return
        # Já está na temperatura alvo: pula a rampa.
        if seg.soak_min > 0.0:
            self._phase = "SOAK"
            return
        self._complete_segment(current_sp_c)

    def _complete_segment(self, pv_c: float) -> None:
        assert self._profile is not None
        if self._seg_idx + 1 < len(self._profile.segments):
            self._begin_segment(self._seg_idx + 1, self._setpoint_c)
            return
        last = self._profile.segments[self._seg_idx]
        if last.controlled_cooling:
            self._phase = "COOL_CONTROLLED"
            self._setpoint_c = float(last.target_c)
        else:
            self._phase = "COOL_NATURAL"
            self._setpoint_c = float(last.cooling_end_c)
            if pv_c <= last.cooling_end_c:
                self._finish_profile()

    def _finish_profile(self) -> None:
        self._done = True
        self._active = False
        self._paused = False
        self._phase = ""

    def _state_from_phase(self) -> FurnaceState:
        if self._phase == "RAMP":
            return FurnaceState.RAMP
        if self._phase == "SOAK":
            return FurnaceState.SOAK
        if self._phase in ("COOL_CONTROLLED", "COOL_NATURAL"):
            return FurnaceState.COOL
        return FurnaceState.DONE

    def _heater_allowed(self) -> bool:
        return self._phase != "COOL_NATURAL"

    def _soak_remaining_s(self) -> float:
        if self._profile is None or self._phase != "SOAK":
            return 0.0
        seg = self._profile.segments[self._seg_idx]
        delay_s = max(0.0, float(getattr(seg, "soak_delay_min", 0.0))) * 60.0
        return max(0.0, (delay_s - self._soak_delay_accum_s) + (seg.soak_min * 60.0 - self._soak_accum_s))

    def _estimate_remaining_s(self) -> float | None:
        if self._profile is None:
            return None
        if self._done:
            return 0.0
        if self._paused and self._phase_before_pause == "COOL_NATURAL":
            return None
        remaining = 0.0
        seg = self._profile.segments[self._seg_idx]
        phase = self._phase_before_pause if self._paused else self._phase
        sp = self._held_sp if self._paused else self._setpoint_c

        if phase == "COOL_NATURAL":
            return None
        if phase == "RAMP":
            rate_s = max(seg.ramp_rate_c_h / 3600.0, 1e-9)
            remaining += abs(seg.target_c - sp) / rate_s
            if seg.soak_min > 0.0:
                remaining += (seg.soak_min + max(0.0, float(getattr(seg, "soak_delay_min", 0.0)))) * 60.0
        elif phase == "SOAK":
            delay_s = max(0.0, float(getattr(seg, "soak_delay_min", 0.0))) * 60.0
            remaining += max(0.0, (delay_s - self._soak_delay_accum_s) + (seg.soak_min * 60.0 - self._soak_accum_s))
        elif phase == "COOL_CONTROLLED":
            rate_s = max(seg.cooling_rate_c_h / 3600.0, 1e-9)
            remaining += abs(sp - seg.cooling_end_c) / rate_s

        # Segmentos seguintes (estimativa assumindo seguimento ideal do SP).
        prev_temp = seg.target_c
        for j in range(self._seg_idx + 1, len(self._profile.segments)):
            nxt = self._profile.segments[j]
            rate_s = max(nxt.ramp_rate_c_h / 3600.0, 1e-9)
            remaining += abs(nxt.target_c - prev_temp) / rate_s
            if nxt.soak_min > 0.0:
                remaining += (nxt.soak_min + max(0.0, float(getattr(nxt, "soak_delay_min", 0.0)))) * 60.0
            prev_temp = nxt.target_c

        # Se o segmento atual é o último e há resfriamento controlado ainda não
        # contabilizado.
        if phase in ("RAMP", "SOAK") and self._seg_idx == len(self._profile.segments) - 1:
            if seg.controlled_cooling:
                rate_s = max(seg.cooling_rate_c_h / 3600.0, 1e-9)
                remaining += abs(seg.target_c - seg.cooling_end_c) / rate_s
        return remaining
