"""Driver Modbus-TCP configurável (Watlow, Eurotherm e gateways Ethernet).

Reaproveita o mapa declarativo e a codificação de registradores do
:class:`ModbusRTUDriver`, trocando apenas o enquadramento (MBAP em vez de
CRC16) e o transporte (socket TCP). Todas as travas de papel (``FULL_LOOP``,
``SUPERVISED_DUTY``, ``READ_ONLY_MONITOR``), confirmação de escrita perigosa e
limite de taxa de escrita continuam valendo.
"""

from __future__ import annotations

import struct
import time
from typing import Any, Callable

from .base import (
    DriverConfigError,
    DriverError,
    DriverProtocolError,
    DriverTimeoutError,
    DriverRole,
)
from .modbus_rtu import ModbusRTUDriver
from .profiles import DriverProfile
from .transports import PortRegistry, Transport


class TcpSocketTransport(Transport):
    """Transporte TCP binário com leitura exata para Modbus-TCP (porta 502)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 502, timeout_s: float = 1.0) -> None:
        self.host = str(host)
        self.port = int(port)
        self.timeout_s = float(timeout_s)
        self._sock: Any | None = None

    @property
    def is_open(self) -> bool:
        return self._sock is not None

    def open(self) -> None:
        import socket

        try:
            self._sock = socket.create_connection((self.host, self.port), timeout=self.timeout_s)
            self._sock.settimeout(self.timeout_s)
        except Exception as exc:
            self._sock = None
            raise DriverError(f"não foi possível conectar Modbus-TCP {self.host}:{self.port}: {exc}") from exc

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def write(self, data: bytes) -> None:
        if self._sock is None:
            raise DriverError("transporte Modbus-TCP não está aberto")
        self._sock.sendall(data)

    def read(self, size: int) -> bytes:
        if self._sock is None:
            raise DriverError("transporte Modbus-TCP não está aberto")
        buf = bytearray()
        while len(buf) < size:
            try:
                chunk = self._sock.recv(size - len(buf))
            except Exception as exc:
                raise DriverTimeoutError(f"timeout/erro de leitura Modbus-TCP: {exc}") from exc
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)

    def readline(self, max_bytes: int = 4096) -> bytes:
        data = bytearray()
        while len(data) < max_bytes:
            chunk = self._sock.recv(1) if self._sock is not None else b""
            if not chunk:
                break
            data.extend(chunk)
            if chunk == b"\n":
                break
        return bytes(data)

    def reset_input_buffer(self) -> None:
        if self._sock is None:
            return
        try:
            self._sock.settimeout(0.0)
            while self._sock.recv(1024):
                pass
        except Exception:
            pass
        finally:
            try:
                self._sock.settimeout(self.timeout_s)
            except Exception:
                pass


class ModbusTCPDriver(ModbusRTUDriver):
    """Controladora PID industrial via Modbus-TCP (MBAP), mesmo mapa JSON."""

    driver_id = "modbus_tcp"
    frame_trailer_bytes = 0

    def __init__(
        self,
        profile: DriverProfile,
        *,
        host: str | None = None,
        tcp_port: int | None = None,
        role: str | DriverRole | None = None,
        slave_id: int | None = None,
        timeout_s: float | None = None,
        retries: int | None = None,
        transport_factory: Callable[[], Transport] | None = None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        **kwargs: Any,
    ) -> None:
        raw_transport = profile.raw.get("transport")
        tconf = raw_transport if isinstance(raw_transport, dict) else {}
        defaults = profile.defaults
        self.host = str(host if host is not None else tconf.get("host", defaults.get("host", "127.0.0.1")))
        self.tcp_port = int(
            tcp_port
            if tcp_port is not None
            else tconf.get("port", defaults.get("tcp_port", defaults.get("port", 502)))
        )
        super().__init__(
            profile,
            role=role,
            port="tcp",
            slave_id=slave_id,
            timeout_s=timeout_s,
            retries=retries,
            transport_factory=transport_factory,
            clock_fn=clock_fn,
            sleep_fn=sleep_fn,
        )
        self.driver_id = profile.profile_id
        self.transport = "modbus_tcp"
        self._tx_id = 0
        self._bus_tcp = PortRegistry.guard(f"tcp:{self.host}:{self.tcp_port}")

    def capabilities(self):  # type: ignore[override]
        caps = super().capabilities()
        caps.transport = "modbus_tcp"
        caps.extra = dict(caps.extra)
        caps.extra.setdefault("host", self.host)
        caps.extra.setdefault("tcp_port", self.tcp_port)
        return caps

    def connect(self) -> None:
        if self.connected:
            return
        if self._transport_factory is not None:
            transport = self._transport_factory()
        else:
            transport = TcpSocketTransport(self.host, self.tcp_port, timeout_s=self.timeout_s)
        try:
            transport.open()
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"{self.driver_id}: falha ao abrir {self.host}:{self.tcp_port}: {exc}") from exc
        self._transport = transport
        self._connected = True
        self._last_error = ""
        try:
            self.read_status()
        except DriverError:
            pass

    def _write_expected_echo(self, request_payload: bytes) -> bytes:
        # No TCP normalizado (unidade + PDU) o eco de 0x06 é o próprio request_payload.
        return request_payload

    def _transact(self, request_payload: bytes, expected_len: int) -> bytes:
        transport = self._transport
        if transport is None or not self._connected:
            raise DriverError(f"{self.driver_id}: porta não está aberta")
        last_error: DriverError | None = None
        for attempt in range(self.retries + 1):
            try:
                self._tx_id = (self._tx_id + 1) & 0xFFFF or 1
                tx_id = self._tx_id
                pdu = request_payload[1:]
                length = len(pdu) + 1  # unit id + PDU
                frame = struct.pack(">HHHB", tx_id, 0, length, self.slave_id) + pdu
                with self._bus_tcp.transaction():
                    try:
                        transport.reset_input_buffer()
                    except Exception:
                        pass
                    transport.write(frame)
                    header = transport.read(7)
                    if len(header) < 7:
                        self._timeout_errors += 1
                        raise DriverTimeoutError(
                            f"timeout/leitura curta Modbus-TCP (cabeçalho {len(header)}/7 bytes)"
                        )
                    rx_tx, protocol, rx_len, unit = struct.unpack(">HHHB", header)
                    if protocol != 0:
                        self._framing_errors += 1
                        raise DriverProtocolError(f"protocolo MBAP inesperado: {protocol}")
                    if rx_len < 2 or rx_len > 254:
                        self._framing_errors += 1
                        raise DriverProtocolError(f"tamanho MBAP inválido: {rx_len}")
                    body = transport.read(rx_len - 1)
                    if len(body) < rx_len - 1:
                        self._timeout_errors += 1
                        raise DriverTimeoutError(
                            f"timeout/leitura curta Modbus-TCP ({len(body) + 1}/{rx_len} bytes)"
                        )
                if rx_tx != tx_id:
                    self._framing_errors += 1
                    raise DriverProtocolError(f"transaction id inesperado: {rx_tx} (esperado {tx_id})")
                if unit != self.slave_id:
                    self._framing_errors += 1
                    raise DriverProtocolError(
                        f"unit id inesperado na resposta: {unit} (esperado {self.slave_id})"
                    )
                if not body:
                    self._framing_errors += 1
                    raise DriverProtocolError("resposta Modbus-TCP vazia")
                if body[0] & 0x80:
                    code = body[1] if len(body) > 1 else 0
                    self._framing_errors += 1
                    raise DriverProtocolError(
                        f"exceção Modbus 0x{code:02X} (função 0x{body[0] & 0x7F:02X})"
                    )
                self._last_error = ""
                return bytes([unit]) + body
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
                last_error = DriverError(f"erro de comunicação Modbus-TCP: {exc}")
                self._last_error = str(last_error)
                if attempt < self.retries:
                    self._retry_count += 1
                    delay = self._backoff_delay(attempt)
                    if delay > 0.0:
                        self._sleep(delay)
        assert last_error is not None
        raise last_error

    def read_status(self):  # type: ignore[override]
        status = super().read_status()
        status.transport = "modbus_tcp"
        status.device_id = f"{self.slave_id}@{self.host}:{self.tcp_port}"
        return status

    def config_fingerprint(self) -> dict[str, Any]:
        data = super().config_fingerprint()
        data.pop("port", None)
        data.update({"transport": "modbus_tcp", "host": self.host, "tcp_port": self.tcp_port})
        return data
