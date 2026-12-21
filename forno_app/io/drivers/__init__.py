"""Camada de drivers de hardware do forno (``io/drivers``).

Padroniza microcontroladores, controladoras PID dedicadas, simulação e replay
HIL sob :class:`FurnaceDriver`. Os perfis declarativos ficam em
``forno_app/io/profiles/*.json``.
"""

from __future__ import annotations

from typing import Any

from .adapter import DriverBackend
from .base import (
    ROLE_LABELS_PT,
    THERMOCOUPLE_LIMITS_C,
    DriverCapabilities,
    DriverChannelError,
    DriverConfigError,
    DriverConfirmationRequired,
    DriverError,
    DriverProtocolError,
    DriverReadOnlyError,
    DriverRole,
    DriverStatus,
    DriverTimeoutError,
    DriverWriteBlockedError,
    DriverWriteThrottled,
    FurnaceDriver,
    validate_thermocouple_reading,
)
from .mcu import McuDriver
from .modbus_rtu import ModbusRTUDriver, decode_registers, encode_value, modbus_crc16, register_count, with_crc
from .modbus_tcp import ModbusTCPDriver, TcpSocketTransport
from .profiles import (
    PROFILES_DIR,
    SUPPORTED_DRIVERS,
    SUPPORTED_FAMILIES,
    DriverProfile,
    get_profile,
    load_profile_file,
    load_profiles,
    profiles_by_family,
    validate_profile,
)
from .simulation import HilReplayDriver, SimulatedFurnaceDriver
from .transports import (
    PARITY_MAP_PT,
    PortGuard,
    PortRegistry,
    PyserialTransport,
    TcpLineTransport,
    Transport,
    WriteRateLimiter,
)

FAMILY_LABELS_PT: dict[str, str] = {
    "simulation": "Simulação / bancada",
    "mcu": "Microcontrolador (MCU)",
    "pid_controller": "Controladora PID dedicada",
}


def create_driver(
    profile: DriverProfile | str,
    *,
    role: str | DriverRole | None = None,
    port: str | None = None,
    baudrate: int | None = None,
    parity: str | None = None,
    stopbits: float | None = None,
    bytesize: int | None = None,
    slave_id: int | None = None,
    host: str | None = None,
    tcp_port: int | None = None,
    timeout_s: float | None = None,
    retries: int | None = None,
    transport_factory: Any | None = None,
    clock_fn: Any | None = None,
    sleep_fn: Any | None = None,
    **kwargs: Any,
) -> FurnaceDriver:
    """Cria o driver concreto a partir de um perfil declarativo."""
    prof = get_profile(profile) if isinstance(profile, str) else profile
    common: dict[str, Any] = {
        "role": role,
        "port": port,
        "baudrate": baudrate,
        "parity": parity,
        "stopbits": stopbits,
        "bytesize": bytesize,
        "slave_id": slave_id,
        "timeout_s": timeout_s,
        "retries": retries,
    }
    if transport_factory is not None:
        common["transport_factory"] = transport_factory
    if clock_fn is not None:
        common["clock_fn"] = clock_fn
    if sleep_fn is not None:
        common["sleep_fn"] = sleep_fn
    if prof.driver == "modbus_rtu":
        return ModbusRTUDriver(prof, **common, **kwargs)
    if prof.driver == "modbus_tcp":
        return ModbusTCPDriver(prof, host=host, tcp_port=tcp_port, **common, **kwargs)
    if prof.driver in ("serial_json", "tcp_json"):
        return McuDriver(prof, role=role, port=port, baudrate=baudrate, parity=parity,
                         stopbits=stopbits, bytesize=bytesize, host=host, tcp_port=tcp_port,
                         timeout_s=timeout_s, retries=retries,
                         **({"transport_factory": transport_factory} if transport_factory is not None else {}),
                         **({"clock_fn": clock_fn} if clock_fn is not None else {}),
                         **({"sleep_fn": sleep_fn} if sleep_fn is not None else {}),
                         **kwargs)
    if prof.driver == "simulated_furnace":
        return SimulatedFurnaceDriver(prof, role=role or prof.default_role, **kwargs)
    if prof.driver == "hil_replay":
        return HilReplayDriver(prof, role=role, **kwargs)
    raise DriverConfigError(f"driver não suportado na fábrica: {prof.driver!r}")


__all__ = [
    "ROLE_LABELS_PT",
    "FAMILY_LABELS_PT",
    "PROFILES_DIR",
    "SUPPORTED_DRIVERS",
    "SUPPORTED_FAMILIES",
    "THERMOCOUPLE_LIMITS_C",
    "PARITY_MAP_PT",
    "DriverBackend",
    "DriverCapabilities",
    "DriverProfile",
    "DriverStatus",
    "DriverRole",
    "DriverError",
    "DriverConfigError",
    "DriverTimeoutError",
    "DriverProtocolError",
    "DriverChannelError",
    "DriverWriteBlockedError",
    "DriverConfirmationRequired",
    "DriverReadOnlyError",
    "DriverWriteThrottled",
    "FurnaceDriver",
    "McuDriver",
    "ModbusRTUDriver",
    "ModbusTCPDriver",
    "SimulatedFurnaceDriver",
    "HilReplayDriver",
    "TcpSocketTransport",
    "TcpLineTransport",
    "PyserialTransport",
    "Transport",
    "PortGuard",
    "PortRegistry",
    "WriteRateLimiter",
    "create_driver",
    "decode_registers",
    "encode_value",
    "get_profile",
    "load_profile_file",
    "load_profiles",
    "modbus_crc16",
    "profiles_by_family",
    "register_count",
    "validate_profile",
    "validate_thermocouple_reading",
    "with_crc",
]
