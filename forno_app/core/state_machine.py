"""Máquina de estados e gerador de setpoint (rampa / patamar / resfriamento).

Estados: IDLE, RAMP, SOAK, COOL, HOLD, DONE, FAULT.

O ProfileRunner cuida apenas de IDLE/RAMP/SOAK/COOL/HOLD/DONE (trajetória do
setpoint). O estado FAULT e o travamento de segurança ficam no ControlEngine,
que também é dono do PID e do time-proportioning.

Patamares longos (cementação em caixa, 12–48+ h) usam um relógio monotônico
quando o chamador fornece ``monotonic_s`` (``time.monotonic()`` no worker):
o tempo contado no patamar é a diferença de marcas monotônicas a partir de
uma âncora, sem somar milhares de ``dt`` (deriva zero). O relógio de parede
aparece apenas nos timestamps de auditoria/telemetria.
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
    hold_reason: str = ""
    soak_accum_s: float = 0.0
    soak_duration_s: float = 0.0


class ProfileRunner:
    """Executa a trajetória de setpoint de um perfil validado."""

    PHASES = ("", "RAMP", "SOAK", "COOL_CONTROLLED", "COOL_NATURAL")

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
        self._soak_base_s = 0.0
        self._soak_anchor_mono: float | None = None
        self._soak_delay_accum_s = 0.0
        self._paused = False
        self._paused_reason = ""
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
    def paused_reason(self) -> str:
        return self._paused_reason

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

    @property
    def soak_accum_s(self) -> float:
        return float(self._soak_accum_s)

    @property
    def soak_base_s(self) -> float:
        return float(self._soak_base_s)

    @property
    def soak_delay_accum_s(self) -> float:
        return float(self._soak_delay_accum_s)

    # ---- controle -----------------------------------------------------------
    def start(self, profile: Profile, start_temp_c: float) -> None:
        profile.validated()
        self._profile = profile
        self._active = True
        self._done = False
        self._paused = False
        self._paused_reason = ""
        self._phase_before_pause = ""
        self._seg_idx = 0
        self._setpoint_c = float(start_temp_c)
        self._reset_soak_progress()
        self._soak_delay_accum_s = 0.0
        self._phase = ""
        self._held_sp = 0.0
        self._ramp_heating = False
        self._begin_segment(0, float(start_temp_c))

    def abort(self) -> None:
        self._active = False
        self._done = False
        self._paused = False
        self._paused_reason = ""
        self._phase_before_pause = ""
        self._phase = ""
        self._profile = None
        self._reset_soak_progress()
        self._soak_delay_accum_s = 0.0

    def finish(self) -> bool:
        """Encerra o perfil ativo como concluído (``DONE``), sem retomar depois."""
        if not self.active:
            return False
        self._finish_profile()
        return True

    def pause(self, reason: str = "MANUAL") -> bool:
        if not self.active or self._paused:
            return False
        self._paused = True
        self._paused_reason = str(reason or "MANUAL")
        self._phase_before_pause = self._phase
        self._held_sp = self._setpoint_c
        self._commit_soak_anchor()
        return True

    def auto_hold(self, reason: str = "HOLD_SOAK") -> bool:
        """Pausa automática (desvio grave) preservando o progresso do patamar."""
        if not self.active:
            return False
        if self._paused:
            return False
        return self.pause(reason)

    def resume(self) -> bool:
        if not self.active or not self._paused:
            return False
        self._paused = False
        self._paused_reason = ""
        return True

    def advance_segment(self, pv_c: float) -> None:
        """Pula o restante do segmento atual (Avançar segmento)."""
        if not self.active or self._profile is None:
            return
        if self._paused:
            self._paused = False
            self._paused_reason = ""
        if self._phase in ("COOL_CONTROLLED", "COOL_NATURAL"):
            if self._seg_idx + 1 < len(self._profile.segments):
                self._advance_to_next_segment(pv_c)
            else:
                self._finish_profile()
            return
        self._advance_to_next_segment(pv_c)

    # ---- snapshot/restauração ------------------------------------------------
    def snapshot_state(self) -> dict:
        """Estado interno serializável para checkpoint/retomada."""
        soak_duration = 0.0
        strategy = "strict_soak"
        target_c = float(self._setpoint_c)
        if self._profile is not None and 0 <= self._seg_idx < len(self._profile.segments):
            seg = self._profile.segments[self._seg_idx]
            soak_duration = seg.soak_duration_effective_s
            strategy = seg.soak_strategy
            target_c = float(seg.target_c)
        return {
            "seg_idx": int(self._seg_idx),
            "phase": self._phase,
            "phase_before_pause": self._phase_before_pause,
            "setpoint_c": float(self._setpoint_c),
            "held_sp": float(self._held_sp),
            "target_c": float(target_c),
            "soak_accum_s": float(self._soak_accum_s),
            "soak_base_s": float(self._soak_base_s),
            "soak_delay_accum_s": float(self._soak_delay_accum_s),
            "soak_duration_s": float(soak_duration),
            "soak_strategy": str(strategy),
            "paused": bool(self._paused),
            "paused_reason": self._paused_reason,
            "ramp_heating": bool(self._ramp_heating),
        }

    def restore_state(
        self,
        profile: Profile,
        state: dict,
        *,
        restart_segment: bool = False,
        start_temp_c: float | None = None,
    ) -> None:
        """Restaura o runner a partir de um checkpoint (retomar ou reiniciar segmento)."""
        profile.validated()
        if not isinstance(state, dict):
            raise ValueError("estado do runner inválido")
        segments = profile.segments
        if not segments:
            raise ValueError("perfil sem segmentos")
        try:
            seg_idx = int(state.get("seg_idx", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError("segment_idx inválido no checkpoint") from exc
        seg_idx = max(0, min(len(segments) - 1, seg_idx))
        self._profile = profile
        self._active = True
        self._done = False
        self._paused = False
        self._paused_reason = ""
        self._phase_before_pause = ""
        self._held_sp = 0.0
        self._soak_anchor_mono = None
        self._ramp_heating = False

        if restart_segment:
            temp = float(start_temp_c) if start_temp_c is not None else float(segments[seg_idx].target_c)
            self._seg_idx = seg_idx
            self._setpoint_c = temp
            self._reset_soak_progress()
            self._soak_delay_accum_s = 0.0
            self._phase = ""
            self._begin_segment(seg_idx, temp)
            return

        phase = str(state.get("phase", ""))
        if phase not in self.PHASES:
            raise ValueError(f"fase inválida no checkpoint: {phase!r}")
        self._seg_idx = seg_idx
        self._phase = phase
        self._setpoint_c = float(state.get("setpoint_c", segments[seg_idx].target_c))
        self._soak_base_s = max(0.0, float(state.get("soak_base_s", state.get("soak_accum_s", 0.0))))
        self._soak_accum_s = max(0.0, float(state.get("soak_accum_s", self._soak_base_s)))
        # O acumulado persistido é a autoridade (o relógio monotônico não é
        # serializável entre processos/reinícios).
        self._soak_base_s = self._soak_accum_s
        self._soak_delay_accum_s = max(0.0, float(state.get("soak_delay_accum_s", 0.0)))
        self._ramp_heating = bool(state.get("ramp_heating", False))
        if bool(state.get("paused", False)):
            self._paused = True
            reason = str(state.get("paused_reason", "") or "MANUAL")
            self._paused_reason = reason
            self._phase_before_pause = str(state.get("phase_before_pause", "") or phase)
            self._held_sp = float(state.get("held_sp", self._setpoint_c))
        if phase == "":
            # Estado degenerado: reinicia o segmento salvo a partir da temperatura atual.
            temp = float(start_temp_c) if start_temp_c is not None else self._setpoint_c
            self._begin_segment(seg_idx, temp)

    # ---- passo de integração ------------------------------------------------
    def tick(self, pv_c: float, dt_s: float, monotonic_s: float | None = None) -> RunnerOutput:
        if self._profile is None:
            return RunnerOutput(FurnaceState.IDLE, pv_c, 0, False, 0.0, None)

        if self._done:
            return RunnerOutput(
                FurnaceState.DONE,
                self._setpoint_c,
                self._seg_idx,
                False,
                0.0,
                0.0,
                soak_accum_s=self._soak_accum_s,
            )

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
                hold_reason=self._paused_reason,
                soak_accum_s=self._soak_accum_s,
                soak_duration_s=self._current_soak_duration_s(),
            )

        dt = max(0.0, float(dt_s)) if dt_s == dt_s else 0.0
        mono = None
        if monotonic_s is not None:
            try:
                mono_val = float(monotonic_s)
                if mono_val == mono_val and abs(mono_val) != float("inf"):
                    mono = mono_val
            except (TypeError, ValueError):
                mono = None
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
                if seg.soak_duration_effective_s > 0.0:
                    self._phase = "SOAK"
                    self._reset_soak_progress()
                else:
                    self._complete_segment(pv_c)
                    event = "segment_complete"

        elif self._phase == "SOAK":
            self._setpoint_c = float(seg.target_c)
            duration_s = seg.soak_duration_effective_s
            tolerance = seg.effective_soak_tolerance_c(self.soak_tolerance_c)
            in_band = abs(float(pv_c) - float(seg.target_c)) <= tolerance
            if in_band:
                remaining_dt = dt
                # Atraso opcional de estabilização do núcleo antes de contar o
                # patamar (ex.: peças espessas com gradiente centro-superfície).
                delay_s = max(0.0, float(getattr(seg, "soak_delay_min", 0.0))) * 60.0
                if self._soak_delay_accum_s < delay_s and remaining_dt > 0.0:
                    consume = min(remaining_dt, delay_s - self._soak_delay_accum_s)
                    self._soak_delay_accum_s += consume
                    remaining_dt -= consume
                if self._soak_delay_accum_s >= delay_s - 1e-9:
                    if remaining_dt > 0.0:
                        if mono is not None:
                            # Contagem por âncora monotônica: sem deriva mesmo
                            # em patamares de 12–48+ h com milhares de passos.
                            if self._soak_anchor_mono is None:
                                self._soak_anchor_mono = mono - remaining_dt
                            elapsed = self._soak_base_s + max(0.0, mono - self._soak_anchor_mono)
                            self._soak_accum_s = max(self._soak_accum_s, elapsed)
                        else:
                            self._soak_base_s += remaining_dt
                            self._soak_accum_s = self._soak_base_s
                    if self._soak_accum_s >= duration_s - 1e-9:
                        # Fecha o patamar exatamente na duração pedida (sem
                        # resíduo do último passo acima do alvo).
                        self._soak_accum_s = duration_s
                        event = "segment_complete"
                        self._complete_segment(pv_c)
            else:
                if str(getattr(seg, "soak_strategy", "strict_soak")) == "strict_soak":
                    # strict_soak: patamar contínuo — sair da banda zera o progresso.
                    if self._soak_accum_s > 0.0 or self._soak_delay_accum_s > 0.0:
                        event = "soak_reset"
                    self._reset_soak_progress()
                    self._soak_delay_accum_s = 0.0
                else:
                    # accumulated_soak: pausa a contagem e preserva o acumulado.
                    self._commit_soak_anchor()

        elif self._phase == "COOL_CONTROLLED":
            end_c = float(seg.cooling_end_c)
            step = (seg.cooling_rate_c_h / 3600.0) * dt
            if self._setpoint_c > end_c:
                self._setpoint_c = max(end_c, self._setpoint_c - step)
            if abs(self._setpoint_c - end_c) <= 1e-9:
                self._setpoint_c = end_c
                if pv_c <= end_c + self.cool_tolerance_c:
                    event = "cool_complete"
                    if self._seg_idx + 1 < len(self._profile.segments):
                        self._advance_to_next_segment(pv_c)
                        event = "segment_complete"
                    else:
                        self._finish_profile()

        elif self._phase == "COOL_NATURAL":
            self._setpoint_c = float(seg.cooling_end_c)
            if pv_c <= seg.cooling_end_c:
                if self._seg_idx + 1 < len(self._profile.segments):
                    event = "segment_complete"
                    self._advance_to_next_segment(float(seg.cooling_end_c))
                else:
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
            hold_reason="",
            soak_accum_s=self._soak_accum_s,
            soak_duration_s=self._current_soak_duration_s(),
        )

    # ---- interno ------------------------------------------------------------
    def state_from_phase(self) -> FurnaceState:
        return self._state_from_phase()

    def _reset_soak_progress(self) -> None:
        self._soak_accum_s = 0.0
        self._soak_base_s = 0.0
        self._soak_anchor_mono = None

    def _commit_soak_anchor(self) -> None:
        """Congela o acumulado atual e descarta a âncora monotônica."""
        if self._soak_anchor_mono is not None:
            self._soak_base_s = max(self._soak_base_s, self._soak_accum_s)
            self._soak_anchor_mono = None
        else:
            self._soak_base_s = max(self._soak_base_s, self._soak_accum_s)

    def _begin_segment(self, idx: int, current_sp_c: float) -> None:
        assert self._profile is not None
        seg = self._profile.segments[idx]
        self._seg_idx = idx
        self._reset_soak_progress()
        self._soak_delay_accum_s = 0.0
        self._setpoint_c = float(current_sp_c)
        self._ramp_heating = False
        if abs(seg.target_c - current_sp_c) > 1e-9:
            self._phase = "RAMP"
            self._ramp_heating = seg.target_c > current_sp_c
            return
        # Já está na temperatura alvo: pula a rampa.
        if seg.soak_duration_effective_s > 0.0:
            self._phase = "SOAK"
            return
        self._complete_segment(current_sp_c)

    def _complete_segment(self, pv_c: float) -> None:
        """Encerra rampa/patamar do segmento atual (entra em resfriamento ou avança)."""
        assert self._profile is not None
        self._commit_soak_anchor()
        seg = self._profile.segments[self._seg_idx]
        if seg.controlled_cooling:
            self._phase = "COOL_CONTROLLED"
            self._setpoint_c = float(seg.target_c)
            return
        self._advance_to_next_segment(pv_c)

    def _advance_to_next_segment(self, pv_c: float) -> None:
        """Passa ao próximo segmento ou inicia o resfriamento natural final."""
        assert self._profile is not None
        self._commit_soak_anchor()
        if self._seg_idx + 1 < len(self._profile.segments):
            self._begin_segment(self._seg_idx + 1, self._setpoint_c)
            return
        last = self._profile.segments[self._seg_idx]
        if last.controlled_cooling:
            # Já concluiu o resfriamento controlado do último segmento.
            self._finish_profile()
            return
        self._phase = "COOL_NATURAL"
        self._setpoint_c = float(last.cooling_end_c)
        if pv_c <= last.cooling_end_c:
            self._finish_profile()

    def _finish_profile(self) -> None:
        self._done = True
        self._active = False
        self._paused = False
        self._paused_reason = ""
        self._phase_before_pause = ""
        self._phase = ""
        self._commit_soak_anchor()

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

    def _current_soak_duration_s(self) -> float:
        if self._profile is None:
            return 0.0
        try:
            seg = self._profile.segments[self._seg_idx]
        except (IndexError, AttributeError):
            return 0.0
        return float(seg.soak_duration_effective_s)

    def _soak_remaining_s(self) -> float:
        if self._profile is None or self._phase != "SOAK":
            return 0.0
        seg = self._profile.segments[self._seg_idx]
        delay_s = max(0.0, float(getattr(seg, "soak_delay_min", 0.0))) * 60.0
        duration_s = seg.soak_duration_effective_s
        return max(
            0.0,
            (delay_s - self._soak_delay_accum_s) + (duration_s - self._soak_accum_s),
        )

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
            if seg.soak_duration_effective_s > 0.0:
                remaining += (
                    seg.soak_duration_effective_s
                    + max(0.0, float(getattr(seg, "soak_delay_min", 0.0))) * 60.0
                )
        elif phase == "SOAK":
            delay_s = max(0.0, float(getattr(seg, "soak_delay_min", 0.0))) * 60.0
            remaining += max(
                0.0,
                (delay_s - self._soak_delay_accum_s)
                + (seg.soak_duration_effective_s - self._soak_accum_s),
            )
        elif phase == "COOL_CONTROLLED":
            rate_s = max(seg.cooling_rate_c_h / 3600.0, 1e-9)
            remaining += abs(sp - seg.cooling_end_c) / rate_s

        # Resfriamento controlado do segmento atual (se ainda não contabilizado).
        prev_temp = seg.target_c
        if phase in ("RAMP", "SOAK", "COOL_CONTROLLED") and seg.controlled_cooling:
            if phase != "COOL_CONTROLLED":
                rate_s = max(seg.cooling_rate_c_h / 3600.0, 1e-9)
                remaining += abs(seg.target_c - seg.cooling_end_c) / rate_s
            prev_temp = seg.cooling_end_c

        # Segmentos seguintes (estimativa assumindo seguimento ideal do SP).
        for j in range(self._seg_idx + 1, len(self._profile.segments)):
            nxt = self._profile.segments[j]
            rate_s = max(nxt.ramp_rate_c_h / 3600.0, 1e-9)
            remaining += abs(nxt.target_c - prev_temp) / rate_s
            if nxt.soak_duration_effective_s > 0.0:
                remaining += (
                    nxt.soak_duration_effective_s
                    + max(0.0, float(getattr(nxt, "soak_delay_min", 0.0))) * 60.0
                )
            if nxt.controlled_cooling:
                rate_s = max(nxt.cooling_rate_c_h / 3600.0, 1e-9)
                remaining += abs(nxt.target_c - nxt.cooling_end_c) / rate_s
                prev_temp = nxt.cooling_end_c
            else:
                prev_temp = nxt.target_c
        return remaining
