"""Adaptador entre ``FurnaceDriver`` e o contrato legado ``HardwareBackend``.

O worker/UI continuam falando com um ``HardwareBackend`` (``open``, ``close``,
``read_temperature``, ``write_heater``/``write_duty``, ``tick``), enquanto a
camada ``io/drivers`` padroniza os protocolos (Modbus, JSON serial/TCP,
simulação e replay). Erros de driver são convertidos em ``BackendError`` para
que o worker entre em ``FAULT`` por perda de comunicação (fail-safe).
"""

from __future__ import annotations

import math
from typing import Any

from ...core.safety import SensorReading
from ...core.signaling import SignalCommand
from ..backend import BackendError, HardwareBackend
from .base import DriverError, DriverRole, FurnaceDriver


class DriverBackend(HardwareBackend):
    """Expõe um :class:`FurnaceDriver` como backend de E/S do controlador."""

    def __init__(self, driver: FurnaceDriver) -> None:
        self.driver = driver
        self._connected = False

    # ---- metadados -----------------------------------------------------------
    @property
    def name(self) -> str:  # type: ignore[override]
        return f"{self.driver.driver_id} ({self.driver.transport})"

    @property
    def driver_id(self) -> str:
        return self.driver.driver_id

    @property
    def full_loop(self) -> bool:
        return self.driver.role is DriverRole.FULL_LOOP

    @property
    def is_simulated(self) -> bool:
        caps = self.driver.capabilities()
        return bool(caps.simulation or self.driver.transport in ("simulation", "replay", "simulado"))

    @property
    def supports_average_duty(self) -> bool:
        caps = self.driver.capabilities()
        return bool(caps.supports_duty and self.driver.role is DriverRole.SUPERVISED_DUTY)

    @property
    def furnace(self) -> Any:
        """Acesso ao forno simulado quando o driver é ``SimulatedFurnaceDriver``."""
        return getattr(self.driver, "furnace", None)

    @property
    def connected(self) -> bool:
        return bool(self._connected and self.driver.connected)

    @property
    def supports_signaling(self) -> bool:
        return bool(self.driver.capabilities().supports_signaling)

    # ---- ciclo de vida -------------------------------------------------------
    def open(self) -> None:
        try:
            self.driver.connect()
        except DriverError as exc:
            raise BackendError(str(exc)) from exc
        self._connected = bool(self.driver.connected)

    def close(self) -> None:
        try:
            self.driver.disconnect()
        except Exception:
            pass
        self._connected = False

    # ---- leitura -------------------------------------------------------------
    def read_channels(self) -> dict[str, SensorReading]:
        try:
            return self.driver.read_channels()
        except DriverError as exc:
            raise BackendError(str(exc)) from exc

    def read_temperature(self) -> SensorReading:
        caps = self.driver.capabilities()
        channels = self.read_channels()
        reading = channels.get(caps.control_channel)
        if reading is None:
            raise BackendError(f"{self.driver.driver_id}: canal de controle {caps.control_channel!r} ausente")
        return reading

    def capabilities(self) -> Any:
        return self.driver.capabilities()

    def read_status(self) -> Any:
        try:
            return self.driver.read_status()
        except DriverError as exc:
            raise BackendError(str(exc)) from exc

    # ---- escrita -------------------------------------------------------------
    def write_heater(self, on: bool) -> None:
        caps = self.driver.capabilities()
        if self.driver.role is DriverRole.FULL_LOOP:
            # Em FULL_LOOP o PID está no controlador: o worker envia o SP por
            # write_setpoint(); aqui apenas mantemos o heartbeat vivo.
            try:
                self.driver.heartbeat()
            except DriverError as exc:
                raise BackendError(str(exc)) from exc
            return
        if not caps.supports_duty:
            raise BackendError(f"{self.driver.driver_id}: perfil não suporta comando de saída")
        try:
            self.driver.set_output(100.0 if on else 0.0)
        except DriverError as exc:
            raise BackendError(str(exc)) from exc

    def write_duty(self, duty_pct: float) -> None:
        caps = self.driver.capabilities()
        if self.driver.role is DriverRole.FULL_LOOP:
            try:
                self.driver.heartbeat()
            except DriverError as exc:
                raise BackendError(str(exc)) from exc
            return
        if not caps.supports_duty:
            raise BackendError(f"{self.driver.driver_id}: perfil não suporta comando de duty")
        try:
            self.driver.set_output(float(duty_pct))
        except DriverError as exc:
            raise BackendError(str(exc)) from exc

    def write_setpoint(self, sp_c: float) -> None:
        if not math.isfinite(float(sp_c)):
            return
        try:
            self.driver.set_setpoint(float(sp_c))
        except DriverError as exc:
            raise BackendError(str(exc)) from exc

    def write_signaling(self, command: SignalCommand) -> None:
        if not self.supports_signaling:
            raise BackendError(
                f"{self.driver.driver_id}: hardware sem saída de sinalização física configurada"
            )
        try:
            self.driver.write_signaling(command)
        except DriverError as exc:
            raise BackendError(str(exc)) from exc

    def tick(self, dt_s: float) -> None:
        self.driver.advance(float(dt_s))

    # ---- validação/sessão ----------------------------------------------------
    def validate_channels(self) -> None:
        try:
            self.driver.validate_channels()
        except DriverError as exc:
            raise BackendError(str(exc)) from exc

    def test_communication(self) -> dict[str, Any]:
        try:
            return self.driver.test_communication()
        except DriverError as exc:
            raise BackendError(str(exc)) from exc

    def session_record(self) -> dict[str, Any]:
        record = self.driver.session_record()
        record.setdefault("driver_id", self.driver.driver_id)
        record.setdefault("transport", self.driver.transport)
        record.setdefault("role", self.driver.role.value)
        return record
