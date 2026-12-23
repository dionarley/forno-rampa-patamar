"""Interface comum dos drivers de hardware do forno (``io/drivers``).

O núcleo (``forno_app.core``) continua independente de hardware: os drivers
traduzem protocolos (Modbus-RTU/TCP, JSON serial/TCP, replay HIL etc.) para
leituras de canais e comandos de saída, com papéis bem definidos:

- ``FULL_LOOP``: o controlador/MCU executa o PID e a rampa; o Qt supervisiona,
  registra e envia setpoints.
- ``SUPERVISED_DUTY``: o Qt calcula SP/rampa e duty; o MCU/controlador aplica o
  duty e possui watchdog local que zera o SSR se o heartbeat expirar.
- ``READ_ONLY_MONITOR``: somente leitura de canais/alarmes para auditoria.
"""

from __future__ import annotations

import hashlib
import json
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ...core.safety import SensorReading
from ...core.signaling import OFF_SIGNAL, SignalCommand
from ..backend import BackendError


class DriverError(BackendError):
    """Erro base de driver (mantém compatibilidade com ``BackendError``)."""


class DriverConfigError(DriverError):
    pass


class DriverTimeoutError(DriverError):
    pass


class DriverProtocolError(DriverError):
    pass


class DriverChannelError(DriverError):
    pass


class DriverWriteBlockedError(DriverError):
    pass


class DriverReadOnlyError(DriverWriteBlockedError):
    pass


class DriverConfirmationRequired(DriverWriteBlockedError):
    pass


class DriverWriteThrottled(DriverError):
    pass


class DriverRole(str, Enum):
    FULL_LOOP = "FULL_LOOP"
    SUPERVISED_DUTY = "SUPERVISED_DUTY"
    READ_ONLY_MONITOR = "READ_ONLY_MONITOR"


ROLE_LABELS_PT: dict[str, str] = {
    DriverRole.FULL_LOOP.value: "FULL_LOOP — controlador executa PID/rampa",
    DriverRole.SUPERVISED_DUTY.value: "SUPERVISED_DUTY — Qt envia duty; watchdog local",
    DriverRole.READ_ONLY_MONITOR.value: "READ_ONLY_MONITOR — somente leitura/auditoria",
}

# Limites físicos aproximados dos termopares usuais (faixa de uso típica).
THERMOCOUPLE_LIMITS_C: dict[str, tuple[float, float]] = {
    "K": (-200.0, 1372.0),
    "S": (0.0, 1768.0),
    "R": (0.0, 1768.0),
    "N": (-200.0, 1300.0),
    "J": (-200.0, 1200.0),
}


@dataclass
class DriverCapabilities:
    family: str = ""
    transport: str = ""
    max_channels: int = 1
    thermocouple_types: tuple[str, ...] = ("K",)
    thermocouple_type: str = "K"
    range_min_c: float = -50.0
    range_max_c: float = 1250.0
    control_channel: str = "pv_control"
    aux_channels: tuple[str, ...] = ()
    supports_duty: bool = True
    supports_setpoint: bool = True
    supports_ramp_programs: bool = False
    supports_alarm_limits: bool = False
    supports_mode_switch: bool = False
    supports_signaling: bool = False
    pid_in_driver: bool = False
    local_watchdog_timeout_s: float | None = None
    max_payload_bytes: int | None = None
    write_rate_limit_hz: float | None = None
    limitations: tuple[str, ...] = ()
    simulation: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "family": self.family,
            "transport": self.transport,
            "max_channels": int(self.max_channels),
            "thermocouple_types": list(self.thermocouple_types),
            "thermocouple_type": self.thermocouple_type,
            "range_min_c": float(self.range_min_c),
            "range_max_c": float(self.range_max_c),
            "control_channel": self.control_channel,
            "aux_channels": list(self.aux_channels),
            "supports_duty": bool(self.supports_duty),
            "supports_setpoint": bool(self.supports_setpoint),
            "supports_ramp_programs": bool(self.supports_ramp_programs),
            "supports_alarm_limits": bool(self.supports_alarm_limits),
            "supports_mode_switch": bool(self.supports_mode_switch),
            "supports_signaling": bool(self.supports_signaling),
            "pid_in_driver": bool(self.pid_in_driver),
            "local_watchdog_timeout_s": self.local_watchdog_timeout_s,
            "max_payload_bytes": self.max_payload_bytes,
            "write_rate_limit_hz": self.write_rate_limit_hz,
            "limitations": list(self.limitations),
            "simulation": bool(self.simulation),
            "extra": dict(self.extra),
        }


@dataclass
class DriverStatus:
    connected: bool = False
    driver_id: str = ""
    role: str = ""
    transport: str = ""
    register_map_version: str = ""
    device_id: str = ""
    firmware_version: str = ""
    comm_ok: bool = False
    fault_code: str = ""
    fault_description: str = ""
    crc_errors: int = 0
    framing_errors: int = 0
    timeout_errors: int = 0
    retry_count: int = 0
    writes_throttled: int = 0
    watchdog_expired: bool = False
    last_error: str = ""
    extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "driver_id": self.driver_id,
            "role": self.role,
            "transport": self.transport,
            "register_map_version": self.register_map_version,
            "device_id": self.device_id,
            "firmware_version": self.firmware_version,
            "comm_ok": self.comm_ok,
            "fault_code": self.fault_code,
            "fault_description": self.fault_description,
            "crc_errors": self.crc_errors,
            "framing_errors": self.framing_errors,
            "timeout_errors": self.timeout_errors,
            "retry_count": self.retry_count,
            "writes_throttled": self.writes_throttled,
            "watchdog_expired": self.watchdog_expired,
            "last_error": self.last_error,
            "extras": dict(self.extras),
        }


def validate_thermocouple_reading(
    reading: SensorReading,
    *,
    thermocouple_type: str = "K",
    range_min_c: float | None = None,
    range_max_c: float | None = None,
    channel: str = "pv_control",
) -> None:
    """Valida tipo de termopar, falha de sensor e faixa antes de iniciar o ciclo."""
    tc = str(thermocouple_type or "K").upper()
    if tc not in THERMOCOUPLE_LIMITS_C:
        raise DriverChannelError(
            f"tipo de termopar {thermocouple_type!r} não suportado (use {', '.join(THERMOCOUPLE_LIMITS_C)})"
        )
    tc_lo, tc_hi = THERMOCOUPLE_LIMITS_C[tc]
    lo = tc_lo if range_min_c is None else float(range_min_c)
    hi = tc_hi if range_max_c is None else float(range_max_c)
    if lo < tc_lo - 1e-9 or hi > tc_hi + 1e-9:
        raise DriverChannelError(
            f"faixa do driver [{lo:g}, {hi:g}] °C excede o limite do termopar {tc} "
            f"[{tc_lo:g}, {tc_hi:g}] °C"
        )
    if reading.fault:
        raise DriverChannelError(f"canal {channel}: falha de sensor ({reading.fault})")
    if not math.isfinite(float(reading.temp_c)):
        raise DriverChannelError(f"canal {channel}: leitura não finita")
    value = float(reading.temp_c)
    if value < lo or value > hi:
        raise DriverChannelError(
            f"canal {channel}: {value:.1f} °C fora da faixa [{lo:g}, {hi:g}] °C"
        )


class FurnaceDriver(ABC):
    """Contrato padronizado de todos os drivers de hardware/controladores."""

    driver_id: str = "abstrato"
    transport: str = "abstrato"

    def __init__(self, *, role: str | DriverRole = DriverRole.SUPERVISED_DUTY, driver_id: str | None = None) -> None:
        role_value = role.value if isinstance(role, DriverRole) else str(role)
        if role_value not in ROLE_LABELS_PT:
            raise DriverConfigError(f"papel (role) inválido: {role!r}")
        self.role = DriverRole(role_value)
        if driver_id:
            self.driver_id = str(driver_id)
        self._connected = False
        self._crc_errors = 0
        self._framing_errors = 0
        self._timeout_errors = 0
        self._retry_count = 0
        self._writes_throttled = 0
        self._last_error = ""

    # ---- API obrigatória -----------------------------------------------------
    @abstractmethod
    def connect(self) -> None: ...

    @abstractmethod
    def disconnect(self) -> None: ...

    @abstractmethod
    def read_channels(self) -> dict[str, SensorReading]: ...

    @abstractmethod
    def set_output(self, duty_pct: float) -> None: ...

    @abstractmethod
    def read_status(self) -> DriverStatus: ...

    @abstractmethod
    def capabilities(self) -> DriverCapabilities: ...

    # ---- API opcional/comum --------------------------------------------------
    @property
    def connected(self) -> bool:
        return bool(self._connected)

    def set_setpoint(self, sp_c: float) -> None:
        raise DriverWriteBlockedError(f"{self.driver_id}: escrita de setpoint não suportada")

    def set_mode(self, mode: str, *, confirm: bool = False) -> None:
        raise DriverWriteBlockedError(f"{self.driver_id}: troca AUTO/MANUAL não suportada neste perfil")

    def set_alarm_limits(
        self,
        *,
        high: float | None = None,
        low: float | None = None,
        confirm: bool = False,
    ) -> None:
        raise DriverWriteBlockedError(f"{self.driver_id}: limites de alarme não suportados neste perfil")

    def heartbeat(self) -> None:
        """Heartbeat opcional (watchdog local de MCU em SUPERVISED_DUTY)."""
        return None

    def write_signaling(self, command: SignalCommand | None = None) -> None:
        """Comanda buzzer/baliza físicos (opcional; requer ``supports_signaling``).

        O padrão é recusar a escrita para que um hardware sem saída de
        sinalização nunca seja comandado silenciosamente como se tivesse sido.
        """
        raise DriverWriteBlockedError(
            f"{self.driver_id}: perfil não possui saída de sinalização física (buzzer/baliza)"
        )

    def advance(self, dt_s: float) -> None:
        """Avança relógio interno de drivers simulados/replay (no-op em hardware)."""
        return None

    def validate_channels(
        self,
        channels: dict[str, SensorReading] | None = None,
        *,
        thermocouple_type: str | None = None,
    ) -> None:
        """Valida termopar/faixa dos canais antes de iniciar um ciclo."""
        caps = self.capabilities()
        data = self.read_channels() if channels is None else channels
        channel_name = caps.control_channel
        if channel_name not in data:
            raise DriverChannelError(f"canal de controle {channel_name!r} ausente na leitura")
        required = [channel_name] + list(caps.aux_channels)
        for name in required:
            if name not in data:
                raise DriverChannelError(f"canal {name!r} ausente na leitura do driver")
            validate_thermocouple_reading(
                data[name],
                thermocouple_type=thermocouple_type or caps.thermocouple_type,
                range_min_c=caps.range_min_c,
                range_max_c=caps.range_max_c,
                channel=name,
            )

    def test_communication(self) -> dict[str, Any]:
        """Lê canais e status (PV/versão/ID) e retorna um resumo para a UI."""
        channels = self.read_channels()
        status = self.read_status()
        caps = self.capabilities()
        reading = channels.get(caps.control_channel, SensorReading())
        return {
            "ok": bool(status.comm_ok and not reading.fault and math.isfinite(reading.temp_c)),
            "pv_c": None if not math.isfinite(reading.temp_c) else float(reading.temp_c),
            "fault": reading.fault,
            "device_id": status.device_id or str(getattr(self, "slave_id", "")),
            "firmware_version": status.firmware_version,
            "channels": {k: {"temp_c": v.temp_c, "fault": v.fault} for k, v in channels.items()},
            "status": status.to_dict(),
            "capabilities": caps.to_dict(),
        }

    # ---- sessão/reprodutibilidade -------------------------------------------
    def config_fingerprint(self) -> dict[str, Any]:
        return {
            "driver_id": self.driver_id,
            "transport": self.transport,
            "role": self.role.value,
            "slave_id": getattr(self, "slave_id", None),
            "baudrate": getattr(self, "baudrate", None),
            "parity": getattr(self, "parity", None),
            "timeout_s": getattr(self, "timeout_s", None),
            "retries": getattr(self, "retries", None),
        }

    def config_hash(self) -> str:
        payload = json.dumps(self.config_fingerprint(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def session_record(self) -> dict[str, Any]:
        status = self.read_status() if self.connected else DriverStatus()
        return {
            "driver_id": self.driver_id,
            "transport": self.transport,
            "register_map_version": status.register_map_version,
            "role": self.role.value,
            "config_hash": self.config_hash(),
            "device_id": status.device_id,
            "firmware_version": status.firmware_version,
        }

    def _apply_duty_guard(self, duty_pct: float) -> float:
        try:
            duty = float(duty_pct)
        except (TypeError, ValueError) as exc:
            raise ValueError("duty_pct deve ser numérico") from exc
        if not math.isfinite(duty) or not (0.0 <= duty <= 100.0):
            raise ValueError("duty_pct deve estar entre 0 e 100 %")
        role = self.role
        if role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(f"{self.driver_id}: READ_ONLY_MONITOR não permite escrita de saída")
        if role is DriverRole.FULL_LOOP:
            raise DriverWriteBlockedError(
                f"{self.driver_id}: FULL_LOOP executa o PID no controlador; escrita de duty bloqueada"
            )
        caps = self.capabilities()
        if not caps.supports_duty:
            raise DriverWriteBlockedError(f"{self.driver_id}: perfil não suporta comando de duty")
        return duty
