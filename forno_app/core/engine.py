"""Motor de controle: integra máquina de estados, PID, SSR e seguranças.

API síncrona e determinística (sem Qt, sem relógio interno): o chamador
(worker da UI ou teste) fornece a leitura do sensor e o intervalo ``dt_s`` a
cada passo e recebe uma amostra de telemetria + comando liga/desliga do SSR.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .. import __version__
from .carburizing import (
    CarburizingSupervisor,
    GuardAction,
    GuardDecision,
    estimate_profile_case_depth_mm,
    fault_code_for_alarm,
)
from .load_profiles import LoadGainProfile, resolve_load_tuning
from .pid import PIDController, PIDGains
from .profile import Profile
from .profile_scaler import ScaledProfileResult, scale_profile
from .safety import FaultCode, SafetyConfig, SafetyMonitor, SensorReading
from .ssr import TimeProportioner
from .state_machine import FurnaceState, ProfileRunner
from .task_record import TaskRecord


def compute_profile_hash(profile: Profile) -> str:
    """SHA-256 canônico do perfil base (usado no checkpoint/retomada)."""
    payload = json.dumps(
        profile.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def catalog_reference_for_profile(profile: Profile | None) -> dict[str, Any]:
    """Resolve ``profile_id``/``source_ref`` do catálogo aberto para a sessão.

    Usa primeiro os metadados opcionais persistidos no próprio perfil
    (``taxonomy_path``/``catalog_version``/``data_source_ref``) e completa o
    que faltar consultando o catálogo local (sem rede). Perfis legados sem
    metadados continuam funcionando: o ID vem do catálogo pelo nome quando
    disponível, ou do próprio nome do perfil.
    """
    empty = {
        "profile_id": None,
        "source_ref": None,
        "taxonomy_path": None,
        "catalog_version": None,
    }
    if profile is None:
        return empty
    entry = None
    catalog = None
    try:
        from .catalog import default_catalog

        catalog = default_catalog()
        entry = catalog.entry_for_profile_name(profile.name)
    except Exception:
        catalog = None
        entry = None
    source_ref = (
        getattr(profile, "data_source_ref", None)
        or (catalog.source_ref_for_entry(entry) if catalog is not None and entry is not None else None)
    )
    profile_id = entry.profile_id if entry is not None else None
    if not profile_id and isinstance(source_ref, str) and "#" in source_ref:
        profile_id = source_ref.rsplit("#", 1)[-1]
    if not profile_id:
        profile_id = profile.name
    taxonomy_path = getattr(profile, "taxonomy_path", None) or (
        catalog.taxonomy_path_for(entry)
        if catalog is not None and entry is not None
        else None
    )
    catalog_version = getattr(profile, "catalog_version", None) or (
        catalog.catalog_version if catalog is not None else None
    )
    return {
        "profile_id": profile_id,
        "source_ref": source_ref,
        "taxonomy_path": taxonomy_path,
        "catalog_version": catalog_version,
    }


@dataclass
class EngineConfig:
    pid_gains: PIDGains = field(default_factory=PIDGains)
    ssr_window_s: float = 2.0
    soak_tolerance_c: float = 3.0
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    process_supervision: bool = True
    auto_resume_after_hold: bool = True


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
    pv_aux_c: float | None = None
    guard_action: str = ""
    alarm_codes: str = ""
    hold_reason: str = ""
    soak_accum_s: float = 0.0
    soak_duration_s: float = 0.0
    soak_remaining_s: float = 0.0
    audio_alert: bool = False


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

        # --- cementação em caixa / supervisão de processo longo --------------
        self.profile_hash: str = ""
        self.box_seal_ack: bool = False
        self.task_record: TaskRecord | None = None
        self.supervisor = CarburizingSupervisor()
        self.last_guard_decision: GuardDecision | None = None
        self.pv_aux_c: float | None = None

        self._last_pv_c: float = math.nan
        self._last_sp_c: float = math.nan
        self._last_duty_pct: float = 0.0
        self._last_heater_on: bool = False
        self._last_remaining_s: float | None = None
        self._mono_s: float = 0.0
        self._auto_hold: bool = False
        self._process_fault: bool = False
        self._fault_state: str = ""
        self._last_guard_action: str = ""
        self._last_runner_snapshot: dict[str, Any] | None = None
        self._fault_checkpoint: dict[str, Any] | None = None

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

    def set_task_record(self, record: TaskRecord | dict[str, Any] | None) -> None:
        """Identificação rastreável da tarefa do próximo ciclo (opcional)."""
        if record is None:
            self.task_record = None
        elif isinstance(record, TaskRecord):
            self.task_record = TaskRecord(**record.to_dict())
        else:
            self.task_record = TaskRecord.from_dict(record)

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
    def _prepare_profile(self, profile: Profile, box_seal_ack: bool) -> Profile:
        if (
            profile.carburizing is not None
            and profile.carburizing.box_seal_required
            and not box_seal_ack
        ):
            raise ValueError(
                "pré-voo de cementação em caixa: confirme a vedação da caixa (box_seal_ack)"
            )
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
        self.profile_hash = compute_profile_hash(profile)
        self.box_seal_ack = bool(box_seal_ack)
        self.manual_override_enabled = False
        self.manual_duty_pct = 0.0
        self.supervisor.reset()
        self.last_guard_decision = None
        self._auto_hold = False
        self._process_fault = False
        self._fault_state = ""
        self._last_guard_action = ""
        self._last_runner_snapshot = None
        self._fault_checkpoint = None
        self._last_duty_pct = 0.0
        self._last_heater_on = False
        return effective_profile

    def start(
        self,
        profile: Profile,
        current_temp_c: float,
        *,
        box_seal_ack: bool = True,
        task_record: TaskRecord | dict[str, Any] | None = None,
    ) -> None:
        if task_record is not None:
            self.set_task_record(task_record)
        if self.state is FurnaceState.FAULT:
            raise RuntimeError("falha ativa: é necessário reset manual antes de iniciar")
        if not math.isfinite(current_temp_c):
            raise ValueError("temperatura atual inválida para iniciar o perfil")
        effective_profile = self._prepare_profile(profile, box_seal_ack)
        self.elapsed_s = 0.0
        self._mono_s = 0.0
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
        if self.runner.active:
            self._last_runner_snapshot = self.runner.snapshot_state()

    def restore_from_snapshot(
        self,
        snap: dict[str, Any],
        current_temp_c: float,
        *,
        restart_segment: bool = False,
        box_seal_ack: bool = True,
    ) -> None:
        """Retoma um ciclo a partir de checkpoint (nunca liga sozinho).

        ``restart_segment=True`` reinicia o segmento salvo a partir da
        temperatura atual; caso contrário retoma o segmento/fase/patamar do
        último estado válido preservando o acumulado e o integral do PID.
        """
        if self.state is FurnaceState.FAULT:
            raise RuntimeError("falha ativa: é necessário reset manual antes de retomar")
        if not math.isfinite(current_temp_c):
            raise ValueError("temperatura atual inválida para retomar o perfil")
        if not isinstance(snap, dict):
            raise ValueError("checkpoint inválido")
        profile_data = snap.get("profile")
        if not isinstance(profile_data, dict):
            raise ValueError("checkpoint sem perfil salvo")
        base_profile = Profile.from_dict(profile_data)
        stored_hash = str(snap.get("profile_hash") or "")
        calc_hash = compute_profile_hash(base_profile)
        if stored_hash and stored_hash != calc_hash:
            raise ValueError("profile_hash do checkpoint não confere com o perfil salvo")
        effective_profile = self._prepare_profile(base_profile, box_seal_ack)
        self.elapsed_s = max(0.0, float(snap.get("elapsed_s") or 0.0))
        self._mono_s = 0.0

        runner_state = snap.get("runner")
        if not isinstance(runner_state, dict):
            runner_state = {}
            try:
                seg_idx = int(snap.get("segment_idx", snap.get("seg_idx", 0)))
            except (TypeError, ValueError):
                seg_idx = 0
            seg_idx = max(0, min(len(effective_profile.segments) - 1, seg_idx))
            soak_s = max(0.0, float(snap.get("elapsed_soak_s") or 0.0))
            runner_state = {
                "seg_idx": seg_idx,
                "phase": "",
                "setpoint_c": float(effective_profile.segments[seg_idx].target_c),
                "soak_accum_s": soak_s,
                "soak_base_s": soak_s,
                "soak_delay_accum_s": 0.0,
            }
        try:
            seg_idx = int(runner_state.get("seg_idx", snap.get("segment_idx", 0)))
        except (TypeError, ValueError):
            seg_idx = 0
        seg_idx = max(0, min(len(effective_profile.segments) - 1, seg_idx))
        runner_state["seg_idx"] = seg_idx

        self.runner = ProfileRunner(soak_tolerance_c=self.config.soak_tolerance_c)
        self.ssr.reset()
        self.pid.reset(float(current_temp_c))
        if restart_segment:
            self.runner.restore_state(
                effective_profile,
                {"seg_idx": seg_idx},
                restart_segment=True,
                start_temp_c=float(current_temp_c),
            )
            self.pid.reset(float(current_temp_c))
        else:
            self.runner.restore_state(
                effective_profile,
                runner_state,
                restart_segment=False,
                start_temp_c=float(current_temp_c),
            )
            integral = snap.get("pid_integral")
            last_pv = snap.get("last_pv", snap.get("pv_c", current_temp_c))
            if integral is not None:
                try:
                    prev = float(last_pv) if last_pv is not None else float(current_temp_c)
                    self.pid.restore(float(integral), prev if math.isfinite(prev) else float(current_temp_c))
                except (TypeError, ValueError):
                    pass
        out = self.runner.tick(float(current_temp_c), 0.0)
        self.state = out.state
        self._last_pv_c = float(current_temp_c)
        self._last_sp_c = float(out.setpoint_c)
        self._last_duty_pct = 0.0
        self._last_heater_on = False
        self._last_remaining_s = out.remaining_s
        if self.runner.active:
            self._last_runner_snapshot = self.runner.snapshot_state()
        self._auto_hold = bool(
            self.runner.active
            and self.runner.paused
            and str(self.runner.paused_reason).startswith("HOLD_SOAK")
        )

    def pause(self) -> bool:
        if self.state not in (FurnaceState.RAMP, FurnaceState.SOAK, FurnaceState.COOL):
            return False
        if not self.runner.pause("MANUAL"):
            return False
        self._auto_hold = False
        self.state = FurnaceState.HOLD
        return True

    def resume(self) -> bool:
        if self.state is not FurnaceState.HOLD:
            return False
        if not self.runner.resume():
            return False
        self._auto_hold = False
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

    def abort(self, timestamp: datetime | None = None) -> TelemetrySample | None:
        """Aborta o ciclo ativo e volta para ``IDLE``; retorna a amostra final."""
        if self.state is FurnaceState.FAULT:
            return None  # em FAULT só sai com reset_fault()
        was_active = self.state in (
            FurnaceState.RAMP,
            FurnaceState.SOAK,
            FurnaceState.COOL,
            FurnaceState.HOLD,
        )
        seg_idx = self.runner.seg_idx
        pv = self._last_pv_c
        sp = self._last_sp_c
        self.runner.abort()
        self.safety.config = self.config.safety
        self.safety.reset()
        self.supervisor.reset()
        self.pid.reset(self._last_pv_c if math.isfinite(self._last_pv_c) else None)
        self.ssr.reset()
        self.state = FurnaceState.IDLE
        self.manual_override_enabled = False
        self.manual_duty_pct = 0.0
        self._last_duty_pct = 0.0
        self._last_heater_on = False
        self._last_remaining_s = None
        self._auto_hold = False
        self._process_fault = False
        self._fault_state = ""
        self.last_guard_decision = None
        self._last_guard_action = ""
        self._last_runner_snapshot = None
        self._fault_checkpoint = None
        if not was_active:
            return None
        ts = timestamp if timestamp is not None else datetime.now(timezone.utc).astimezone()
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        iso = ts.isoformat(timespec="milliseconds")
        return self._emit(
            iso,
            pv,
            sp if math.isfinite(sp) else pv,
            0.0,
            False,
            "",
            None,
            "abort",
            pv_aux_c=self.pv_aux_c,
            seg_idx=seg_idx,
        )

    def finish_cycle(self, timestamp: datetime | None = None) -> TelemetrySample | None:
        """Conclui manualmente o ciclo ativo (``DONE``, duty 0 %) e emite a amostra final.

        Diferente de ``abort()`` (que cancela e volta a ``IDLE``), a conclusão
        preserva o perfil/telemetria como ciclo concluído; o aquecedor é
        desligado imediatamente e o ciclo não é retomado.
        """
        if self.state not in (
            FurnaceState.RAMP,
            FurnaceState.SOAK,
            FurnaceState.COOL,
            FurnaceState.HOLD,
        ):
            return None
        if not self.runner.finish():
            return None
        self.state = FurnaceState.DONE
        pv = self._last_pv_c
        sp = self._last_sp_c if math.isfinite(self._last_sp_c) else pv
        self.pid.reset(pv if math.isfinite(pv) else None)
        self.ssr.reset()
        self.safety.reset()
        self.supervisor.reset()
        self.manual_override_enabled = False
        self.manual_duty_pct = 0.0
        self._last_duty_pct = 0.0
        self._last_heater_on = False
        self._last_remaining_s = 0.0
        self._auto_hold = False
        self._last_guard_action = ""
        self._fault_checkpoint = None
        ts = timestamp if timestamp is not None else datetime.now(timezone.utc).astimezone()
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        iso = ts.isoformat(timespec="milliseconds")
        return self._emit(
            iso,
            pv,
            sp,
            0.0,
            False,
            "",
            0.0,
            "profile_complete",
            pv_aux_c=self.pv_aux_c,
        )

    def reset_fault(self) -> bool:
        """Confirmação manual de falha. Volta para IDLE sem retomar o perfil."""
        if self.state is not FurnaceState.FAULT:
            return False
        self.safety.config = self.config.safety
        self.safety.reset()
        self.supervisor.reset()
        self.fault_code = FaultCode.NONE
        self.runner.abort()
        self.pid.reset(self._last_pv_c if math.isfinite(self._last_pv_c) else None)
        self.state = FurnaceState.IDLE
        self.manual_override_enabled = False
        self.manual_duty_pct = 0.0
        self._last_duty_pct = 0.0
        self._last_heater_on = False
        self._last_remaining_s = None
        self._auto_hold = False
        self._process_fault = False
        self._fault_state = ""
        self.last_guard_decision = None
        self._last_guard_action = ""
        self._last_runner_snapshot = None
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
        catalog_ref = catalog_reference_for_profile(base)
        return {
            "timestamp_iso": _iso_now(),
            "controller_version": __version__,
            "profile_id": catalog_ref["profile_id"],
            "source_ref": catalog_ref["source_ref"],
            "catalog_version": catalog_ref["catalog_version"],
            "profile": {
                "name": base.name if base is not None else "",
                "material": base.material if base is not None else "",
                "schema_version": base.schema_version if base is not None else None,
                "max_temp_c": base.max_temp_c if base is not None else None,
                "profile_id": catalog_ref["profile_id"],
                "source_ref": catalog_ref["source_ref"],
                "taxonomy_path": catalog_ref["taxonomy_path"],
                "catalog_version": catalog_ref["catalog_version"],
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
            "profile_hash": self.profile_hash,
            "box_seal_ack": bool(self.box_seal_ack),
            "task": self.task_record.to_dict() if self.task_record is not None else None,
            "carburizing": (
                {
                    "enabled": True,
                    "case_depth_estimate_mm": (
                        round(estimate_profile_case_depth_mm(effective), 4)
                        if effective is not None and effective.is_carburizing
                        else None
                    ),
                }
                if base is not None and base.is_carburizing
                else {"enabled": False}
            ),
        }

    @property
    def process_checkpoint(self) -> dict[str, Any] | None:
        """Checkpoint preservado de uma falha de processo (retomável após reset)."""
        return dict(self._fault_checkpoint) if self._fault_checkpoint is not None else None

    def _runner_active_state_name(self) -> str:
        if not self.runner.active:
            return FurnaceState.IDLE.value
        if self.runner.paused:
            return FurnaceState.HOLD.value
        phase = self.runner.phase
        if phase == "RAMP":
            return FurnaceState.RAMP.value
        if phase == "SOAK":
            return FurnaceState.SOAK.value
        if phase in ("COOL_CONTROLLED", "COOL_NATURAL"):
            return FurnaceState.COOL.value
        return FurnaceState.RAMP.value

    # ---- snapshot para recuperação de estado --------------------------------
    def snapshot(self) -> dict[str, Any]:
        pv = self._last_pv_c
        sp = self._last_sp_c
        base = self.base_profile if self.base_profile is not None else self.profile
        if self.runner.active:
            runner_state: dict[str, Any] | None = self.runner.snapshot_state()
            self._last_runner_snapshot = runner_state
        else:
            runner_state = self._last_runner_snapshot
        segment_idx = 0
        elapsed_soak_s = 0.0
        if isinstance(runner_state, dict):
            try:
                segment_idx = int(runner_state.get("seg_idx", 0))
            except (TypeError, ValueError):
                segment_idx = 0
            try:
                elapsed_soak_s = max(0.0, float(runner_state.get("soak_accum_s", 0.0)))
            except (TypeError, ValueError):
                elapsed_soak_s = 0.0
        return {
            "timestamp_iso": _iso_now(),
            "state": self.state.value,
            "profile": base.to_dict() if base is not None else None,
            "effective_profile": self.profile.to_dict() if self.profile is not None else None,
            "profile_hash": self.profile_hash,
            "seg_idx": segment_idx,
            "segment_idx": segment_idx,
            "elapsed_s": self.elapsed_s,
            "elapsed_soak_s": elapsed_soak_s,
            "pv_c": pv if math.isfinite(pv) else None,
            "sp_c": sp if math.isfinite(sp) else None,
            "last_pv": pv if math.isfinite(pv) else None,
            "pv_aux_c": self.pv_aux_c if self.pv_aux_c is not None and math.isfinite(self.pv_aux_c) else None,
            "pid": {
                "kp": self.pid.gains.kp,
                "ki": self.pid.gains.ki,
                "kd": self.pid.gains.kd,
            },
            "pid_integral": float(self.pid.integral),
            "ssr_window_s": self.ssr.window_s,
            "manual_duty_pct": self.manual_duty_pct,
            "fault_state": (
                self.fault_code.value
                if self.state is FurnaceState.FAULT
                else self._fault_state
            ),
            "box_seal_ack": bool(self.box_seal_ack),
            "runner": runner_state,
            "effective_config": self.effective_config_dict(),
            "scaling": self.scaling_result.to_dict() if self.scaling_result is not None else None,
            "timestamp_audit_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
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
    def _enter_safety_fault(self, fault: FaultCode, pv: float, dt: float) -> None:
        self.state = FurnaceState.FAULT
        self.fault_code = fault
        self._fault_state = fault.value
        self._process_fault = False
        self._auto_hold = False
        if self.runner.active:
            self._last_runner_snapshot = self.runner.snapshot_state()
        self.runner.abort()
        self.pid.reset(pv if math.isfinite(pv) else None)
        self.manual_override_enabled = False
        self.manual_duty_pct = 0.0
        self._last_duty_pct = 0.0
        self._last_heater_on = False
        self._last_remaining_s = None
        _ = dt

    def _enter_process_fault(
        self,
        fault: FaultCode,
        pv: float,
        guard_action: str,
        alarm_codes: str,
    ) -> None:
        """Falha de processo (supervisão de cementação): latch, saída 0%.

        O runner fica congelado no estado/segmento atual para que o checkpoint
        permita retomar o último estado válido ou reiniciar o segmento após
        confirmação manual (reset manual obrigatório).
        """
        self.state = FurnaceState.FAULT
        self.fault_code = fault
        self._fault_state = fault.value
        self._process_fault = True
        self._auto_hold = False
        if self.runner.active:
            self._last_runner_snapshot = self.runner.snapshot_state()
        self.manual_override_enabled = False
        self.manual_duty_pct = 0.0
        self._last_duty_pct = 0.0
        self._last_heater_on = False
        self._last_remaining_s = None
        _ = (pv, guard_action, alarm_codes)
        # Preserva um checkpoint retomável (estado ativo original + falha) para
        # que, após o reset manual, o usuário escolha retomar/reiniciar/descartar.
        try:
            checkpoint = self.snapshot()
            checkpoint["state"] = self._runner_active_state_name()
            checkpoint["fault_state"] = fault.value
            self._fault_checkpoint = checkpoint
        except Exception:
            self._fault_checkpoint = None

    def step(
        self,
        reading: SensorReading,
        dt_s: float,
        timestamp: datetime | None = None,
        monotonic_s: float | None = None,
    ) -> TelemetrySample:
        dt = float(dt_s) if math.isfinite(dt_s) and dt_s > 0.0 else 0.0
        self.elapsed_s += dt
        ts = timestamp if timestamp is not None else datetime.now(timezone.utc).astimezone()
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        iso = ts.isoformat(timespec="milliseconds")

        pv = float(reading.temp_c) if reading.temp_c is not None else math.nan
        pv_finite = math.isfinite(pv)
        aux = reading.aux_temp_c
        pv_aux: float | None = None
        if aux is not None:
            try:
                aux_val = float(aux)
                if math.isfinite(aux_val):
                    pv_aux = aux_val
            except (TypeError, ValueError):
                pv_aux = None
        self.pv_aux_c = pv_aux

        # Relógio monotônico: o worker passa time.monotonic() no tempo real ou
        # o relógio simulado; sem argumento o motor integra o próprio relógio
        # determinístico (útil em testes e replay).
        if monotonic_s is not None:
            try:
                mono = float(monotonic_s)
                if not math.isfinite(mono):
                    mono = None
                else:
                    self._mono_s = mono
            except (TypeError, ValueError):
                mono = None
        else:
            self._mono_s += dt
            mono = self._mono_s
        if mono is None:
            self._mono_s += dt
            mono = self._mono_s

        # --- FAULT: saída forçada a 0%, latched até reset manual ------------
        if self.state is FurnaceState.FAULT:
            return self._emit(
                iso,
                pv,
                self._last_sp_c,
                0.0,
                False,
                self.fault_code.value,
                None,
                "",
                pv_aux_c=pv_aux,
            )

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
            self._enter_safety_fault(fault, pv, dt)
            return self._emit(
                iso,
                pv,
                self._last_sp_c,
                0.0,
                False,
                fault.value,
                None,
                "fault",
                pv_aux_c=pv_aux,
            )

        # --- DONE (perfil concluído, aguardando novo início/abort) -----------
        if self.state is FurnaceState.DONE:
            sp = self._last_sp_c
            self._last_duty_pct = 0.0
            self._last_heater_on = False
            self._last_pv_c = pv
            self._last_remaining_s = 0.0
            return self._emit(iso, pv, sp, 0.0, False, "", 0.0, "", pv_aux_c=pv_aux)

        # --- Perfil ativo (RAMP/SOAK/COOL/HOLD) ------------------------------
        if self.runner.active:
            out = self.runner.tick(pv, dt, monotonic_s=mono)
            self.state = out.state
            sp = float(out.setpoint_c)
            event = out.event
            guard_action = ""
            alarm_codes = ""
            audio_alert = False

            # Supervisão multiponto/processo (cementação em caixa e ciclos longos).
            if (
                self.profile is not None
                and self.profile.is_carburizing
                and self.config.process_supervision
            ):
                seg_idx = max(0, min(len(self.profile.segments) - 1, out.seg_idx))
                seg = self.profile.segments[seg_idx]
                aux_fault = reading.aux_fault
                if pv_aux is None and aux is not None and aux_fault is None:
                    aux_fault = "range"
                if (
                    aux_fault is None
                    and pv_aux is None
                    and reading.aux_temp_c is None
                    and self.profile.carburizing is not None
                    and self.profile.carburizing.require_aux_sensor
                ):
                    aux_fault = "missing"
                phase_for_guard = self.runner.active_phase or self.runner.phase
                decision = self.supervisor.evaluate(
                    pv_control_c=pv,
                    pv_aux_c=pv_aux,
                    aux_fault=aux_fault,
                    dt_s=dt,
                    segment=seg,
                    phase=phase_for_guard,
                    state=out.state.value,
                    setpoint_c=out.setpoint_c,
                    prev_duty_pct=self._last_duty_pct,
                    auto_hold_latched=self._auto_hold,
                )
                self.last_guard_decision = decision
                if decision.active:
                    guard_action = decision.action
                    alarm_codes = decision.reason
                    audio_alert = bool(decision.audio) and (
                        decision.is_new or decision.action != self._last_guard_action
                    )
                    if decision.action == GuardAction.FAULT.value:
                        code = decision.fault_code
                        if code is None:
                            first_code = (decision.reason or "PROCESS_DEVIATION").split(",")[0]
                            code = fault_code_for_alarm(first_code)
                        self._enter_process_fault(code, pv, guard_action, alarm_codes)
                        self._last_guard_action = guard_action
                        return self._emit(
                            iso,
                            pv,
                            sp,
                            0.0,
                            False,
                            code.value,
                            None,
                            "fault_process",
                            pv_aux_c=pv_aux,
                            guard_action=guard_action,
                            alarm_codes=alarm_codes,
                            hold_reason="",
                            soak_accum_s=out.soak_accum_s,
                            soak_duration_s=out.soak_duration_s,
                            soak_remaining_s=out.soak_remaining_s,
                            audio_alert=audio_alert,
                        )
                    if decision.action == GuardAction.HOLD_SOAK.value:
                        if not self.runner.paused:
                            if self.runner.auto_hold("HOLD_SOAK:" + decision.reason):
                                self._auto_hold = True
                                event = event or "hold_soak"
                        if self.runner.paused and self._auto_hold:
                            out = self.runner.tick(pv, 0.0, monotonic_s=mono)
                            self.state = out.state
                            sp = float(out.setpoint_c)
                            event = event or "hold_soak"
                    elif decision.action == GuardAction.NOTIFY_AUDIO_CMD.value:
                        event = event or "guard_audio"
                    elif decision.action == GuardAction.LOG_ONLY.value:
                        event = event or "guard_log"
                elif (
                    self._auto_hold
                    and self.runner.paused
                    and str(self.runner.paused_reason).startswith("HOLD_SOAK")
                ):
                    if self.config.auto_resume_after_hold:
                        if self.runner.resume():
                            self._auto_hold = False
                            out = self.runner.tick(pv, 0.0, monotonic_s=mono)
                            self.state = out.state
                            sp = float(out.setpoint_c)
                            event = event or "auto_resume"
                self._last_guard_action = guard_action

            if self.runner.active:
                self._last_runner_snapshot = self.runner.snapshot_state()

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
                return self._emit(
                    iso,
                    pv,
                    sp,
                    duty,
                    heater_on,
                    "",
                    0.0,
                    "profile_complete",
                    pv_aux_c=pv_aux,
                    guard_action=guard_action,
                    alarm_codes=alarm_codes,
                    soak_accum_s=out.soak_accum_s,
                    soak_duration_s=out.soak_duration_s,
                    soak_remaining_s=out.soak_remaining_s,
                    audio_alert=audio_alert,
                )
            if out.heater_allowed:
                if dt > 0.0:
                    duty = self.pid.update(sp, pv, dt)
                else:
                    duty = self._last_duty_pct
                # Resfriamento controlado: com PV acima do setpoint o aquecedor
                # não deve atuar. O termo derivativo (PV caindo) poderia gerar
                # duty positivo e frear a queda perto da temperatura ambiente,
                # impedindo o perfil de atingir cooling_end_c.
                if (
                    self.runner.active_phase == "COOL_CONTROLLED"
                    and pv_finite
                    and pv > sp
                ):
                    duty = 0.0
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
            return self._emit(
                iso,
                pv,
                sp,
                float(duty),
                heater_on,
                "",
                out.remaining_s,
                event,
                pv_aux_c=pv_aux,
                guard_action=guard_action,
                alarm_codes=alarm_codes,
                hold_reason=out.hold_reason,
                soak_accum_s=out.soak_accum_s,
                soak_duration_s=out.soak_duration_s,
                soak_remaining_s=out.soak_remaining_s,
                audio_alert=audio_alert,
            )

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
        return self._emit(iso, pv, sp, float(duty), heater_on, "", None, "", pv_aux_c=pv_aux)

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
        *,
        pv_aux_c: float | None = None,
        guard_action: str = "",
        alarm_codes: str = "",
        hold_reason: str = "",
        soak_accum_s: float = 0.0,
        soak_duration_s: float = 0.0,
        soak_remaining_s: float = 0.0,
        audio_alert: bool = False,
        seg_idx: int | None = None,
    ) -> TelemetrySample:
        pv_out = pv_c if math.isfinite(pv_c) else math.nan
        sp_out = sp_c if math.isfinite(sp_c) else math.nan
        resolved_seg_idx = (
            self.runner.seg_idx if (self.runner.active or self.state is FurnaceState.DONE) else 0
        )
        if seg_idx is not None:
            resolved_seg_idx = int(seg_idx)
        return TelemetrySample(
            timestamp_iso=iso,
            elapsed_s=float(self.elapsed_s),
            state=self.state.value,
            seg_idx=int(resolved_seg_idx),
            sp_c=float(sp_out),
            pv_c=float(pv_out),
            duty_pct=float(duty_pct),
            fault_code=str(fault_code),
            heater_on=bool(heater_on),
            remaining_s=remaining_s,
            event=event,
            pv_aux_c=(
                float(pv_aux_c)
                if pv_aux_c is not None and math.isfinite(float(pv_aux_c))
                else None
            ),
            guard_action=str(guard_action or ""),
            alarm_codes=str(alarm_codes or ""),
            hold_reason=str(hold_reason or ""),
            soak_accum_s=float(soak_accum_s),
            soak_duration_s=float(soak_duration_s),
            soak_remaining_s=float(soak_remaining_s),
            audio_alert=bool(audio_alert),
        )
