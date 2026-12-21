"""Transportes (serial/TCP), fila única por porta e limitador de escrita."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from .base import DriverConfigError, DriverError

PARITY_MAP_PT: dict[str, str] = {
    "N": "N",
    "E": "E",
    "O": "O",
    "none": "N",
    "even": "E",
    "odd": "O",
}


class Transport:
    """Contrato mínimo de transporte de bytes/linhas."""

    def open(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def write(self, data: bytes) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def read(self, size: int) -> bytes:  # pragma: no cover - interface
        raise NotImplementedError

    def readline(self, max_bytes: int = 4096) -> bytes:  # pragma: no cover - interface
        raise NotImplementedError

    def reset_input_buffer(self) -> None:
        return None

    @property
    def is_open(self) -> bool:  # pragma: no cover - interface
        return False


class PyserialTransport(Transport):
    """Adaptador para pyserial com paridade/stopbits/bytesize explícitos."""

    def __init__(
        self,
        port: str,
        *,
        baudrate: int = 9600,
        bytesize: int = 8,
        parity: str = "N",
        stopbits: float = 1,
        timeout_s: float = 0.5,
        serial_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.port = port
        self.baudrate = int(baudrate)
        self.bytesize = int(bytesize)
        self.parity = PARITY_MAP_PT.get(str(parity), str(parity).upper())
        self.stopbits = float(stopbits)
        self.timeout_s = float(timeout_s)
        self._serial_factory = serial_factory
        self._serial: Any | None = None
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        return self._serial is not None and bool(getattr(self._serial, "is_open", True))

    def open(self) -> None:
        factory = self._serial_factory
        if factory is None:
            try:
                import serial  # import tardio: testes sem hardware
            except ImportError as exc:  # pragma: no cover
                raise DriverError("pyserial não instalado: instale 'pyserial'") from exc
            factory = serial.Serial
            parity_const = {
                "N": serial.PARITY_NONE,
                "E": serial.PARITY_EVEN,
                "O": serial.PARITY_ODD,
            }.get(self.parity, serial.PARITY_NONE)
            try:
                self._serial = factory(
                    port=self.port,
                    baudrate=self.baudrate,
                    bytesize=serial.EIGHTBITS if self.bytesize == 8 else serial.SEVENBITS,
                    parity=parity_const,
                    stopbits=serial.STOPBITS_TWO if self.stopbits >= 2 else serial.STOPBITS_ONE,
                    timeout=self.timeout_s,
                    write_timeout=self.timeout_s,
                )
            except Exception as exc:
                self._serial = None
                raise DriverError(f"não foi possível abrir {self.port}: {exc}") from exc
        else:
            try:
                self._serial = factory(
                    port=self.port,
                    baudrate=self.baudrate,
                    bytesize=self.bytesize,
                    parity=self.parity,
                    stopbits=self.stopbits,
                    timeout=self.timeout_s,
                )
            except Exception as exc:
                self._serial = None
                raise DriverError(f"não foi possível abrir transporte {self.port}: {exc}") from exc
        try:
            self._serial.reset_input_buffer()
        except Exception:
            pass

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None

    def write(self, data: bytes) -> None:
        if self._serial is None:
            raise DriverError("transporte não está aberto")
        self._serial.write(data)
        flush = getattr(self._serial, "flush", None)
        if flush is not None:
            flush()

    def read(self, size: int) -> bytes:
        if self._serial is None:
            raise DriverError("transporte não está aberto")
        data = self._serial.read(size)
        return bytes(data or b"")

    def readline(self, max_bytes: int = 4096) -> bytes:
        if self._serial is None:
            raise DriverError("transporte não está aberto")
        buf = bytearray()
        deadline = time.monotonic() + max(self.timeout_s, 0.05)
        while len(buf) < max_bytes:
            if time.monotonic() > deadline:
                break
            chunk = self._serial.read(1)
            if chunk:
                buf.extend(chunk)
                if chunk == b"\n":
                    break
        return bytes(buf)

    def reset_input_buffer(self) -> None:
        if self._serial is not None:
            try:
                self._serial.reset_input_buffer()
            except Exception:
                pass


class TcpLineTransport(Transport):
    """Transporte TCP local (linhas JSON) — ex.: gateway MQTT/TCP do MCU."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765, timeout_s: float = 0.5) -> None:
        self.host = str(host)
        self.port = int(port)
        self.timeout_s = float(timeout_s)
        self._sock: Any | None = None
        self._buf = bytearray()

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
            raise DriverError(f"não foi possível conectar TCP {self.host}:{self.port}: {exc}") from exc

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def write(self, data: bytes) -> None:
        if self._sock is None:
            raise DriverError("transporte TCP não está aberto")
        self._sock.sendall(data)

    def read(self, size: int) -> bytes:
        if self._sock is None:
            raise DriverError("transporte TCP não está aberto")
        try:
            data = self._sock.recv(size)
        except Exception:
            return b""
        return bytes(data or b"")

    def readline(self, max_bytes: int = 4096) -> bytes:
        if self._sock is None:
            raise DriverError("transporte TCP não está aberto")
        while b"\n" not in self._buf and len(self._buf) < max_bytes:
            chunk = self.read(1)
            if not chunk:
                break
            self._buf.extend(chunk)
        if b"\n" in self._buf:
            idx = self._buf.index(b"\n") + 1
            line = bytes(self._buf[:idx])
            del self._buf[:idx]
            return line
        line = bytes(self._buf)
        self._buf.clear()
        return line

    def reset_input_buffer(self) -> None:
        if self._sock is None:
            return
        self._sock.settimeout(0.0)
        try:
            while self._sock.recv(1024):
                pass
        except Exception:
            pass
        finally:
            try:
                self._sock.settimeout(self.timeout_s)
            except Exception:
                pass
        self._buf.clear()


class PortGuard:
    """Fila única de I/O por porta (serializa leitura/escrita no mesmo link)."""

    def __init__(self, key: str) -> None:
        self.key = key
        self._lock = threading.RLock()
        self.transactions = 0

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            self.transactions += 1
            yield


class PortRegistry:
    """Registro global de travas por porta (evita colisão entre drivers)."""

    _guards: dict[str, PortGuard] = {}
    _lock = threading.Lock()

    @classmethod
    def guard(cls, key: str) -> PortGuard:
        with cls._lock:
            if key not in cls._guards:
                cls._guards[key] = PortGuard(key)
            return cls._guards[key]

    @classmethod
    def reset(cls) -> None:
        with cls._lock:
            cls._guards.clear()


class WriteRateLimiter:
    """Limite de taxa de escrita (proteção de EEPROM de controladoras)."""

    def __init__(
        self,
        rate_hz: float | None,
        *,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.rate_hz = float(rate_hz) if rate_hz and float(rate_hz) > 0 else None
        self.min_interval_s = (1.0 / self.rate_hz) if self.rate_hz else 0.0
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._last_write: float | None = None

    def remaining_s(self) -> float:
        if self.min_interval_s <= 0.0 or self._last_write is None:
            return 0.0
        return max(0.0, self.min_interval_s - (self._clock() - self._last_write))

    def allow(self, *, critical: bool = True) -> bool:
        """Retorna True se a escrita pode ocorrer (espera se crítica)."""
        if self.min_interval_s <= 0.0:
            self._last_write = self._clock()
            return True
        remaining = self.remaining_s()
        if remaining <= 0.0:
            self._last_write = self._clock()
            return True
        if not critical:
            return False
        self._sleep(remaining)
        self._last_write = self._clock()
        return True
