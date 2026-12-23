"""Driver Modbus-RTU configurável por mapa declarativo JSON.

Suporta funções 0x03/0x04 (leitura), 0x06 (escrita de registro único) e
0x10 (escrita múltipla), tipos int16/uint16/int32/uint32, escala/offset,
ordem de bytes/palavras, retries com backoff exponencial, fila única por porta
e limite de taxa de escrita (EEPROM).
"""

from __future__ import annotations

import math
import struct
import time
from contextlib import nullcontext
from typing import Any, Callable

from ...core.safety import SensorReading
from ...core.signaling import OFF_SIGNAL, SignalCommand
from .base import (
    DriverCapabilities,
    DriverConfigError,
    DriverConfirmationRequired,
    DriverError,
    DriverProtocolError,
    DriverReadOnlyError,
    DriverRole,
    DriverStatus,
    DriverTimeoutError,
    DriverWriteBlockedError,
    FurnaceDriver,
)
from .profiles import DriverProfile
from .transports import PARITY_MAP_PT, PortRegistry, Transport, WriteRateLimiter


def modbus_crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


def with_crc(payload: bytes) -> bytes:
    return payload + struct.pack("<H", modbus_crc16(payload))


def _swap_u16(value: int) -> int:
    return ((value & 0xFF) << 8) | ((value >> 8) & 0xFF)


def register_count(data_type: str) -> int:
    dt = str(data_type or "int16").lower()
    if dt in ("int32", "uint32"):
        return 2
    if dt in ("int16", "uint16"):
        return 1
    raise DriverConfigError(f"data_type Modbus não suportado: {data_type!r}")


def decode_registers(
    regs: list[int],
    data_type: str = "int16",
    *,
    endianness: str = "big",
    byte_order: str = "big",
    scale: float = 1.0,
    offset: float = 0.0,
) -> tuple[float, float]:
    """Decodifica registradores para (valor_físico, valor_bruto)."""
    dt = str(data_type or "int16").lower()
    values = [int(r) & 0xFFFF for r in regs]
    if byte_order.lower() == "little":
        values = [_swap_u16(v) for v in values]
    if dt in ("int16", "uint16"):
        raw_u = values[0]
        raw = raw_u - 0x10000 if (dt == "int16" and raw_u & 0x8000) else raw_u
    elif dt in ("int32", "uint32"):
        if len(values) < 2:
            raise DriverConfigError("int32/uint32 exigem 2 registradores")
        words = values[:2]
        if str(endianness).lower() == "little":
            words = [words[1], words[0]]
        raw_u = (words[0] << 16) | words[1]
        raw = raw_u - 0x100000000 if (dt == "int32" and raw_u & 0x80000000) else raw_u
    else:
        raise DriverConfigError(f"data_type Modbus não suportado: {data_type!r}")
    return raw * float(scale) + float(offset), float(raw)


def encode_value(
    value: float,
    data_type: str = "int16",
    *,
    endianness: str = "big",
    byte_order: str = "big",
    scale: float = 1.0,
    offset: float = 0.0,
    vmin: float | None = None,
    vmax: float | None = None,
) -> list[int]:
    """Escala e codifica um valor físico em registradores Modbus (big-endian)."""
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError("valor de escrita não finito")
    if vmin is not None and numeric < float(vmin) - 1e-9:
        raise ValueError(f"valor {numeric:g} abaixo do mínimo {float(vmin):g}")
    if vmax is not None and numeric > float(vmax) + 1e-9:
        raise ValueError(f"valor {numeric:g} acima do máximo {float(vmax):g}")
    scale_f = float(scale) if float(scale) != 0.0 else 1.0
    raw = int(round((numeric - float(offset)) / scale_f))
    dt = str(data_type or "int16").lower()
    count = register_count(dt)
    if dt == "int16":
        if raw < -32768 or raw > 32767:
            raise ValueError(f"valor escalado {raw} fora de int16")
        raw_u = raw & 0xFFFF
        words = [raw_u]
    elif dt == "uint16":
        if raw < 0 or raw > 0xFFFF:
            raise ValueError(f"valor escalado {raw} fora de uint16")
        words = [raw]
    elif dt == "int32":
        if raw < -(2 ** 31) or raw > 2 ** 31 - 1:
            raise ValueError(f"valor escalado {raw} fora de int32")
        raw_u = raw & 0xFFFFFFFF
        words = [(raw_u >> 16) & 0xFFFF, raw_u & 0xFFFF]
    elif dt == "uint32":
        if raw < 0 or raw > 0xFFFFFFFF:
            raise ValueError(f"valor escalado {raw} fora de uint32")
        words = [(raw >> 16) & 0xFFFF, raw & 0xFFFF]
    else:
        raise DriverConfigError(f"data_type Modbus não suportado: {data_type!r}")
    if count == 2 and str(endianness).lower() == "little":
        words = [words[1], words[0]]
    if str(byte_order).lower() == "little":
        words = [_swap_u16(v) for v in words]
    return words


class ModbusRTUDriver(FurnaceDriver):
    """Controladora PID comercial (Modbus-RTU) guiada por perfil declarativo."""

    driver_id = "modbus_rtu"
    frame_trailer_bytes = 2

    def __init__(
        self,
        profile: DriverProfile,
        *,
        role: str | DriverRole | None = None,
        port: str | None = None,
        baudrate: int | None = None,
        parity: str | None = None,
        stopbits: float | None = None,
        bytesize: int | None = None,
        slave_id: int | None = None,
        timeout_s: float | None = None,
        retries: int | None = None,
        backoff_base_s: float = 0.05,
        backoff_max_s: float = 2.0,
        transport_factory: Callable[[], Transport] | None = None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        role_value = role or profile.default_role
        super().__init__(role=role_value, driver_id=profile.profile_id)
        self.profile = profile
        defaults = profile.defaults
        self.driver_id = profile.profile_id
        self.transport = "modbus_rtu"
        self.port = str(port if port is not None else defaults.get("port", "/dev/ttyUSB0"))
        self.baudrate = int(baudrate if baudrate is not None else defaults.get("baudrate", 9600))
        parity_raw = parity if parity is not None else defaults.get("parity", "N")
        self.parity = PARITY_MAP_PT.get(str(parity_raw), str(parity_raw).upper())
        self.stopbits = float(stopbits if stopbits is not None else defaults.get("stopbits", 1))
        self.bytesize = int(bytesize if bytesize is not None else defaults.get("bytesize", 8))
        self.slave_id = int(slave_id if slave_id is not None else defaults.get("slave_id", 1))
        if not (1 <= self.slave_id <= 247):
            raise DriverConfigError("slave_id Modbus deve estar entre 1 e 247")
        self.timeout_s = float(timeout_s if timeout_s is not None else defaults.get("timeout_s", 0.5))
        self.retries = max(0, int(retries if retries is not None else defaults.get("retries", 2)))
        self.backoff_base_s = max(0.0, float(backoff_base_s))
        self.backoff_max_s = max(0.0, float(backoff_max_s))
        self._transport_factory = transport_factory
        self._transport: Transport | None = None
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._bus = PortRegistry.guard(f"serial:{self.port}")
        rate_hz = profile.write_rate_limit_hz
        self._rate_limiter = WriteRateLimiter(rate_hz, clock_fn=clock_fn, sleep_fn=sleep_fn)
        self._last_status: DriverStatus | None = None

    # ---- capacidades/estado --------------------------------------------------
    def capabilities(self) -> DriverCapabilities:
        caps = self.profile.capabilities(role=self.role.value)
        caps.transport = "modbus_rtu"
        caps.write_rate_limit_hz = self.profile.write_rate_limit_hz
        return caps

    @property
    def connected(self) -> bool:
        return self._connected and self._transport is not None and bool(getattr(self._transport, "is_open", True))

    def connect(self) -> None:
        if self.connected:
            return
        if self._transport_factory is not None:
            transport = self._transport_factory()
        else:
            from .transports import PyserialTransport

            transport = PyserialTransport(
                self.port,
                baudrate=self.baudrate,
                bytesize=self.bytesize,
                parity=self.parity,
                stopbits=self.stopbits,
                timeout_s=self.timeout_s,
            )
        transport.open()
        self._transport = transport
        self._connected = True
        self._last_error = ""
        try:
            self.read_status()
        except DriverError:
            # A falha é registrada no contador; o ciclo valida na primeira leitura.
            pass

    def disconnect(self) -> None:
        transport = self._transport
        if transport is None:
            self._connected = False
            return
        # Fail-safe: tenta zerar a saída antes de fechar (se o papel permitir).
        if self.role is DriverRole.SUPERVISED_DUTY and "out" in self.profile.registers:
            try:
                self._write_named("out", 0.0, critical=True)
            except Exception:
                pass
        try:
            transport.close()
        except Exception:
            pass
        self._transport = None
        self._connected = False

    # ---- transação Modbus ----------------------------------------------------
    def _backoff_delay(self, attempt: int) -> float:
        if self.backoff_base_s <= 0.0:
            return 0.0
        return min(self.backoff_max_s, self.backoff_base_s * (2 ** attempt))

    def _transact(self, request_payload: bytes, expected_len: int) -> bytes:
        transport = self._transport
        if transport is None or not self._connected:
            raise DriverError(f"{self.driver_id}: porta não está aberta")
        frame = with_crc(request_payload)
        last_error: DriverError | None = None
        for attempt in range(self.retries + 1):
            try:
                with self._bus.transaction():
                    try:
                        transport.reset_input_buffer()
                    except Exception:
                        pass
                    transport.write(frame)
                    response = transport.read(expected_len)
                    if len(response) < expected_len:
                        self._timeout_errors += 1
                        raise DriverTimeoutError(
                            f"timeout/leitura curta Modbus ({len(response)}/{expected_len} bytes)"
                        )
                if modbus_crc16(response[:-2]) != struct.unpack("<H", response[-2:])[0]:
                    self._crc_errors += 1
                    raise DriverProtocolError("CRC Modbus inválido na resposta")
                if response[0] != self.slave_id:
                    self._framing_errors += 1
                    raise DriverProtocolError(
                        f"slave_id inesperado na resposta: {response[0]} (esperado {self.slave_id})"
                    )
                if response[1] & 0x80:
                    code = response[2] if len(response) > 2 else 0
                    self._framing_errors += 1
                    raise DriverProtocolError(
                        f"exceção Modbus 0x{code:02X} (função 0x{response[1] & 0x7F:02X})"
                    )
                self._last_error = ""
                return response
            except DriverError as exc:
                last_error = exc
                self._last_error = str(exc)
                if attempt < self.retries:
                    self._retry_count += 1
                    delay = self._backoff_delay(attempt)
                    if delay > 0.0:
                        self._sleep(delay)
            except Exception as exc:
                self._framing_errors += 1
                last_error = DriverError(f"erro de comunicação serial: {exc}")
                self._last_error = str(last_error)
                if attempt < self.retries:
                    self._retry_count += 1
                    delay = self._backoff_delay(attempt)
                    if delay > 0.0:
                        self._sleep(delay)
        assert last_error is not None
        raise last_error

    def _write_expected_echo(self, request_payload: bytes) -> bytes:
        return with_crc(request_payload)

    def _reg_cfg(self, name: str) -> dict[str, Any]:
        try:
            return self.profile.registers[name]
        except KeyError as exc:
            raise DriverWriteBlockedError(
                f"{self.driver_id}: registro lógico {name!r} não mapeado no perfil {self.profile.profile_id}"
            ) from exc

    def _read_named(self, name: str) -> tuple[float, float]:
        cfg = self._reg_cfg(name)
        function = int(cfg.get("function", 4))
        if function not in (3, 4):
            raise DriverConfigError(f"registro {name}: função de leitura inválida {function}")
        address = int(cfg["address"])
        dt = str(cfg.get("data_type", "int16"))
        count = register_count(dt)
        request = struct.pack(">BBHH", self.slave_id, function, address, count)
        expected_len = 5 + 2 * count
        response = self._transact(request, expected_len)
        if response[1] != function:
            raise DriverProtocolError("função inesperada na resposta Modbus")
        byte_count = response[2]
        if byte_count != 2 * count or len(response) < 3 + byte_count + self.frame_trailer_bytes:
            self._framing_errors += 1
            raise DriverProtocolError("contagem de bytes inválida na resposta Modbus")
        regs = list(struct.unpack(">" + "H" * count, response[3:3 + 2 * count]))
        return decode_registers(
            regs,
            dt,
            endianness=str(cfg.get("endianness", "big")),
            byte_order=str(cfg.get("byte_order", "big")),
            scale=float(cfg.get("scale", 1.0)),
            offset=float(cfg.get("offset", 0.0)),
        )

    def _write_named(self, name: str, value: float, *, critical: bool = True) -> bool:
        cfg = self._reg_cfg(name)
        if int(cfg.get("access", 3)) == 1:
            raise DriverWriteBlockedError(f"{self.driver_id}: registro {name!r} é somente leitura")
        if not self._rate_limiter.allow(critical=critical):
            self._writes_throttled += 1
            return False
        dt = str(cfg.get("data_type", "int16"))
        words = encode_value(
            value,
            dt,
            endianness=str(cfg.get("endianness", "big")),
            byte_order=str(cfg.get("byte_order", "big")),
            scale=float(cfg.get("scale", 1.0)),
            offset=float(cfg.get("offset", 0.0)),
            vmin=cfg.get("min"),
            vmax=cfg.get("max"),
        )
        address = int(cfg["address"])
        function = int(cfg.get("function_write", 6 if len(words) == 1 else 16))
        if function == 6:
            if len(words) != 1:
                raise DriverConfigError(f"registro {name}: função 0x06 exige 1 registrador")
            request = struct.pack(">BBHH", self.slave_id, 0x06, address, words[0])
            response = self._transact(request, 6 + self.frame_trailer_bytes)
            if response != self._write_expected_echo(request):
                self._framing_errors += 1
                raise DriverProtocolError("eco inválido na escrita Modbus 0x06")
            return True
        if function == 16:
            request = (
                struct.pack(">BBHHB", self.slave_id, 0x10, address, len(words), len(words) * 2)
                + struct.pack(">" + "H" * len(words), *words)
            )
            response = self._transact(request, 8)
            expected = struct.pack(">BBHH", self.slave_id, 0x10, address, len(words))
            if response[:6] != expected:
                self._framing_errors += 1
                raise DriverProtocolError("resposta inválida na escrita Modbus 0x10")
            return True
        raise DriverConfigError(f"função de escrita Modbus não suportada: {function}")

    # ---- API FurnaceDriver ---------------------------------------------------
    def read_channels(self) -> dict[str, SensorReading]:
        caps = self.capabilities()
        out: dict[str, SensorReading] = {}
        fault: str | None = None
        if "fault" in self.profile.registers:
            fcfg = self.profile.registers["fault"]
            raw, _ = self._read_named("fault")
            fault_map = fcfg.get("fault_values") or {}
            mapped = fault_map.get(str(int(round(raw))))
            if mapped is None:
                mapped = fault_map.get(str(int(raw)))
            if mapped:
                fault_txt = str(mapped).strip().lower()
                fault = fault_txt if fault_txt in ("open", "short", "comm", "range") else None
        pv_cfg = self.profile.registers["pv"]
        value, raw = self._read_named("pv")
        sentinel_open = pv_cfg.get("fault_open_value")
        sentinel_short = pv_cfg.get("fault_short_value")
        if sentinel_open is not None and raw == float(sentinel_open):
            out[caps.control_channel] = SensorReading(temp_c=math.nan, fault="open")
        elif sentinel_short is not None and raw == float(sentinel_short):
            out[caps.control_channel] = SensorReading(temp_c=math.nan, fault="short")
        elif fault is not None:
            out[caps.control_channel] = SensorReading(temp_c=math.nan, fault=fault)
        else:
            out[caps.control_channel] = SensorReading(temp_c=value, fault=None)
        if "pv_aux" in self.profile.registers:
            aux_val, _aux_raw = self._read_named("pv_aux")
            out["pv_aux"] = SensorReading(temp_c=aux_val, fault=fault)
        return out

    def set_output(self, duty_pct: float) -> None:
        duty = self._apply_duty_guard(duty_pct)
        self._write_named("out", duty, critical=False)
        if self.role is DriverRole.SUPERVISED_DUTY:
            self.heartbeat()

    def write_signaling(self, command: SignalCommand | None = None) -> None:
        """Escreve o registro Modbus de sinalização (LEDs, baliza e buzzer).

        O perfil declara o bloco ``signaling`` (função 0x06, endereço e mapa de
        bits). Ex.: firmware ESP32 em ``firmware/src/main.cpp`` usa o endereço 1
        com os bits vermelho=0, laranja=1, verde=2, baliza=3, buzzer=4.
        """
        if self.role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(
                f"{self.driver_id}: READ_ONLY_MONITOR não permite comandar sinalizadores"
            )
        cfg = self.profile.signaling
        if not cfg or not self.capabilities().supports_signaling:
            raise DriverWriteBlockedError(
                f"{self.driver_id}: perfil sem saída de sinalização física configurada"
            )
        cmd = command or OFF_SIGNAL
        if not isinstance(cmd, SignalCommand):
            raise ValueError("comando de sinalização inválido")
        encoding = str(cfg.get("encoding") or "bitmask").lower()
        if encoding != "bitmask":
            raise DriverConfigError(f"sinalização Modbus: encoding não suportado {encoding!r}")
        function = int(cfg.get("function", 6))
        if function != 6:
            raise DriverConfigError(
                f"sinalização Modbus: função {function} não suportada (use 0x06)"
            )
        address = int(cfg.get("address", 1))
        bits = cfg.get("bits") if isinstance(cfg.get("bits"), dict) else None
        value = int(cmd.bitmask(bits)) & 0xFFFF
        request = struct.pack(">BBHH", self.slave_id, 0x06, address, value)
        response = self._transact(request, 6 + self.frame_trailer_bytes)
        if response != self._write_expected_echo(request):
            self._framing_errors += 1
            raise DriverProtocolError("eco inválido na escrita Modbus de sinalização")

    def set_setpoint(self, sp_c: float) -> None:
        if self.role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(f"{self.driver_id}: READ_ONLY_MONITOR não permite setpoint")
        if not self.capabilities().supports_setpoint:
            raise DriverWriteBlockedError(f"{self.driver_id}: perfil não suporta escrita de setpoint")
        self._write_named("sp", float(sp_c), critical=True)

    def set_mode(self, mode: str, *, confirm: bool = False) -> None:
        if self.role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(f"{self.driver_id}: READ_ONLY_MONITOR não permite troca de modo")
        if not confirm:
            raise DriverConfirmationRequired(
                "troca AUTO/MANUAL em hardware conectado exige confirmação explícita (confirm=True)"
            )
        normalized = str(mode).strip().lower()
        if normalized not in ("auto", "manual"):
            raise ValueError("modo deve ser 'auto' ou 'manual'")
        cfg = self._reg_cfg("mode")
        values = cfg.get("values") or {"auto": 0, "manual": 1}
        if normalized not in values:
            raise DriverWriteBlockedError(f"{self.driver_id}: modo {mode!r} não mapeado no perfil")
        self._write_named("mode", float(values[normalized]), critical=True)

    def set_alarm_limits(
        self,
        *,
        high: float | None = None,
        low: float | None = None,
        confirm: bool = False,
    ) -> None:
        if self.role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(f"{self.driver_id}: READ_ONLY_MONITOR não permite alterar alarmes")
        if not confirm:
            raise DriverConfirmationRequired(
                "alteração de limites de alarme em hardware conectado exige confirmação explícita (confirm=True)"
            )
        if high is None and low is None:
            raise ValueError("informe ao menos um limite (high ou low)")
        if high is not None:
            self._write_named("alarm_high", float(high), critical=True)
        if low is not None:
            self._write_named("alarm_low", float(low), critical=True)

    def read_status(self) -> DriverStatus:
        register_map_version = self.profile.register_map_version
        status = DriverStatus(
            connected=self.connected,
            driver_id=self.driver_id,
            role=self.role.value,
            transport=self.transport,
            register_map_version=register_map_version,
            device_id=f"{self.slave_id}@{self.port}",
            comm_ok=self.connected,
            crc_errors=self._crc_errors,
            framing_errors=self._framing_errors,
            timeout_errors=self._timeout_errors,
            retry_count=self._retry_count,
            writes_throttled=self._writes_throttled,
            last_error=self._last_error,
        )
        if not self.connected:
            status.comm_ok = False
            return status
        regs = self.profile.registers
        try:
            if "version" in regs:
                _, value = self._read_named("version")
                vcfg = regs["version"]
                fmt = str(vcfg.get("format", "")).lower()
                if fmt == "hex":
                    status.firmware_version = f"0x{int(round(value)):04X}"
                else:
                    status.firmware_version = f"{value:g}"
            if "status" in regs:
                raw, value = self._read_named("status")
                scfg = regs["status"]
                val_map = scfg.get("values") or {}
                key_str = str(int(round(raw)))
                mapped = val_map.get(key_str, val_map.get(str(int(raw))))
                if mapped is None:
                    mapped = val_map.get(str(int(round(value))))
                if mapped is not None:
                    text = str(mapped)
                    if text.upper() not in ("OK", "NONE", "0", ""):
                        status.fault_code = text
                        status.fault_description = text
                elif int(round(value)) != 0:
                    status.fault_code = f"STATUS_{int(round(value))}"
                    status.fault_description = f"status bruto {int(round(value))}"
            status.comm_ok = True
        except DriverError as exc:
            status.comm_ok = False
            status.last_error = str(exc)
            self._last_error = str(exc)
        status.crc_errors = self._crc_errors
        status.framing_errors = self._framing_errors
        status.timeout_errors = self._timeout_errors
        status.retry_count = self._retry_count
        status.writes_throttled = self._writes_throttled
        self._last_status = status
        return status

    # ---- fingerprint/sessão --------------------------------------------------
    def config_fingerprint(self) -> dict[str, Any]:
        data = super().config_fingerprint()
        data.update(
            {
                "port": self.port,
                "parity": self.parity,
                "stopbits": self.stopbits,
                "bytesize": self.bytesize,
                "register_map_version": self.profile.register_map_version,
                "write_rate_limit_hz": self.profile.write_rate_limit_hz,
                "profile_id": self.profile.profile_id,
            }
        )
        return data

    def session_record(self) -> dict[str, Any]:
        record = super().session_record()
        record["register_map_version"] = self.profile.register_map_version
        return record
