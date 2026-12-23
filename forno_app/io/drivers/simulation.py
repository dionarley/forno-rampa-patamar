"""Drivers de bancada: forno simulado offline e replay HIL determinístico de CSV."""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

from ...core.safety import SensorReading
from ...core.signaling import OFF_SIGNAL, SignalCommand
from ..simulator import SimulatedFurnace
from .base import (
    DriverCapabilities,
    DriverConfigError,
    DriverError,
    DriverReadOnlyError,
    DriverRole,
    DriverStatus,
    FurnaceDriver,
)
from .profiles import DriverProfile


class SimulatedFurnaceDriver(FurnaceDriver):
    """Forno térmico offline (mesmo modelo de ``SimulatedFurnace``) sob a API de driver."""

    driver_id = "simulated_furnace"
    transport = "simulation"

    def __init__(
        self,
        profile: DriverProfile | None = None,
        *,
        role: str | DriverRole = DriverRole.SUPERVISED_DUTY,
        furnace: SimulatedFurnace | None = None,
        **furnace_kwargs: Any,
    ) -> None:
        super().__init__(role=role, driver_id=profile.profile_id if profile is not None else self.driver_id)
        self.profile = profile
        self.furnace = furnace or SimulatedFurnace(**furnace_kwargs)
        self.duty_pct = 0.0
        self.setpoint_c: float | None = None
        self.last_channels: dict[str, SensorReading] = {}
        self.signal = OFF_SIGNAL
        self.signal_history: list[SignalCommand] = []

    def capabilities(self) -> DriverCapabilities:
        base = DriverCapabilities(
            family="simulation",
            transport="simulation",
            max_channels=2,
            thermocouple_types=("K", "N", "J", "S", "R"),
            thermocouple_type="K",
            range_min_c=-50.0,
            range_max_c=1250.0,
            control_channel="pv_control",
            aux_channels=("pv_aux",),
            supports_duty=True,
            supports_setpoint=True,
            supports_ramp_programs=False,
            supports_alarm_limits=False,
            supports_mode_switch=False,
            supports_signaling=True,
            pid_in_driver=False,
            local_watchdog_timeout_s=None,
            limitations=("modelo térmico offline; não representa o forno real",),
            simulation=True,
        )
        if self.role is DriverRole.FULL_LOOP:
            base.supports_duty = False
            base.pid_in_driver = True
            base.supports_setpoint = True
        elif self.role is DriverRole.READ_ONLY_MONITOR:
            base.supports_duty = False
            base.supports_setpoint = False
        if self.profile is not None:
            prof_caps = self.profile.capabilities(role=self.role.value)
            if prof_caps.limitations:
                base.limitations = prof_caps.limitations
            if self.profile.register_map_version:
                base.extra["register_map_version"] = self.profile.register_map_version
        return base

    @property
    def connected(self) -> bool:
        return self._connected

    def connect(self) -> None:
        self._connected = True
        self._last_error = ""
        if self.role is DriverRole.SUPERVISED_DUTY:
            self.duty_pct = 0.0
        self.signal = OFF_SIGNAL

    def disconnect(self) -> None:
        # Fail-safe: zera a potência ao desconectar.
        self.duty_pct = 0.0
        self.signal = OFF_SIGNAL
        self._connected = False

    def advance(self, dt_s: float) -> None:
        if not self._connected:
            return
        if not math.isfinite(dt_s) or dt_s <= 0.0:
            return
        self.furnace.step_power_fraction(float(dt_s), self.duty_pct / 100.0)

    def read_channels(self) -> dict[str, SensorReading]:
        if not self._connected:
            raise DriverError(f"{self.driver_id}: simulador não está aberto")
        control = self.furnace.read_sensor()
        if self.furnace.order == 2:
            aux_temp = self.furnace.t1_c
        else:
            aux_temp = self.furnace.true_temp_c
        aux = SensorReading(temp_c=float(aux_temp), fault=None)
        self.last_channels = {"pv_control": control, "pv_aux": aux}
        return dict(self.last_channels)

    def read_temperature(self) -> SensorReading:
        return self.read_channels()["pv_control"]

    def set_output(self, duty_pct: float) -> None:
        duty = self._apply_duty_guard(duty_pct)
        self.duty_pct = float(duty)

    def write_signaling(self, command: SignalCommand | None = None) -> None:
        if not self._connected:
            raise DriverError(f"{self.driver_id}: simulador não está aberto")
        if self.role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(
                f"{self.driver_id}: READ_ONLY_MONITOR não permite comandar sinalizadores"
            )
        cmd = command or OFF_SIGNAL
        if not isinstance(cmd, SignalCommand):
            raise ValueError("comando de sinalização inválido")
        self.signal = cmd
        self.signal_history.append(cmd)

    def set_setpoint(self, sp_c: float) -> None:
        if self.role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(f"{self.driver_id}: READ_ONLY_MONITOR não permite setpoint")
        value = float(sp_c)
        if not math.isfinite(value):
            raise ValueError("setpoint não finito")
        self.setpoint_c = value

    def read_status(self) -> DriverStatus:
        return DriverStatus(
            connected=self._connected,
            driver_id=self.driver_id,
            role=self.role.value,
            transport="simulation",
            register_map_version=self.profile.register_map_version if self.profile is not None else "",
            device_id="simulated-furnace",
            firmware_version="sim-1.0",
            comm_ok=self._connected,
            crc_errors=self._crc_errors,
            framing_errors=self._framing_errors,
            timeout_errors=self._timeout_errors,
            retry_count=self._retry_count,
            last_error=self._last_error,
        )


class HilReplayDriver(FurnaceDriver):
    """Replay determinístico de uma bancada registrada em CSV (HIL offline).

    O CSV é lido uma única vez em ``connect()`` (ou ``load()``) e o cursor avança
    por ``advance(dt_s)`` multiplicado por ``speed``. Os valores de PV vêm das
    colunas ``pv_c`` (controle) e opcionalmente ``pv_aux_c`` (carga/auxiliar).
    Comandos de saída são aceitos e registrados em ``last_commanded_duty_pct``.
    """

    driver_id = "hil_replay"
    transport = "replay"

    def __init__(
        self,
        profile: DriverProfile | None = None,
        *,
        role: str | DriverRole | None = None,
        csv_path: str | Path | None = None,
        speed: float | None = None,
        loop: bool | None = None,
    ) -> None:
        default_role = (
            profile.default_role
            if profile is not None
            else (role or DriverRole.SUPERVISED_DUTY.value)
        )
        super().__init__(role=role or default_role, driver_id=profile.profile_id if profile is not None else self.driver_id)
        self.profile = profile
        replay_conf = dict(profile.raw.get("replay") or {}) if profile is not None else {}
        raw_path = csv_path if csv_path is not None else replay_conf.get("csv_path")
        self.csv_path: Path | None = None
        if raw_path:
            p = Path(str(raw_path))
            if not p.is_absolute() and profile is not None:
                p = (profile.path.parent / p).resolve()
            self.csv_path = p
        sp = speed if speed is not None else replay_conf.get("speed", 1.0)
        self.speed = float(sp)
        if not math.isfinite(self.speed) or self.speed <= 0.0:
            raise DriverConfigError("replay: speed deve ser um número positivo")
        self.loop = bool(loop if loop is not None else replay_conf.get("loop", False))
        self._columns = dict(replay_conf.get("columns") or {})
        self.rows: list[dict[str, Any]] = []
        self._cursor_s = 0.0
        self._start_s = 0.0
        self._duration_s = 0.0
        self._row_index = 0
        self.duty_pct = 0.0
        self.last_commanded_duty_pct: float | None = None
        self.ended = False

    def capabilities(self) -> DriverCapabilities:
        base = DriverCapabilities(
            family="simulation",
            transport="replay",
            max_channels=2,
            thermocouple_types=("K", "N", "J", "S", "R"),
            thermocouple_type="K",
            range_min_c=-50.0,
            range_max_c=1250.0,
            control_channel="pv_control",
            aux_channels=("pv_aux",),
            supports_duty=True,
            supports_setpoint=False,
            supports_ramp_programs=False,
            supports_alarm_limits=False,
            supports_mode_switch=False,
            pid_in_driver=False,
            limitations=("replay determinístico de CSV; saída apenas registrada (não realimenta o forno)",),
            simulation=True,
        )
        if self.role is DriverRole.FULL_LOOP:
            base.supports_duty = False
            base.pid_in_driver = True
        elif self.role is DriverRole.READ_ONLY_MONITOR:
            base.supports_duty = False
            base.supports_setpoint = False
        if self.profile is not None:
            prof_caps = self.profile.capabilities(role=self.role.value)
            base.max_channels = max(1, prof_caps.max_channels)
            base.control_channel = prof_caps.control_channel
            base.aux_channels = prof_caps.aux_channels
            base.thermocouple_type = prof_caps.thermocouple_type
            base.thermocouple_types = prof_caps.thermocouple_types
            if prof_caps.limitations:
                base.limitations = prof_caps.limitations
            if self.profile.register_map_version:
                base.extra["register_map_version"] = self.profile.register_map_version
        return base

    @property
    def connected(self) -> bool:
        return self._connected

    def load(self) -> None:
        if self.csv_path is None:
            raise DriverConfigError("replay: perfil sem caminho de CSV ('replay.csv_path')")
        if not self.csv_path.is_file():
            raise DriverConfigError(f"replay: CSV não encontrado: {self.csv_path}")
        pv_col = str(self._columns.get("pv_c") or "pv_c")
        aux_col_raw = self._columns.get("pv_aux_c", "pv_aux_c")
        aux_col = str(aux_col_raw) if aux_col_raw else None
        elapsed_col = str(self._columns.get("elapsed_s") or "elapsed_s")
        state_col = str(self._columns.get("state") or "state")
        fault_col = str(self._columns.get("fault_code") or "fault_code")
        rows: list[dict[str, Any]] = []
        with open(self.csv_path, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None or pv_col not in reader.fieldnames:
                raise DriverConfigError(
                    f"replay: CSV sem coluna obrigatória {pv_col!r} (colunas: {reader.fieldnames})"
                )
            if elapsed_col not in reader.fieldnames:
                raise DriverConfigError(f"replay: CSV sem coluna obrigatória {elapsed_col!r}")
            has_aux = bool(aux_col and aux_col in reader.fieldnames)
            for line_no, raw in enumerate(reader, start=2):
                try:
                    elapsed = float(raw[elapsed_col])  # type: ignore[arg-type]
                    pv = float(raw[pv_col])  # type: ignore[arg-type]
                except (TypeError, ValueError) as exc:
                    raise DriverConfigError(
                        f"replay: linha {line_no} inválida no CSV {self.csv_path.name}: {exc}"
                    ) from exc
                if not math.isfinite(elapsed) or not math.isfinite(pv):
                    continue
                entry: dict[str, Any] = {
                    "elapsed_s": elapsed,
                    "pv_c": pv,
                    "state": str(raw.get(state_col) or ""),
                    "fault_code": str(raw.get(fault_col) or "").strip(),
                }
                if has_aux:
                    try:
                        aux_val = float(raw[aux_col])  # type: ignore[index,arg-type]
                    except (TypeError, ValueError):
                        aux_val = math.nan
                    entry["pv_aux_c"] = aux_val if math.isfinite(aux_val) else None
                rows.append(entry)
        if not rows:
            raise DriverConfigError(f"replay: CSV vazio ou sem linhas válidas: {self.csv_path}")
        rows.sort(key=lambda r: r["elapsed_s"])
        self.rows = rows
        self._start_s = rows[0]["elapsed_s"]
        self._duration_s = max(0.0, rows[-1]["elapsed_s"] - self._start_s)
        self._cursor_s = self._start_s
        self._row_index = 0
        self.ended = False
        self._has_aux = has_aux

    def connect(self) -> None:
        if not self.rows:
            self.load()
        self._connected = True
        self._last_error = ""

    def disconnect(self) -> None:
        self.duty_pct = 0.0
        self._connected = False

    def advance(self, dt_s: float) -> None:
        if not self._connected or not math.isfinite(dt_s) or dt_s <= 0.0:
            return
        cursor = self._cursor_s + float(dt_s) * self.speed
        end = self._start_s + self._duration_s
        if cursor > end:
            if self.loop and self._duration_s > 0.0:
                cursor = self._start_s + ((cursor - self._start_s) % self._duration_s)
                self.ended = False
            else:
                cursor = end
                self.ended = True
        self._cursor_s = cursor
        # Avança o índice de forma monotônica (O(1) amortizado no uso típico).
        idx = self._row_index
        rows = self.rows
        while idx + 1 < len(rows) and rows[idx + 1]["elapsed_s"] <= cursor + 1e-9:
            idx += 1
        if self.loop and cursor < rows[idx]["elapsed_s"]:
            idx = 0
        self._row_index = idx

    def _current_row(self) -> dict[str, Any]:
        if not self.rows:
            raise DriverError(f"{self.driver_id}: replay sem dados carregados")
        return self.rows[self._row_index]

    def read_channels(self) -> dict[str, SensorReading]:
        if not self._connected:
            raise DriverError(f"{self.driver_id}: replay não está aberto")
        row = self._current_row()
        fault = self._map_fault(row.get("fault_code") or "")
        caps = self.capabilities()
        out: dict[str, SensorReading] = {}
        if fault is not None:
            out[caps.control_channel] = SensorReading(temp_c=math.nan, fault=fault)
        else:
            out[caps.control_channel] = SensorReading(temp_c=float(row["pv_c"]), fault=None)
        if caps.aux_channels:
            aux = row.get("pv_aux_c")
            if aux is not None:
                out[caps.aux_channels[0]] = SensorReading(temp_c=float(aux), fault=fault)
        return out

    @staticmethod
    def _map_fault(code: str) -> str | None:
        text = str(code or "").strip().upper()
        if not text:
            return None
        if "OPEN" in text:
            return "open"
        if "SHORT" in text:
            return "short"
        if "COMM" in text:
            return "comm"
        if "RANGE" in text:
            return "range"
        return None

    def read_temperature(self) -> SensorReading:
        caps = self.capabilities()
        return self.read_channels()[caps.control_channel]

    def set_output(self, duty_pct: float) -> None:
        duty = self._apply_duty_guard(duty_pct)
        self.duty_pct = float(duty)
        self.last_commanded_duty_pct = float(duty)

    def read_status(self) -> DriverStatus:
        return DriverStatus(
            connected=self._connected,
            driver_id=self.driver_id,
            role=self.role.value,
            transport="replay",
            register_map_version=self.profile.register_map_version if self.profile is not None else "",
            device_id=f"replay:{self.csv_path.name if self.csv_path is not None else ''}",
            firmware_version="hil-replay-1",
            comm_ok=self._connected,
            crc_errors=self._crc_errors,
            framing_errors=self._framing_errors,
            timeout_errors=self._timeout_errors,
            retry_count=self._retry_count,
            last_error=self._last_error,
        )

    def config_fingerprint(self) -> dict[str, Any]:
        data = super().config_fingerprint()
        data.update(
            {
                "csv_path": str(self.csv_path) if self.csv_path is not None else None,
                "speed": self.speed,
                "loop": self.loop,
            }
        )
        return data
