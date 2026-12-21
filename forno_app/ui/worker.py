"""Worker thread: laço de controle em tempo real, backend de E/S e logging.

A UI conversa com o worker apenas por fila de comandos (thread-safe) e sinais
Qt. Assim, bloqueios da UI (diálogos, redesenho, janela arrastada) não
interferem no laço de controle nem na supervisão de segurança.

No backend simulado o tempo pode ser acelerado (``set_time_scale``). Nesse
caso o passo de simulação é subdividido em subpassos de no máximo
``SIM_SUBSTEP_S`` segundos simulados, de modo que PID e segurança continuam
sendo avaliados com a mesma resolução do modo 1x.
"""

from __future__ import annotations

import json
import math
import os
import queue
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal

from ..core.engine import ControlEngine, EngineConfig, TelemetrySample
from ..core.pid import PIDGains
from ..core.profile import Profile
from ..core.safety import FAULT_DESCRIPTIONS_PT, SensorReading
from ..core.state_machine import FurnaceState
from ..io.backend import BackendError, HardwareBackend
from ..storage.csv_logger import CsvLogger
from ..storage.state_store import ACTIVE_STATES, StateStore

CONTROL_PERIOD_S = 0.25
SNAPSHOT_PERIOD_S = 5.0
SIM_SUBSTEP_S = 1.0


class EngineWorker(QThread):
    sampleReady = Signal(object)            # TelemetrySample
    stateChanged = Signal(str)              # FurnaceState.value
    faultRaised = Signal(str, str)          # código, descrição
    backendStatus = Signal(bool, str)       # conectado, mensagem
    logPathChanged = Signal(str)
    errorOccurred = Signal(str)
    profileCompleted = Signal(str)          # nome do perfil

    def __init__(
        self,
        config: EngineConfig,
        log_dir: str | Path,
        state_store_path: str | Path,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._engine = ControlEngine(config)
        self._log_dir = Path(log_dir)
        self._state_store = StateStore(state_store_path)
        self._session_path = Path(state_store_path).with_name("hardware_session.json")
        self._commands: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._backend: HardwareBackend | None = None
        self._logger: CsvLogger | None = None
        self._time_scale = 1.0
        self._last_state_emitted = ""
        self._last_fault_emitted = ""
        self._last_completed_emitted = ""
        self._last_snapshot_t = 0.0
        self._snapshot_cleared = True
        self._last_comm_error: str | None = None

    # ---- API chamada pela UI (thread principal) -----------------------------
    def connect_backend(self, backend: HardwareBackend) -> None:
        self._send("connect", backend)

    def disconnect_backend(self) -> None:
        self._send("disconnect", None)

    def start_profile(self, profile: Profile) -> None:
        self._send("start", profile)

    def toggle_pause(self) -> None:
        self._send("toggle_pause", None)

    def next_segment(self) -> None:
        self._send("next_segment", None)

    def abort(self) -> None:
        self._send("abort", None)

    def reset_fault(self) -> None:
        self._send("reset_fault", None)

    def set_gains(self, gains: PIDGains) -> None:
        self._send("set_gains", gains)

    def set_ssr_window(self, window_s: float) -> None:
        self._send("set_window", window_s)

    def set_manual_override(self, enabled: bool, duty_pct: float) -> None:
        self._send("set_manual", (bool(enabled), float(duty_pct)))

    def set_time_scale(self, scale: float) -> None:
        self._send("set_time_scale", float(scale))

    def set_log_dir(self, directory: str | Path) -> None:
        self._send("set_log_dir", Path(directory))

    def restore_config(self, snapshot: dict[str, Any]) -> None:
        self._send("restore_config", snapshot)

    def request_stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        self._send("stop", None)

    # ---- thread de controle --------------------------------------------------
    def _send(self, cmd: str, arg: Any) -> None:
        self._commands.put((cmd, arg))
        self._wake_event.set()

    def run(self) -> None:  # noqa: D401
        self._open_logger()
        next_tick = time.monotonic()
        try:
            while not self._stop_event.is_set():
                self._process_commands()
                now = time.monotonic()
                if now >= next_tick:
                    self._tick(CONTROL_PERIOD_S)
                    next_tick += CONTROL_PERIOD_S
                    if next_tick < now:
                        next_tick = now + CONTROL_PERIOD_S
                else:
                    timeout = min(next_tick - now, 0.05)
                    self._wake_event.wait(timeout)
                    self._wake_event.clear()
        finally:
            self._shutdown()

    def _open_logger(self) -> None:
        try:
            self._logger = CsvLogger(self._log_dir)
            self.logPathChanged.emit(str(self._logger.path))
        except OSError as exc:
            self._logger = None
            self.errorOccurred.emit(f"não foi possível abrir o CSV de log: {exc}")

    def _close_logger(self) -> None:
        if self._logger is not None:
            try:
                self._logger.close()
            except OSError:
                pass
            self._logger = None

    def _process_commands(self) -> None:
        while True:
            try:
                cmd, arg = self._commands.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_command(cmd, arg)
            except Exception as exc:  # nunca deixa uma exceção matar o worker
                self.errorOccurred.emit(f"erro no comando '{cmd}': {exc}")

    def _handle_command(self, cmd: str, arg: Any) -> None:
        engine = self._engine
        if cmd == "stop":
            self._stop_event.set()
        elif cmd == "connect":
            self._handle_connect(arg)
        elif cmd == "disconnect":
            if engine.state not in (FurnaceState.IDLE, FurnaceState.DONE):
                self.errorOccurred.emit("não é possível desconectar com um perfil ativo; aborte ou resete a falha primeiro")
                return
            self._close_backend()
            self.backendStatus.emit(False, "Desconectado")
        elif cmd == "start":
            self._handle_start(arg)
        elif cmd == "toggle_pause":
            if engine.state is FurnaceState.HOLD:
                if engine.resume():
                    self._emit_state(engine.state.value)
            else:
                if engine.pause():
                    self._emit_state(engine.state.value)
                else:
                    self.errorOccurred.emit("não há perfil ativo para pausar")
        elif cmd == "next_segment":
            if engine.next_segment():
                self._emit_state(engine.state.value)
                self._maybe_save_or_clear_snapshot()
            else:
                self.errorOccurred.emit("não há perfil ativo para avançar segmento")
        elif cmd == "abort":
            if engine.state is FurnaceState.FAULT:
                self.errorOccurred.emit("falha ativa: use 'Resetar falha' após verificar o forno")
                return
            if engine.state not in (FurnaceState.IDLE, FurnaceState.DONE):
                engine.abort()
                self._emit_state(engine.state.value)
                self._clear_snapshot()
        elif cmd == "reset_fault":
            if engine.reset_fault():
                self._last_fault_emitted = ""
                self._emit_state(engine.state.value)
                self._clear_snapshot()
            else:
                self.errorOccurred.emit("não há falha ativa para resetar")
        elif cmd == "set_gains":
            try:
                engine.set_pid_gains(arg)
            except (ValueError, TypeError) as exc:
                self.errorOccurred.emit(str(exc))
        elif cmd == "set_window":
            try:
                engine.set_ssr_window(arg)
            except ValueError as exc:
                self.errorOccurred.emit(str(exc))
        elif cmd == "set_manual":
            enabled, duty = arg
            try:
                engine.set_manual_override(enabled, duty)
            except (RuntimeError, ValueError) as exc:
                self.errorOccurred.emit(str(exc))
        elif cmd == "set_time_scale":
            if arg > 0 and math.isfinite(arg):
                self._time_scale = arg
        elif cmd == "set_log_dir":
            self._close_logger()
            self._log_dir = Path(arg)
            self._open_logger()
        elif cmd == "restore_config":
            engine.restore_config_from_snapshot(arg)
        else:
            self.errorOccurred.emit(f"comando desconhecido: {cmd}")

    def _handle_connect(self, backend: HardwareBackend) -> None:
        engine = self._engine
        if engine.state not in (FurnaceState.IDLE, FurnaceState.DONE):
            self.errorOccurred.emit("aborte o perfil antes de trocar o backend de hardware")
            return
        self._close_backend()
        self._backend = backend
        try:
            backend.open()
        except Exception as exc:
            self._backend = None
            self.backendStatus.emit(False, f"Falha ao conectar: {exc}")
            return
        self._write_hardware_session()
        self.backendStatus.emit(True, f"Conectado ({backend.name})")

    def _write_hardware_session(self) -> None:
        """Persiste o JSON de sessão do hardware (reprodutibilidade)."""
        backend = self._backend
        if backend is None:
            return
        try:
            if hasattr(backend, "session_record"):
                record = dict(backend.session_record())
            else:
                record = {
                    "driver_id": getattr(backend, "name", type(backend).__name__),
                    "transport": "legacy",
                    "register_map_version": "",
                    "role": "SUPERVISED_DUTY",
                }
            caps = backend.capabilities() if hasattr(backend, "capabilities") else None
            payload = {
                "schema_version": 1,
                "timestamp_iso": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                "driver_id": record.get("driver_id", ""),
                "transport": record.get("transport", ""),
                "register_map_version": record.get("register_map_version", ""),
                "role": record.get("role", ""),
                "config_hash": record.get("config_hash", ""),
                "device_id": record.get("device_id", ""),
                "firmware_version": record.get("firmware_version", ""),
                "session": record,
                "capabilities": caps.to_dict() if caps is not None and hasattr(caps, "to_dict") else None,
            }
            tmp = Path(str(self._session_path) + ".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self._session_path)
        except (OSError, TypeError, ValueError):
            pass

    def _close_backend(self) -> None:
        if self._backend is not None:
            try:
                self._backend.close()
            except Exception:
                pass
            self._backend = None

    def _handle_start(self, profile: Profile) -> None:
        engine = self._engine
        if engine.state is FurnaceState.FAULT:
            self.errorOccurred.emit("falha ativa: é necessário resetar a falha manualmente antes de iniciar")
            return
        if self._backend is None or not getattr(self._backend, "connected", False):
            self.errorOccurred.emit("backend desconectado: conecte o hardware (ou simulador) antes de iniciar")
            return
        # Valida tipo de termopar, faixa do driver e presença dos canais antes de iniciar.
        validate = getattr(self._backend, "validate_channels", None)
        if callable(validate):
            try:
                validate()
            except Exception as exc:
                self.errorOccurred.emit(f"validação de canais/termopar falhou: {exc}")
                return
        try:
            reading = self._backend.read_temperature()
        except Exception as exc:
            self.errorOccurred.emit(f"falha de leitura ao iniciar: {exc}")
            return
        if reading.fault is not None or not math.isfinite(reading.temp_c):
            self.errorOccurred.emit("leitura de temperatura inválida: não é possível iniciar o perfil")
            return
        try:
            engine.start(profile, reading.temp_c)
        except (RuntimeError, ValueError) as exc:
            self.errorOccurred.emit(str(exc))
            return
        self._last_fault_emitted = ""
        self._last_state_emitted = ""
        self._last_completed_emitted = ""
        self._write_cycle_metadata()
        self._save_snapshot()
        self._emit_state(engine.state.value)

    def _write_cycle_metadata(self) -> None:
        if self._logger is None:
            return
        try:
            metadata = self._engine.cycle_metadata()
            backend = self._backend
            if backend is not None and hasattr(backend, "session_record"):
                try:
                    metadata["driver"] = dict(backend.session_record())
                except Exception:
                    pass
            self._logger.write_metadata(metadata)
        except (OSError, ValueError, TypeError):
            pass

    def _emit_state(self, state: str) -> None:
        if state != self._last_state_emitted:
            self._last_state_emitted = state
            self.stateChanged.emit(state)

    def _save_snapshot(self) -> None:
        try:
            self._state_store.save(self._engine.snapshot())
            self._last_snapshot_t = time.monotonic()
            self._snapshot_cleared = False
        except OSError:
            pass

    def _clear_snapshot(self) -> None:
        try:
            self._state_store.clear()
            self._snapshot_cleared = True
        except OSError:
            pass

    def _maybe_save_or_clear_snapshot(self) -> None:
        if self._engine.state.value in ACTIVE_STATES:
            self._save_snapshot()
        else:
            self._clear_snapshot()

    def _apply_output(self, backend: HardwareBackend, sample: TelemetrySample) -> None:
        """Envia a saída respeitando o papel do driver (FULL_LOOP vs duty)."""
        if getattr(backend, "full_loop", False):
            backend.write_setpoint(sample.sp_c)  # type: ignore[attr-defined]
            return
        if getattr(backend, "supports_average_duty", False):
            backend.write_duty(sample.duty_pct)  # type: ignore[attr-defined]
        else:
            backend.write_heater(sample.heater_on)

    # ---- passo de controle ---------------------------------------------------
    def _control_step(self, dt_s: float) -> TelemetrySample | None:
        """Executa um passo de E/S + controle. Retorna None se não há backend."""
        engine = self._engine
        backend = self._backend
        if backend is None or not getattr(backend, "connected", False):
            return None
        simulated = bool(getattr(backend, "is_simulated", False))
        comm_error: str | None = None

        if simulated:
            try:
                backend.tick(dt_s)
                reading = backend.read_temperature()
            except Exception as exc:
                reading = SensorReading(temp_c=math.nan, fault="comm")
                comm_error = str(exc)
            sample = engine.step(reading, dt_s)
            try:
                self._apply_output(backend, sample)
            except Exception as exc:
                sample = engine.step(SensorReading(temp_c=math.nan, fault="comm"), 0.0)
                comm_error = f"falha ao comandar SSR: {exc}"
        else:
            try:
                reading = backend.read_temperature()
            except BackendError as exc:
                reading = SensorReading(temp_c=math.nan, fault="comm")
                comm_error = str(exc)
            except Exception as exc:
                reading = SensorReading(temp_c=math.nan, fault="comm")
                comm_error = str(exc)
            sample = engine.step(reading, dt_s)
            try:
                # Em FAULT o passo acima já devolve duty/heater desligado (fail-safe).
                self._apply_output(backend, sample)
            except Exception as exc:
                # Falha ao comandar o SSR -> registra perda de comunicação e força FAULT.
                sample = engine.step(SensorReading(temp_c=math.nan, fault="comm"), 0.0)
                comm_error = f"falha ao comandar SSR: {exc}"

        if comm_error and self._last_comm_error != comm_error:
            self.backendStatus.emit(False, f"Comunicação perdida: {comm_error}")
        self._last_comm_error = comm_error
        return sample

    def _tick(self, period_real_s: float) -> None:
        backend = self._backend
        if backend is None or not getattr(backend, "connected", False):
            # Sem backend conectado não há leitura nem comando; o corte físico
            # independente deve manter o forno seguro (ver docs/seguranca.md).
            return

        simulated = bool(getattr(backend, "is_simulated", False))
        dt_total = period_real_s * (self._time_scale if simulated else 1.0)
        sample: TelemetrySample | None = None

        if simulated and dt_total > SIM_SUBSTEP_S:
            remaining = dt_total
            while remaining > 1e-9 and not self._stop_event.is_set():
                h = min(SIM_SUBSTEP_S, remaining)
                remaining -= h
                sample = self._control_step(h)
                if sample is None:
                    return
                if sample.state == FurnaceState.FAULT.value:
                    break
        else:
            sample = self._control_step(dt_total)
            if sample is None:
                return

        self._publish(sample)

    def _publish(self, sample: TelemetrySample) -> None:
        engine = self._engine
        if self._logger is not None:
            try:
                self._logger.log(sample)
            except OSError:
                pass

        self.sampleReady.emit(sample)
        self._emit_state(sample.state)

        if sample.fault_code:
            if sample.fault_code != self._last_fault_emitted:
                self._last_fault_emitted = sample.fault_code
                desc = FAULT_DESCRIPTIONS_PT.get(sample.fault_code, sample.fault_code)
                self.faultRaised.emit(sample.fault_code, desc)
        else:
            self._last_fault_emitted = ""

        if sample.event == "profile_complete" and sample.state == FurnaceState.DONE.value:
            key = f"{engine.profile.name if engine.profile is not None else ''}:{sample.elapsed_s:.0f}"
            if key != self._last_completed_emitted:
                self._last_completed_emitted = key
                self.profileCompleted.emit(engine.profile.name if engine.profile is not None else "")

        state = sample.state
        if state in ACTIVE_STATES:
            if not self._snapshot_cleared and time.monotonic() - self._last_snapshot_t >= SNAPSHOT_PERIOD_S:
                self._save_snapshot()
        elif state == FurnaceState.DONE.value and not self._snapshot_cleared:
            self._clear_snapshot()

    def _shutdown(self) -> None:
        engine = self._engine
        try:
            if engine.state.value in ACTIVE_STATES:
                self._save_snapshot()
        except Exception:
            pass
        self._close_logger()
        if self._backend is not None:
            try:
                # backend.close() deve desligar o SSR (fail-safe)
                self._backend.close()
            except Exception:
                pass
            self._backend = None
