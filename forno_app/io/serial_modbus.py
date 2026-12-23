"""Backend serial/Modbus RTU para MCU/controlador externo.

Protocolo (escravo Modbus, 9600 8N1 por padrão, slave_id configurável):

  - Função 0x04 (Read Input Registers), endereço 0, quantidade 2:
      registro 0: temperatura × 10 (int16 com sinal, °C)
      registro 1: status do sensor (0 = ok, 1 = aberto, 2 = curto, 3 = fora de faixa)
  - Função 0x06 (Write Single Register), endereço 0:
      valor 0 = SSR desligado, 1 = SSR ligado.
      A escrita também serve de "chute" do watchdog do MCU: se o mestre parar
      de escrever por > 2 s, o MCU deve desligar o SSR localmente (fail-safe).

Qualquer timeout, CRC inválido ou exceção Modbus gera ``BackendError``; o
worker converte isso em leitura com falha ``comm`` -> estado FAULT.
"""

from __future__ import annotations

import struct
import time

from ..core.safety import SensorReading
from ..core.signaling import OFF_SIGNAL, SignalCommand
from .backend import BackendError, HardwareBackend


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


def _with_crc(payload: bytes) -> bytes:
    crc = modbus_crc16(payload)
    return payload + struct.pack("<H", crc)


class SerialModbusBackend(HardwareBackend):
    name = "serial_modbus"
    supports_signaling = True

    TEMP_SCALE = 10.0

    def __init__(
        self,
        port: str = "/dev/ttyUSB0",
        baudrate: int = 9600,
        slave_id: int = 1,
        timeout_s: float = 0.5,
        retries: int = 1,
    ) -> None:
        if not (1 <= int(slave_id) <= 247):
            raise ValueError("slave_id Modbus deve estar entre 1 e 247")
        self.port = port
        self.baudrate = int(baudrate)
        self.slave_id = int(slave_id)
        self.timeout_s = float(timeout_s)
        self.retries = max(0, int(retries))
        self._serial = None

    @property
    def connected(self) -> bool:
        return self._serial is not None and bool(getattr(self._serial, "is_open", False))

    def open(self) -> None:
        try:
            import serial  # pyserial (import tardio para permitir testes sem hardware)
        except ImportError as exc:  # pragma: no cover - depende do ambiente
            raise BackendError("pyserial não instalado: instale 'pyserial' para usar o backend serial") from exc
        try:
            self._serial = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=self.timeout_s,
                write_timeout=self.timeout_s,
            )
        except Exception as exc:  # serial.SerialException e variantes
            self._serial = None
            raise BackendError(f"não foi possível abrir {self.port}: {exc}") from exc
        # Descarta bytes residuais de uma sessão anterior.
        try:
            self._serial.reset_input_buffer()
        except Exception:
            pass

    def close(self) -> None:
        if self._serial is not None:
            try:
                self.write_signaling(OFF_SIGNAL)
            except Exception:
                pass
            try:
                self.write_heater(False)
            except Exception:
                pass
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None

    def _transact(self, request_payload: bytes, expected_len: int) -> bytes:
        if self._serial is None:
            raise BackendError("porta serial não está aberta")
        frame = _with_crc(request_payload)
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                self._serial.reset_input_buffer()
                self._serial.write(frame)
                self._serial.flush()
                response = self._serial.read(expected_len)
                if len(response) < expected_len:
                    # Tenta completar caso a leitura tenha chegado em pedaços.
                    extra = self._serial.read(expected_len - len(response))
                    response += extra
                if len(response) < expected_len:
                    raise BackendError(
                        f"timeout/leitura curta Modbus ({len(response)}/{expected_len} bytes)"
                    )
                if modbus_crc16(response[:-2]) != struct.unpack("<H", response[-2:])[0]:
                    raise BackendError("CRC Modbus inválido na resposta")
                if response[0] != self.slave_id:
                    raise BackendError(f"slave_id inesperado na resposta: {response[0]}")
                if response[1] & 0x80:
                    raise BackendError(f"exceção Modbus 0x{response[2]:02X} (função 0x{response[1] & 0x7F:02X})")
                return response
            except BackendError as exc:
                last_error = exc
                time.sleep(0.02)
            except Exception as exc:
                last_error = BackendError(f"erro de comunicação serial: {exc}")
                time.sleep(0.02)
        assert last_error is not None
        raise last_error

    def read_temperature(self) -> SensorReading:
        # Função 0x04, endereço 0x0000, 2 registros.
        request = struct.pack(">BBHH", self.slave_id, 0x04, 0x0000, 0x0002)
        response = self._transact(request, expected_len=9)  # id + func + count + 4 bytes + crc
        if response[1] != 0x04 or response[2] != 4:
            raise BackendError("resposta Modbus inválida para leitura de registradores")
        raw_temp, raw_status = struct.unpack(">hh", response[3:7])
        status = raw_status & 0xFF
        if status == 1:
            return SensorReading(temp_c=float("nan"), fault="open")
        if status == 2:
            return SensorReading(temp_c=float("nan"), fault="short")
        if status == 3:
            return SensorReading(temp_c=float("nan"), fault=None)  # fora de faixa -> SENSOR_RANGE
        if raw_temp <= -32768:
            return SensorReading(temp_c=float("nan"), fault=None)
        return SensorReading(temp_c=raw_temp / self.TEMP_SCALE, fault=None)

    def write_heater(self, on: bool) -> None:
        # Função 0x06, endereço 0x0000, valor 0/1; resposta é eco de 8 bytes.
        request = struct.pack(">BBHH", self.slave_id, 0x06, 0x0000, 1 if on else 0)
        response = self._transact(request, expected_len=8)
        expected = _with_crc(request)
        if response != expected:
            raise BackendError("eco inválido na escrita do comando do SSR")

    def write_signaling(self, command: SignalCommand) -> None:
        """Comanda LEDs/baliza/buzzer pelo registro Modbus 0x0001 (máscara de bits).

        Bits: 0=LED vermelho, 1=LED laranja, 2=LED verde, 3=baliza, 4=buzzer.
        """
        if self._serial is None:
            raise BackendError("porta serial não está aberta")
        cmd = command or OFF_SIGNAL
        if not isinstance(cmd, SignalCommand):
            raise ValueError("comando de sinalização inválido")
        value = cmd.bitmask()
        request = struct.pack(">BBHH", self.slave_id, 0x06, 0x0001, value)
        response = self._transact(request, expected_len=8)
        if response != _with_crc(request):
            raise BackendError("eco inválido na escrita da sinalização")
