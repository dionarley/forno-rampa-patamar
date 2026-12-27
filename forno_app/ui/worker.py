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

from ..core.engine import ControlEngine, EngineConfig, TelemetrySample, compute_profile_hash
from ..core.pid import PIDGains
from ..core.profile import Profile
from ..core.safety import FAULT_DESCRIPTIONS_PT, SensorReading
from ..core.signaling import (
    OFF_SIGNAL,
    SILENT_MODES,
    SignalCommand,
    automatic_signal_for_sample,
    signal_for_alert,
    silence_signal,
)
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
    audioAlert = Signal(str)                # ação/código de alarme sonoro
    guardRaised = Signal(str, str)          # ação, códigos de alarme
    signalChanged = Signal(object, bool, str)  # comando físico, enviado?, detalhe
    backendSignalSupport = Signal(bool)     # backend conectado tem saída física?

    def __init__(
        self,
        config: EngineConfig,
        log_dir: str | Path,
        state_store_path: str | Path,
        parent=None,
        log_max_bytes: int | None = 5 * 1024 * 1024,
        log_retention_files: int = 20,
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
        self._cycle_meta_open = False
        self._pending_cycle_outcome = ""
        self._last_snapshot_t = 0.0
        self._snapshot_cleared = True
        self._last_comm_error: str | None = None
        self._log_max_bytes = log_max_bytes
        self._log_retention_files = int(log_retention_files)
        self._sim_clock_s = 0.0
        self._last_audio_key = ""
        self._last_guard_key = ""
        self._auto_signal_key = ""
        self._auto_signal_mode = "off"
        self._test_signal_key = ""
        self._muted_signal_key = ""
        self._last_signal: SignalCommand | None = None
        self._box_seal_ack = True
        self._resume_mode = ""

    # ---- API chamada pela UI (thread principal) -----------------------------
    def connect_backend(self, backend: HardwareBackend) -> None:
        self._send("connect", backend)

    def disconnect_backend(self) -> None:
        self._send("disconnect", None)

    def start_profile(self, profile: Profile, box_seal_ack: bool = True, task_record=None) -> None:
        self._send("start", (profile, bool(box_seal_ack), task_record))

    def resume_from_snapshot(
        self,
        snapshot: dict[str, Any],
        mode: str = "resume",
        box_seal_ack: bool = True,
    ) -> None:
        self._send("resume", (dict(snapshot), str(mode), bool(box_seal_ack)))

    def toggle_pause(self) -> None:
        self._send("toggle_pause", None)

    def next_segment(self) -> None:
        self._send("next_segment", None)

    def finish_cycle(self) -> None:
        """Conclui manualmente o ciclo ativo como ``DONE`` (aquecedor desligado)."""
        self._send("finish_cycle", None)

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

    def test_signal(self, key: str) -> None:
        """Aciona um padrão de sinalização física na bancada (danger/warning/notice/off)."""
        self._send("test_signal", str(key))

    def acknowledge_signal(self) -> None:
        """Reconhece/silencia o buzzer físico mantendo a baliza de perigo/aviso."""
        self._send("ack_signal", None)

    def clear_test_signal(self) -> None:
        """Encerra o padrão de bancada; um alarme real ativo continua prioritário."""
        self._send("clear_test_signal", None)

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
            self._logger = CsvLogger(
                self._log_dir,
                max_bytes=self._log_max_bytes,
                retention_files=self._log_retention_files,
            )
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
            if isinstance(arg, tuple) and len(arg) == 3:
                profile, ack, task_record = arg
                self._handle_start(profile, box_seal_ack=bool(ack), task_record=task_record)
            elif isinstance(arg, tuple) and len(arg) == 2:
                profile, ack = arg
                self._handle_start(profile, box_seal_ack=bool(ack))
            else:
                self._handle_start(arg)
        elif cmd == "resume":
            snapshot, mode, ack = arg
            self._handle_resume(snapshot, mode=mode, box_seal_ack=bool(ack))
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
        elif cmd == "finish_cycle":
            sample = engine.finish_cycle()
            if sample is None:
                self.errorOccurred.emit("não há perfil ativo para concluir o ciclo")
                return
            self._pending_cycle_outcome = "completed_manual"
            try:
                self._publish(sample)
            finally:
                self._pending_cycle_outcome = ""
            self._clear_snapshot()
        elif cmd == "abort":
            if engine.state is FurnaceState.FAULT:
                self.errorOccurred.emit("falha ativa: use 'Resetar falha' após verificar o forno")
                return
            if engine.state not in (FurnaceState.IDLE, FurnaceState.DONE):
                sample = engine.abort()
                self._pending_cycle_outcome = "aborted"
                try:
                    if sample is not None:
                        self._publish(sample)
                    else:
                        self._emit_state(engine.state.value)
                finally:
                    self._pending_cycle_outcome = ""
                self._clear_snapshot()
        elif cmd == "reset_fault":
            if engine.reset_fault():
                self._last_fault_emitted = ""
                checkpoint = engine.process_checkpoint
                if checkpoint:
                    # Falha de processo (cementação): mantém checkpoint para
                    # retomada/reinício manual após o reset; nunca religa sozinho.
                    try:
                        self._state_store.save(checkpoint)
                        self._snapshot_cleared = False
                    except OSError:
                        pass
                else:
                    self._clear_snapshot()
                self._auto_signal_key = ""
                self._auto_signal_mode = "off"
                self._test_signal_key = ""
                self._muted_signal_key = ""
                self._apply_signal(force=True)
                self._emit_state(engine.state.value)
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
        elif cmd == "test_signal":
            self._handle_test_signal(str(arg))
        elif cmd == "ack_signal":
            self._handle_ack_signal()
        elif cmd == "clear_test_signal":
            self._test_signal_key = ""
            if not self._has_real_auto_alert():
                self._muted_signal_key = ""
            self._apply_signal(force=True)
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
        self.backendSignalSupport.emit(bool(getattr(backend, "supports_signaling", False)))
        self._apply_signal(force=True)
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
        backend = self._backend
        if backend is not None:
            if bool(getattr(backend, "supports_signaling", False)) and getattr(backend, "connected", False):
                try:
                    backend.write_signaling(OFF_SIGNAL)
                except Exception:
                    pass
            try:
                backend.close()
            except Exception:
                pass
            self._backend = None
        self._auto_signal_key = ""
        self._auto_signal_mode = "off"
        self._test_signal_key = ""
        self._muted_signal_key = ""
        self.backendSignalSupport.emit(False)
        self._apply_signal(force=True)

    # ---- sinalização física (buzzer + baliza) --------------------------------
    def _has_real_auto_alert(self) -> bool:
        """Há alarme automático (perigo/aviso/notificação) ativo?"""
        return bool(
            self._auto_signal_key and self._auto_signal_mode not in SILENT_MODES
        )

    def _handle_test_signal(self, key: str) -> None:
        normalized = key.strip().lower()
        if normalized not in ("off", "notice", "warning", "danger"):
            self.errorOccurred.emit(f"padrão de sinalização desconhecido: {key!r}")
            return
        if normalized == "off":
            self._test_signal_key = ""
            if not self._has_real_auto_alert():
                self._muted_signal_key = ""
            self._apply_signal(force=True)
            return
        self._test_signal_key = normalized
        # Nova ocorrência de teste volta a soar; alarme real ativo continua
        # prioritário e mantém seu próprio silenciamento. Em operação normal
        # (verde/laranja silenciosos) o teste de bancada pode sobrepor o estado
        # automático temporariamente.
        if not self._has_real_auto_alert():
            self._muted_signal_key = ""
        self._apply_signal(force=True)

    def _handle_ack_signal(self) -> None:
        if self._has_real_auto_alert():
            active_key = self._auto_signal_key
        elif self._test_signal_key:
            active_key = f"TEST:{self._test_signal_key}"
        else:
            active_key = self._auto_signal_key
        if not active_key:
            return
        self._muted_signal_key = active_key
        self._apply_signal(force=True)

    def _desired_signal(self) -> SignalCommand:
        # Alarme real (perigo/aviso/notificação) tem prioridade sobre o teste de
        # bancada; os modos silenciosos de operação/pausa ficam abaixo do teste.
        if self._has_real_auto_alert():
            key = self._auto_signal_key
            mode = self._auto_signal_mode
        elif self._test_signal_key:
            key = f"TEST:{self._test_signal_key}"
            mode = self._test_signal_key
        elif self._auto_signal_key:
            key = self._auto_signal_key
            mode = self._auto_signal_mode
        else:
            return OFF_SIGNAL
        if key == self._muted_signal_key:
            return silence_signal(mode)
        return signal_for_alert(mode, buzzer=True)

    def _apply_signal(self, *, force: bool = False) -> None:
        desired = self._desired_signal()
        if not force and desired == self._last_signal:
            return
        self._last_signal = desired
        backend = self._backend
        sent = False
        if backend is not None and getattr(backend, "connected", False) and bool(
            getattr(backend, "supports_signaling", False)
        ):
            try:
                backend.write_signaling(desired)
                sent = True
                detail = "enviado ao hardware"
            except Exception as exc:
                detail = f"falha ao acionar sinalizadores físicos: {exc}"
                self.errorOccurred.emit(detail)
        elif backend is not None and getattr(backend, "connected", False):
            detail = "simulado: hardware conectado sem saída de sinalização configurada"
        else:
            detail = "simulado: sem hardware conectado"
        self.signalChanged.emit(desired, sent, detail)

    def _update_signal_from_sample(self, sample: TelemetrySample) -> None:
        profile_name = self._engine.profile.name if self._engine.profile is not None else ""
        key, mode = automatic_signal_for_sample(
            state=sample.state,
            fault_code=sample.fault_code,
            guard_action=sample.guard_action,
            alarm_codes=sample.alarm_codes,
            profile_name=profile_name,
            event=sample.event,
        )
        real_alert = bool(key and mode not in SILENT_MODES)
        if real_alert:
            # Alarme real tem prioridade sobre qualquer teste de bancada;
            # os modos silenciosos (run/hold) não apagam um teste em curso.
            self._test_signal_key = ""
        if key != self._auto_signal_key:
            # Um novo alarme real volta a soar (limpa reconhecimento anterior).
            # Transições entre modos silenciosos (run/hold/off) não podem
            # reativar um teste de bancada que o operador já silenciou; apenas
            # um reconhecimento antigo de alarme real é descartado.
            muted_test = self._muted_signal_key.startswith("TEST:")
            if real_alert or (self._muted_signal_key and not muted_test):
                self._muted_signal_key = ""
            self._auto_signal_key = key
            self._auto_signal_mode = mode
        self._apply_signal()

    @staticmethod
    def _read_reading(backend: HardwareBackend) -> SensorReading:
        """Lê o canal de controle e anexa o canal auxiliar/carga (multiponto)."""
        read_channels = getattr(backend, "read_channels", None)
        if callable(read_channels):
            channels = read_channels()
            caps = None
            caps_fn = getattr(backend, "capabilities", None)
            if callable(caps_fn):
                try:
                    caps = caps_fn()
                except Exception:
                    caps = None
            control_key = getattr(caps, "control_channel", None) or "pv_control"
            if control_key not in channels:
                for key in ("pv_control", "pv_carga", "pv_c"):
                    if key in channels:
                        control_key = key
                        break
            control = channels.get(control_key)
            if control is None:
                # Fallback para a leitura única do backend.
                return backend.read_temperature()
            aux_val = control.aux_temp_c
            aux_fault = control.aux_fault
            if aux_val is None and aux_fault is None:
                aux_candidates = []
                aux_keys = getattr(caps, "aux_channels", None) or ("pv_aux", "pv_carga")
                aux_candidates.extend(list(aux_keys))
                aux_candidates.extend(["pv_aux", "pv_carga", "pv_aux_c"])
                for key in aux_candidates:
                    if key in channels and key != control_key:
                        aux = channels[key]
                        if aux is not None:
                            aux_val = aux.temp_c
                            aux_fault = aux.fault
                        break
            return SensorReading(
                temp_c=control.temp_c,
                fault=control.fault,
                aux_temp_c=aux_val,
                aux_fault=aux_fault,
            )
        reading = backend.read_temperature()
        # Backend legado simulado: expõe a câmara (T1) como auxiliar quando há 2ª ordem.
        furnace = getattr(backend, "furnace", None)
        if reading.aux_temp_c is None and reading.aux_fault is None and furnace is not None:
            try:
                aux_temp = furnace.t1_c if getattr(furnace, "order", 2) == 2 else furnace.true_temp_c
                return SensorReading(
                    temp_c=reading.temp_c,
                    fault=reading.fault,
                    aux_temp_c=float(aux_temp),
                    aux_fault=None,
                )
            except Exception:
                pass
        return reading

    def _prepare_backend(self) -> SensorReading | None:
        backend = self._backend
        if backend is None or not getattr(backend, "connected", False):
            self.errorOccurred.emit("backend desconectado: conecte o hardware (ou simulador) antes de iniciar")
            return None
        validate = getattr(backend, "validate_channels", None)
        if callable(validate):
            try:
                validate()
            except Exception as exc:
                self.errorOccurred.emit(f"validação de canais/termopar falhou: {exc}")
                return None
        try:
            reading = self._read_reading(backend)
        except Exception as exc:
            self.errorOccurred.emit(f"falha de leitura ao iniciar: {exc}")
            return None
        if reading.fault is not None or not math.isfinite(reading.temp_c):
            self.errorOccurred.emit("leitura de temperatura inválida: não é possível iniciar o perfil")
            return None
        return reading

    def _handle_start(self, profile: Profile, box_seal_ack: bool = True, task_record=None) -> None:
        engine = self._engine
        if engine.state is FurnaceState.FAULT:
            self.errorOccurred.emit("falha ativa: é necessário resetar a falha manualmente antes de iniciar")
            return
        if (
            profile.carburizing is not None
            and profile.carburizing.box_seal_required
            and not box_seal_ack
        ):
            self.errorOccurred.emit("pré-voo de cementação: confirme a vedação da caixa antes de iniciar")
            return
        reading = self._prepare_backend()
        if reading is None:
            return
        try:
            engine.start(profile, reading.temp_c, box_seal_ack=box_seal_ack, task_record=task_record)
        except (RuntimeError, ValueError) as exc:
            self.errorOccurred.emit(str(exc))
            return
        self._box_seal_ack = bool(box_seal_ack)
        self._sim_clock_s = 0.0
        self._last_audio_key = ""
        self._last_guard_key = ""
        self._last_fault_emitted = ""
        self._last_state_emitted = ""
        self._last_completed_emitted = ""
        self._reset_signals_for_new_cycle()
        self._write_cycle_metadata()
        self._save_snapshot()
        self._emit_state(engine.state.value)

    def _handle_resume(
        self,
        snapshot: dict[str, Any],
        *,
        mode: str = "resume",
        box_seal_ack: bool = True,
    ) -> None:
        """Retoma checkpoint: 'resume', 'restart_segment' ou 'discard'."""
        engine = self._engine
        if mode == "discard":
            self._clear_snapshot()
            self._emit_state(engine.state.value)
            return
        if mode not in ("resume", "restart_segment"):
            self.errorOccurred.emit(f"modo de retomada desconhecido: {mode}")
            return
        if engine.state not in (FurnaceState.IDLE, FurnaceState.DONE):
            self.errorOccurred.emit("aborte o ciclo atual antes de retomar um checkpoint")
            return
        if not isinstance(snapshot, dict):
            self.errorOccurred.emit("checkpoint inválido")
            return
        profile_data = snapshot.get("profile")
        if not isinstance(profile_data, dict):
            self.errorOccurred.emit("checkpoint sem perfil válido")
            return
        try:
            profile = Profile.from_dict(profile_data)
        except (ValueError, TypeError) as exc:
            self.errorOccurred.emit(f"perfil do checkpoint inválido: {exc}")
            return
        stored_hash = str(snapshot.get("profile_hash") or "")
        calc_hash = compute_profile_hash(profile)
        if stored_hash and stored_hash != calc_hash:
            self.errorOccurred.emit(
                "profile_hash do checkpoint não confere com o perfil salvo (perfil alterado?)"
            )
            return
        if (
            profile.carburizing is not None
            and profile.carburizing.box_seal_required
            and not box_seal_ack
        ):
            self.errorOccurred.emit("retomada de cementação exige nova confirmação de vedação da caixa")
            return
        reading = self._prepare_backend()
        if reading is None:
            return
        engine.restore_config_from_snapshot(snapshot)
        try:
            engine.restore_from_snapshot(
                snapshot,
                reading.temp_c,
                restart_segment=(mode == "restart_segment"),
                box_seal_ack=box_seal_ack,
            )
        except (RuntimeError, ValueError) as exc:
            self.errorOccurred.emit(str(exc))
            return
        self._box_seal_ack = bool(box_seal_ack)
        try:
            self._sim_clock_s = max(0.0, float(snapshot.get("elapsed_s") or 0.0))
        except (TypeError, ValueError):
            self._sim_clock_s = 0.0
        self._last_audio_key = ""
        self._last_guard_key = ""
        self._last_fault_emitted = ""
        self._last_state_emitted = ""
        self._last_completed_emitted = ""
        self._reset_signals_for_new_cycle()
        self._write_cycle_metadata()
        self._save_snapshot()
        self._emit_state(engine.state.value)

    def _reset_signals_for_new_cycle(self) -> None:
        self._auto_signal_key = ""
        self._auto_signal_mode = "off"
        self._test_signal_key = ""
        self._muted_signal_key = ""
        self._apply_signal(force=True)

    def _write_cycle_metadata(self) -> None:
        self._cycle_meta_open = False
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
            self._cycle_meta_open = True
        except (OSError, ValueError, TypeError):
            pass

    def _finalize_cycle_metadata(
        self, outcome: str, sample: TelemetrySample | None = None
    ) -> None:
        """Encerra o ciclo aberto no sidecar com resultado/estado final e flush do CSV."""
        if not self._cycle_meta_open:
            return
        self._cycle_meta_open = False
        if self._logger is None:
            return
        engine = self._engine
        if sample is not None:
            ts = sample.timestamp_iso
            final_state = sample.state
            elapsed = float(sample.elapsed_s)
            pv = sample.pv_c
            sp = sample.sp_c
            fault_code = sample.fault_code or ""
        else:
            ts = (
                datetime.now(timezone.utc)
                .astimezone()
                .isoformat(timespec="milliseconds")
            )
            final_state = engine.state.value
            elapsed = float(engine.elapsed_s)
            pv = engine.last_pv_c
            sp = engine.last_sp_c
            fault_code = engine.fault_code.value if engine.fault_code is not None else ""
        updates: dict[str, Any] = {
            "finished_at": ts,
            "outcome": str(outcome),
            "final_state": str(final_state),
            "final_elapsed_s": elapsed,
            "final_pv_c": float(pv) if math.isfinite(pv) else None,
            "final_sp_c": float(sp) if math.isfinite(sp) else None,
            "fault_code": fault_code,
        }
        try:
            self._logger.finalize_cycle(updates)
            self._logger.flush(fsync=True)
        except (OSError, ValueError, TypeError, IndexError):
            pass

    def _handle_cycle_boundary(self, sample: TelemetrySample) -> None:
        if not self._cycle_meta_open:
            return
        state = sample.state
        if state == FurnaceState.DONE.value and sample.event == "profile_complete":
            self._finalize_cycle_metadata(self._pending_cycle_outcome or "completed", sample)
        elif state == FurnaceState.FAULT.value and sample.fault_code:
            self._finalize_cycle_metadata("fault", sample)
        elif state == FurnaceState.IDLE.value:
            self._finalize_cycle_metadata(self._pending_cycle_outcome or "aborted", sample)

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
                reading = self._read_reading(backend)
            except Exception as exc:
                reading = SensorReading(temp_c=math.nan, fault="comm")
                comm_error = str(exc)
            self._sim_clock_s += dt_s
            sample = engine.step(reading, dt_s, monotonic_s=self._sim_clock_s)
            try:
                self._apply_output(backend, sample)
            except Exception as exc:
                sample = engine.step(
                    SensorReading(temp_c=math.nan, fault="comm"),
                    0.0,
                    monotonic_s=self._sim_clock_s,
                )
                comm_error = f"falha ao comandar SSR: {exc}"
        else:
            try:
                reading = self._read_reading(backend)
            except BackendError as exc:
                reading = SensorReading(temp_c=math.nan, fault="comm")
                comm_error = str(exc)
            except Exception as exc:
                reading = SensorReading(temp_c=math.nan, fault="comm")
                comm_error = str(exc)
            sample = engine.step(reading, dt_s, monotonic_s=time.monotonic())
            try:
                # Em FAULT o passo acima já devolve duty/heater desligado (fail-safe).
                self._apply_output(backend, sample)
            except Exception as exc:
                # Falha ao comandar o SSR -> registra perda de comunicação e força FAULT.
                sample = engine.step(
                    SensorReading(temp_c=math.nan, fault="comm"),
                    0.0,
                    monotonic_s=time.monotonic(),
                )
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
        self._handle_cycle_boundary(sample)

        self.sampleReady.emit(sample)
        self._update_signal_from_sample(sample)
        self._emit_state(sample.state)

        if sample.fault_code:
            if sample.fault_code != self._last_fault_emitted:
                self._last_fault_emitted = sample.fault_code
                desc = FAULT_DESCRIPTIONS_PT.get(sample.fault_code, sample.fault_code)
                self.faultRaised.emit(sample.fault_code, desc)
        else:
            self._last_fault_emitted = ""

        guard_key = f"{sample.guard_action}:{sample.alarm_codes}"
        if sample.alarm_codes:
            if guard_key != self._last_guard_key:
                self._last_guard_key = guard_key
                self.guardRaised.emit(sample.guard_action, sample.alarm_codes)
            if sample.audio_alert:
                audio_key = f"{sample.guard_action}:{sample.alarm_codes}"
                if audio_key != self._last_audio_key:
                    self._last_audio_key = audio_key
                    self.audioAlert.emit(sample.alarm_codes or sample.guard_action)
        else:
            self._last_guard_key = ""
            self._last_audio_key = ""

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
        try:
            if self._cycle_meta_open:
                self._finalize_cycle_metadata("interrupted")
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
