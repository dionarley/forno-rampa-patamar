"""Testes da camada ``io/drivers`` (MCUs, Modbus-RTU/TCP, simulação/HIL)."""

from __future__ import annotations

import json
import math
import struct
import tempfile
import unittest
from pathlib import Path

from forno_app.core.engine import ControlEngine, EngineConfig, TelemetrySample
from forno_app.core.profile import Profile, Segment
from forno_app.core.safety import SensorReading
from forno_app.io.backend import BackendError
from forno_app.io.drivers import (
    PROFILES_DIR,
    DriverBackend,
    DriverChannelError,
    DriverConfirmationRequired,
    DriverConfigError,
    DriverProtocolError,
    DriverReadOnlyError,
    DriverRole,
    DriverTimeoutError,
    DriverWriteBlockedError,
    HilReplayDriver,
    ModbusRTUDriver,
    ModbusTCPDriver,
    SimulatedFurnaceDriver,
    TcpSocketTransport,
    create_driver,
    decode_registers,
    encode_value,
    load_profiles,
    modbus_crc16,
    register_count,
    with_crc,
)
from forno_app.io.drivers.transports import Transport


# ---------------------------------------------------------------------------
# Transportes falsos (sem hardware)
# ---------------------------------------------------------------------------
class FakeModbusSlaveTransport(Transport):
    """Escravo Modbus-RTU falso em memória (registradores + falhas injetáveis)."""

    def __init__(self, slave_id: int = 1, regs: dict[int, int] | None = None) -> None:
        self.slave_id = slave_id
        self.regs: dict[int, int] = dict(regs or {})
        self._open = False
        self.writes: list[bytes] = []
        self.drop_reads = 0
        self.drop_all = False
        self.corrupt_crc_reads = 0
        self._buf = bytearray()

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def _response(self, frame: bytes) -> bytes:
        if len(frame) < 4:
            return b""
        payload, crc = frame[:-2], struct.unpack("<H", frame[-2:])[0]
        if modbus_crc16(payload) != crc:
            return b""
        slave, func = payload[0], payload[1]
        if slave != self.slave_id:
            return b""
        if func in (3, 4):
            if self.drop_all:
                return b""
            if self.drop_reads > 0:
                self.drop_reads -= 1
                return b""
            addr, count = struct.unpack(">HH", payload[2:6])
            vals = [int(self.regs.get(addr + i, 0)) & 0xFFFF for i in range(count)]
            body = bytes([slave, func, 2 * count]) + struct.pack(">" + "H" * count, *vals)
            resp = body + struct.pack("<H", modbus_crc16(body))
            if self.corrupt_crc_reads > 0:
                self.corrupt_crc_reads -= 1
                resp = resp[:-1] + bytes([resp[-1] ^ 0xFF])
            return resp
        if func == 6:
            addr, val = struct.unpack(">HH", payload[2:6])
            self.regs[addr] = val
            return frame
        if func == 0x10:
            addr, count, _bc = struct.unpack(">HHB", payload[2:7])
            vals = struct.unpack(">" + "H" * count, payload[7:7 + 2 * count])
            for i, val in enumerate(vals):
                self.regs[addr + i] = int(val)
            body = struct.pack(">BBHH", slave, 0x10, addr, count)
            return body + struct.pack("<H", modbus_crc16(body))
        body = bytes([slave, func | 0x80, 0x01])
        return body + struct.pack("<H", modbus_crc16(body))

    def write(self, data: bytes) -> None:
        self.writes.append(bytes(data))
        if self.drop_all:
            self._buf = bytearray()
            return
        self._buf = bytearray(self._response(bytes(data)))

    def read(self, size: int) -> bytes:
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    def readline(self, max_bytes: int = 4096) -> bytes:
        idx = self._buf.find(b"\n")
        if idx >= 0:
            out = bytes(self._buf[:idx + 1])
            del self._buf[:idx + 1]
            return out
        out = bytes(self._buf)
        self._buf.clear()
        return out

    def reset_input_buffer(self) -> None:
        self._buf.clear()


class FakeModbusTCPTransport(Transport):
    """Escravo Modbus-TCP falso (MBAP), mesma tabela de registradores."""

    def __init__(self, slave_id: int = 1, regs: dict[int, int] | None = None) -> None:
        self.slave_id = slave_id
        self.regs: dict[int, int] = dict(regs or {})
        self._open = False
        self.tx_ids: list[int] = []
        self.drop_all = False
        self._buf = bytearray()

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def write(self, data: bytes) -> None:
        tx_id, proto, length, unit = struct.unpack(">HHHB", data[:7])
        self.tx_ids.append(tx_id)
        if self.drop_all:
            self._buf = bytearray()
            return
        pdu = data[7:7 + length - 1]
        function = pdu[0]
        if proto != 0 or unit != self.slave_id:
            self._buf = bytearray()
            return
        if function in (3, 4):
            addr, count = struct.unpack(">HH", pdu[1:5])
            vals = [int(self.regs.get(addr + i, 0)) & 0xFFFF for i in range(count)]
            resp_pdu = bytes([function, 2 * count]) + struct.pack(">" + "H" * count, *vals)
        elif function == 6:
            addr, val = struct.unpack(">HH", pdu[1:5])
            self.regs[addr] = val
            resp_pdu = bytes([function]) + pdu[1:5]
        else:
            resp_pdu = bytes([function | 0x80, 0x01])
        header = struct.pack(">HHHB", tx_id, 0, len(resp_pdu) + 1, unit)
        self._buf = bytearray(header + resp_pdu)

    def read(self, size: int) -> bytes:
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    def readline(self, max_bytes: int = 4096) -> bytes:
        return b""

    def reset_input_buffer(self) -> None:
        self._buf.clear()


class FakeJsonTransport(Transport):
    """MCU falso: responde JSON por linha; permite timeout/retry/falha de JSON."""

    def __init__(self, responder=None) -> None:
        self.responder = responder or default_mcu_responder
        self._open = False
        self.requests: list[dict] = []
        self.writes: list[str] = []
        self._buf = bytearray()

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def write(self, data: bytes) -> None:
        text = data.decode("utf-8")
        self.writes.append(text)
        req = json.loads(text.strip())
        self.requests.append(req)
        resp = self.responder(req)
        if resp is None:
            self._buf = bytearray()
        elif isinstance(resp, bytes):
            self._buf = bytearray(resp)
        else:
            self._buf = bytearray((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))

    def read(self, size: int) -> bytes:
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    def readline(self, max_bytes: int = 4096) -> bytes:
        idx = self._buf.find(b"\n")
        if idx >= 0:
            out = bytes(self._buf[:idx + 1])
            del self._buf[:idx + 1]
            return out
        out = bytes(self._buf)
        self._buf.clear()
        return out

    def reset_input_buffer(self) -> None:
        self._buf.clear()


def default_mcu_responder(req: dict):
    cmd = req.get("cmd")
    base = {"id": req.get("id")}
    if cmd == "read":
        return {
            **base,
            "ok": True,
            "channels": {"tc0": 120.5, "tc1": 118.0, "tc2": 100.0, "tc3": 90.0},
        }
    if cmd in ("duty", "sp", "mode", "alarm"):
        return {**base, "ok": True}
    if cmd == "ping":
        return {**base, "ok": True, "wd": 1}
    if cmd == "status":
        return {
            **base,
            "ok": True,
            "firmware": "esp32-fw-1.2.3",
            "device_id": "esp32-abc",
            "fault": None,
        }
    return {**base, "ok": False, "error": "unknown command"}


# ---------------------------------------------------------------------------
# Perfis declarativos e capacidades
# ---------------------------------------------------------------------------
class DriverProfilesTests(unittest.TestCase):
    def test_all_declarative_profiles_load_and_negotiate_roles(self):
        profiles = load_profiles()
        self.assertGreaterEqual(len(list(PROFILES_DIR.glob("*.json"))), 14)
        expected = {
            "esp32", "esp32_s3", "rp2040", "rp2350", "avr_atmega328p", "stm32",
            "modbus_generic", "novus_n1040", "autonics_tk4s", "omron_e5cc",
            "watlow_ezzone_pm", "eurotherm_epack", "simulated_furnace", "hil_replay",
        }
        self.assertTrue(expected.issubset(set(profiles)))
        families = {p.profile_id: p.family for p in profiles.values()}
        for pid in ("esp32", "esp32_s3", "rp2040", "rp2350", "avr_atmega328p", "stm32"):
            self.assertEqual(families[pid], "mcu")
        for pid in ("modbus_generic", "novus_n1040", "autonics_tk4s", "omron_e5cc",
                    "watlow_ezzone_pm", "eurotherm_epack"):
            self.assertEqual(families[pid], "pid_controller")
            regs = profiles[pid].registers
            for key in ("pv", "sp", "out", "mode", "alarm_high", "alarm_low"):
                self.assertIn(key, regs, f"{pid} sem registro {key}")
            self.assertTrue(regs["pv"]["address"] >= 0)
            self.assertGreaterEqual(regs["pv"]["function"], 3)
        self.assertEqual(families["simulated_furnace"], "simulation")
        self.assertEqual(families["hil_replay"], "simulation")

        # Negociação de papéis: FULL_LOOP não escreve duty; READ_ONLY não escreve nada.
        for pid in expected:
            prof = profiles[pid]
            full = prof.capabilities(role="FULL_LOOP")
            self.assertFalse(full.supports_duty, f"{pid}: FULL_LOOP não deve permitir duty")
            self.assertTrue(full.pid_in_driver)
            read_only = prof.capabilities(role="READ_ONLY_MONITOR")
            self.assertFalse(read_only.supports_duty)
            self.assertFalse(read_only.supports_setpoint)
            driver = create_driver(prof.profile_id)
            caps = driver.capabilities()
            self.assertEqual(caps.control_channel, "pv_control")
            self.assertEqual(caps.family, prof.family if prof.family != "simulation" else "simulation")

        # Limitações específicas de hardware.
        avr = profiles["avr_atmega328p"]
        self.assertEqual(avr.capabilities().max_channels, 1)
        self.assertEqual(avr.capabilities().aux_channels, ())
        self.assertEqual(avr.capabilities().max_payload_bytes, 96)
        self.assertGreaterEqual(avr.capabilities().local_watchdog_timeout_s or 0.0, 2.0)
        esp32 = profiles["esp32"].capabilities()
        self.assertGreaterEqual(esp32.max_channels, 4)
        self.assertIn("K", esp32.thermocouple_types)
        self.assertIn("MAX31855", " ".join(profiles["esp32"].limitations) + " ESP32")
        self.assertTrue(profiles["esp32_s3"].capabilities().pid_in_driver)
        self.assertEqual(profiles["watlow_ezzone_pm"].transport, "tcp")
        self.assertEqual(profiles["watlow_ezzone_pm"].tcp_port, 502)
        self.assertEqual(len(profiles["watlow_ezzone_pm"].capabilities().aux_channels), 1)

    def test_invalid_profile_is_rejected(self):
        from forno_app.io.drivers.profiles import validate_profile

        with self.assertRaises(DriverConfigError):
            validate_profile({"profile_id": "x", "family": "mcu", "driver": "invalido"})
        with self.assertRaises(DriverConfigError):
            validate_profile({"profile_id": "x", "display_name": "X", "family": "pid_controller",
                              "driver": "modbus_rtu", "registers": {}})
        with self.assertRaises(DriverConfigError):
            validate_profile({"profile_id": "x", "display_name": "X", "family": "mcu",
                              "driver": "serial_json", "role": "XPTO"})


# ---------------------------------------------------------------------------
# Codificação/decodificação Modbus e termopar
# ---------------------------------------------------------------------------
class ModbusCodecTests(unittest.TestCase):
    def test_register_scaling_and_endianness(self):
        self.assertEqual(decode_registers([235], "int16", scale=0.1), (23.5, 235.0))
        self.assertEqual(decode_registers([0xFFFF], "int16")[0], -1.0)
        self.assertEqual(decode_registers([0xFFFF], "uint16")[0], 65535.0)
        self.assertEqual(decode_registers([0x0001, 0x0002], "int32", scale=0.1)[0], 0x00010002 * 0.1)
        self.assertEqual(decode_registers([0x0002, 0x0001], "int32", endianness="little")[0], 0x00010002)
        self.assertEqual(decode_registers([0x0102], "uint16", byte_order="little")[0], 0x0201)
        self.assertEqual(decode_registers([0xFFFE], "int16")[0], -2.0)
        self.assertEqual(register_count("int16"), 1)
        self.assertEqual(register_count("uint32"), 2)
        with self.assertRaises(DriverConfigError):
            register_count("float32")

        words = encode_value(123.4, "int16", scale=0.1)
        self.assertEqual(words, [1234])
        self.assertEqual(decode_registers(words, "int16", scale=0.1)[0], 123.4)
        words32 = encode_value(-5.5, "int32", scale=0.1, endianness="little")
        self.assertEqual(decode_registers(words32, "int32", scale=0.1, endianness="little")[0], -5.5)
        with self.assertRaises(ValueError):
            encode_value(50000.0, "int16")
        with self.assertRaises(ValueError):
            encode_value(150.0, "int16", vmax=100.0)
        self.assertEqual(modbus_crc16(bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x0A])), 0xCDC5)

    def test_thermocouple_validation(self):
        from forno_app.io.drivers.base import validate_thermocouple_reading

        validate_thermocouple_reading(SensorReading(temp_c=25.0), thermocouple_type="K",
                                      range_min_c=-50.0, range_max_c=1250.0)
        with self.assertRaises(DriverChannelError):
            validate_thermocouple_reading(SensorReading(temp_c=1300.0), thermocouple_type="K",
                                          range_min_c=-50.0, range_max_c=1250.0)
        with self.assertRaises(DriverChannelError):
            validate_thermocouple_reading(SensorReading(temp_c=25.0, fault="open"))
        with self.assertRaises(DriverChannelError):
            validate_thermocouple_reading(SensorReading(temp_c=25.0), thermocouple_type="Z")
        with self.assertRaises(DriverChannelError):
            validate_thermocouple_reading(SensorReading(temp_c=25.0), thermocouple_type="J",
                                          range_min_c=-50.0, range_max_c=1300.0)


# ---------------------------------------------------------------------------
# Modbus-RTU (Novus) — escala, retries/timeout, confirmação, papéis
# ---------------------------------------------------------------------------
class ModbusRTUDriverTests(unittest.TestCase):
    def _novus(self, role: str | None = None, **kwargs):
        fake = FakeModbusSlaveTransport(slave_id=1, regs={
            0: 235,      # PV 23.5 °C (scale 0.1)
            1: 850,      # SP 85.0 °C
            2: 0,
            3: 0,
            4: 0,
            5: 0,
            6: 0,        # status OK
            7: 0x0102,   # versão
        })
        sleeps: list[float] = []
        clock = [0.0]
        driver = create_driver(
            "novus_n1040",
            role=role,
            transport_factory=lambda: fake,
            clock_fn=lambda: clock[0],
            sleep_fn=lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s)),
            **kwargs,
        )
        return driver, fake, sleeps, clock

    def test_register_scaling_read_write_and_role_guards(self):
        driver, fake, sleeps, clock = self._novus()
        self.assertIsInstance(driver, ModbusRTUDriver)
        driver.connect()
        self.assertTrue(driver.connected)
        channels = driver.read_channels()
        self.assertAlmostEqual(channels["pv_control"].temp_c, 23.5, places=6)
        status = driver.read_status()
        self.assertTrue(status.comm_ok)
        self.assertEqual(status.register_map_version, "novus-n1040-1.0")
        self.assertEqual(status.firmware_version, "258")

        # FULL_LOOP: PID no controlador; escrita de duty bloqueada, SP permitido.
        with self.assertRaises(DriverWriteBlockedError):
            driver.set_output(50.0)
        driver.set_setpoint(120.5)
        self.assertEqual(fake.regs[1], 1205)

        # Escrita perigosa exige confirmação explícita.
        with self.assertRaises(DriverConfirmationRequired):
            driver.set_mode("manual", confirm=False)
        self.assertEqual(fake.regs[3], 0)
        driver.set_mode("manual", confirm=True)
        self.assertEqual(fake.regs[3], 1)
        with self.assertRaises(DriverConfirmationRequired):
            driver.set_alarm_limits(high=130.0, low=-5.0, confirm=False)
        driver.set_alarm_limits(high=130.0, low=-5.0, confirm=True)
        self.assertEqual(fake.regs[4], 1300)
        self.assertEqual(fake.regs[5], (-50) & 0xFFFF)

        # Sessão/reprodutibilidade.
        record = driver.session_record()
        self.assertEqual(record["driver_id"], "novus_n1040")
        self.assertEqual(record["role"], "FULL_LOOP")
        self.assertEqual(record["register_map_version"], "novus-n1040-1.0")
        self.assertEqual(len(record["config_hash"]), 64)
        self.assertEqual(record["config_hash"], driver.config_hash())

        # SUPERVISED_DUTY: duty escrito com limite de taxa (EEPROM) e sleep do limiter.
        sup, fake2, sleeps2, clock2 = self._novus(role="SUPERVISED_DUTY")
        sup.connect()
        self.assertEqual(len(fake2.writes), 2)  # status + versão no connect
        sup.set_output(35.0)
        self.assertEqual(fake2.regs[2], 35)
        self.assertEqual(len(fake2.writes), 3)
        sup.set_output(70.0)  # imediatamente após: throttle (crítico=False)
        self.assertEqual(fake2.regs[2], 35)
        self.assertEqual(sup.read_status().writes_throttled, 1)
        clock2[0] += 2.0
        sup.set_output(70.0)
        self.assertEqual(fake2.regs[2], 70)
        self.assertEqual(len(sleeps2), 0)
        sup.set_setpoint(90.0)  # crítico: espera o intervalo restante
        self.assertGreaterEqual(len(sleeps2), 1)
        self.assertAlmostEqual(fake2.regs[1], 900, places=0)

        # READ_ONLY_MONITOR: leitura permitida, qualquer escrita bloqueada.
        ro, fake3, _, _ = self._novus(role="READ_ONLY_MONITOR")
        ro.connect()
        self.assertAlmostEqual(ro.read_channels()["pv_control"].temp_c, 23.5)
        with self.assertRaises(DriverReadOnlyError):
            ro.set_setpoint(100.0)
        with self.assertRaises(DriverReadOnlyError):
            ro.set_output(10.0)
        with self.assertRaises(DriverReadOnlyError):
            ro.set_mode("auto", confirm=True)
        with self.assertRaises(DriverReadOnlyError):
            ro.set_alarm_limits(high=100.0, confirm=True)

    def test_timeout_retry_and_crc_errors(self):
        driver, fake, sleeps, _clock = self._novus(retries=1)
        driver.connect()
        fake.drop_reads = 1  # primeira tentativa estoura, a segunda responde
        ch = driver.read_channels()
        self.assertAlmostEqual(ch["pv_control"].temp_c, 23.5)
        self.assertEqual(driver.read_status().retry_count, 1)
        self.assertEqual(driver.read_status().timeout_errors, 1)
        self.assertGreaterEqual(sleeps[0], 0.049)

        # Timeout persistente esgota retries e levanta DriverTimeoutError.
        fake.drop_all = True
        before_retries = driver._retry_count
        with self.assertRaises(DriverTimeoutError):
            driver.read_channels()
        self.assertGreaterEqual(driver._timeout_errors, 3)
        self.assertEqual(driver._retry_count, before_retries + 1)

        # CRC inválido incrementa contador e falha com DriverProtocolError.
        drv2, fake2, _, _ = self._novus(retries=0)
        drv2.connect()
        fake2.corrupt_crc_reads = 1
        with self.assertRaises(DriverProtocolError):
            drv2.read_channels()
        self.assertEqual(drv2.read_status().crc_errors, 1)

    def test_comm_loss_puts_core_engine_in_fault_with_zero_duty(self):
        driver, fake, _, _ = self._novus(role="SUPERVISED_DUTY", retries=0)
        backend = DriverBackend(driver)
        backend.open()
        engine = ControlEngine(EngineConfig())
        profile = Profile(name="Teste comm", max_temp_c=120.0, segments=[
            Segment(name="Rampa", target_c=100.0, ramp_rate_c_h=600.0)
        ])
        start_pv = backend.read_temperature().temp_c
        engine.start(profile, start_pv)
        backend.write_heater(True)
        sample = engine.step(backend.read_temperature(), 1.0)
        self.assertEqual(sample.state, "RAMP")

        fake.drop_all = True
        try:
            reading = backend.read_temperature()
        except BackendError:
            reading = SensorReading(temp_c=math.nan, fault="comm")
        sample = engine.step(reading, 1.0)
        self.assertEqual(sample.state, "FAULT")
        self.assertEqual(sample.fault_code, "COMM_LOSS")
        self.assertEqual(sample.duty_pct, 0.0)
        self.assertFalse(sample.heater_on)
        # Fail-safe: backend fechado não derruba (e tenta zerar a saída).
        backend.close()
        self.assertFalse(backend.connected)


# ---------------------------------------------------------------------------
# Modbus-TCP (Watlow, 2 loops) + framing MBAP
# ---------------------------------------------------------------------------
class ModbusTCPDriverTests(unittest.TestCase):
    def test_mbap_two_loop_scaling_and_timeout(self):
        fake = FakeModbusTCPTransport(slave_id=3, regs={
            0: 475,   # PV1 475 °C (scale 1.0)
            1: 600,   # SP
            2: 500,   # out 50.0 %
            3: 460,   # PV2/pv_aux
            7: 0,     # status OK
            8: 0x0201,
        })
        driver = create_driver(
            "watlow_ezzone_pm",
            host="10.0.0.5",
            tcp_port=1502,
            slave_id=3,
            transport_factory=lambda: fake,
            retries=1,
            sleep_fn=lambda _s: None,
        )
        self.assertIsInstance(driver, ModbusTCPDriver)
        self.assertTrue(issubclass(TcpSocketTransport, Transport))
        driver.connect()
        self.assertTrue(driver.connected)
        channels = driver.read_channels()
        self.assertEqual(set(channels), {"pv_control", "pv_aux"})
        self.assertAlmostEqual(channels["pv_control"].temp_c, 475.0)
        self.assertAlmostEqual(channels["pv_aux"].temp_c, 460.0)
        caps = driver.capabilities()
        self.assertEqual(caps.transport, "modbus_tcp")
        self.assertEqual(caps.aux_channels, ("pv_aux",))
        record = driver.session_record()
        self.assertEqual(record["driver_id"], "watlow_ezzone_pm")
        self.assertEqual(record["role"], "FULL_LOOP")
        self.assertEqual(record["register_map_version"], "watlow-ez-pm-1.0")
        self.assertIn("10.0.0.5", record["device_id"])
        self.assertEqual(len(record["config_hash"]), 64)

        driver.set_setpoint(620.0)
        self.assertEqual(fake.regs[1], 620)
        with self.assertRaises(DriverWriteBlockedError):
            driver.set_output(20.0)

        # Timeout com retry: transaction ids avançam e erro sobe como DriverTimeoutError.
        fake.drop_all = True
        n_tx = len(fake.tx_ids)
        attempts_before = driver._timeout_errors
        with self.assertRaises(DriverTimeoutError):
            driver.read_channels()
        self.assertEqual(len(fake.tx_ids), n_tx + 2)
        self.assertGreaterEqual(driver._timeout_errors, attempts_before + 2)
        self.assertEqual(driver._retry_count, 1)

    def test_mbap_transaction_mismatch_is_protocol_error(self):
        class BadTxTransport(FakeModbusTCPTransport):
            def write(self, data: bytes) -> None:
                super().write(data)
                if self._buf:
                    # troca o transaction id do cabeçalho MBAP
                    self._buf[0] ^= 0xFF

        fake = BadTxTransport(slave_id=1, regs={0: 100})
        driver = create_driver("watlow_ezzone_pm", transport_factory=lambda: fake, retries=0)
        driver.connect()
        before = driver._framing_errors
        with self.assertRaises(DriverProtocolError):
            driver.read_channels()
        self.assertEqual(driver._framing_errors, before + 1)


# ---------------------------------------------------------------------------
# MCUs (JSON serial/TCP): ESP32, ESP32-S3, RP2040, AVR, STM32
# ---------------------------------------------------------------------------
class McuDriverTests(unittest.TestCase):
    def _mcu(self, profile_id: str, responder=None, role=None, **kwargs):
        fake = FakeJsonTransport(responder)
        sleeps: list[float] = []
        driver = create_driver(
            profile_id,
            role=role,
            transport_factory=lambda: fake,
            sleep_fn=lambda s: sleeps.append(s),
            **kwargs,
        )
        return driver, fake, sleeps

    def test_esp32_json_channels_duty_heartbeat_status_and_guards(self):
        driver, fake, _ = self._mcu("esp32")
        caps = driver.capabilities()
        self.assertEqual(caps.family, "mcu")
        self.assertEqual(caps.transport, "serial")
        self.assertEqual(caps.max_channels, 4)
        self.assertEqual(caps.local_watchdog_timeout_s, 2.0)
        self.assertGreaterEqual(caps.max_payload_bytes, 100)
        driver.connect()
        channels = driver.read_channels()
        self.assertEqual(set(channels), {"pv_control", "pv_aux", "pv_aux_2", "pv_load"})
        self.assertAlmostEqual(channels["pv_control"].temp_c, 120.5)
        self.assertAlmostEqual(channels["pv_aux"].temp_c, 118.0)

        # duty + heartbeat (watchdog local) na mesma transação lógica
        fake.requests.clear()
        driver.set_output(37.5)
        cmds = [r["cmd"] for r in fake.requests]
        self.assertEqual(cmds, ["duty", "ping"])
        self.assertAlmostEqual(fake.requests[0]["duty_pct"], 37.5)
        self.assertLessEqual(max(len(w.encode("utf-8")) for w in fake.writes), caps.max_payload_bytes or 10**9)

        # modo e alarme exigem confirmação explícita
        with self.assertRaises(DriverConfirmationRequired):
            driver.set_mode("manual", confirm=False)
        driver.set_mode("manual", confirm=True)
        self.assertEqual(fake.requests[-1]["cmd"], "mode")
        self.assertEqual(fake.requests[-1]["mode"], 1)
        with self.assertRaises(DriverConfirmationRequired):
            driver.set_alarm_limits(high=200.0, confirm=False)
        driver.set_alarm_limits(high=200.0, low=10.0, confirm=True)
        alarm_reqs = [r for r in fake.requests if r["cmd"] == "alarm"]
        self.assertEqual(alarm_reqs[-2]["high_c"], 200.0)
        self.assertEqual(alarm_reqs[-1]["low_c"], 10.0)

        status = driver.read_status()
        self.assertTrue(status.comm_ok)
        self.assertEqual(status.firmware_version, "esp32-fw-1.2.3")
        self.assertEqual(status.device_id, "esp32-abc")
        info = driver.test_communication()
        self.assertTrue(info["ok"])
        self.assertAlmostEqual(info["pv_c"], 120.5)
        self.assertEqual(info["firmware_version"], "esp32-fw-1.2.3")
        self.assertEqual(len(info["channels"]), 4)

        record = driver.session_record()
        self.assertEqual(record["driver_id"], "esp32")
        self.assertEqual(record["transport"], "serial")
        self.assertEqual(record["role"], "SUPERVISED_DUTY")
        self.assertEqual(record["register_map_version"], "mcu-json-1.0")
        self.assertEqual(len(record["config_hash"]), 64)

        # Sensor reportando falha estruturada
        def fault_responder(req):
            if req["cmd"] == "read":
                return {"id": req["id"], "ok": True,
                        "channels": {"tc0": {"fault": "open"}}}
            return default_mcu_responder(req)

        drv_fault, fake_fault, _ = self._mcu("esp32", fault_responder)
        drv_fault.connect()
        reading = drv_fault.read_channels()["pv_control"]
        self.assertEqual(reading.fault, "open")
        self.assertTrue(math.isnan(reading.temp_c))
        with self.assertRaises(DriverChannelError):
            drv_fault.validate_channels()

    def test_esp32_s3_full_loop_and_read_only_roles(self):
        driver, fake, _ = self._mcu("esp32_s3", host="127.0.0.1", tcp_port=8765)
        caps = driver.capabilities()
        self.assertEqual(caps.transport, "tcp")
        self.assertEqual(driver.role, DriverRole.FULL_LOOP)
        self.assertFalse(caps.supports_duty)
        self.assertTrue(caps.pid_in_driver)
        self.assertEqual(caps.local_watchdog_timeout_s, 5.0)
        driver.connect()
        with self.assertRaises(DriverWriteBlockedError):
            driver.set_output(50.0)
        fake.requests.clear()
        driver.set_setpoint(850.0)
        self.assertEqual(fake.requests[-1]["cmd"], "sp")
        self.assertAlmostEqual(fake.requests[-1]["sp_c"], 850.0)
        driver.heartbeat()
        self.assertEqual(fake.requests[-1]["cmd"], "ping")

        ro, fake_ro, _ = self._mcu("esp32_s3", role="READ_ONLY_MONITOR")
        ro.connect()
        self.assertAlmostEqual(ro.read_channels()["pv_control"].temp_c, 120.5)
        with self.assertRaises(DriverReadOnlyError):
            ro.set_setpoint(100.0)
        with self.assertRaises(DriverReadOnlyError):
            ro.set_output(10.0)
        with self.assertRaises(DriverReadOnlyError):
            ro.set_mode("auto", confirm=True)

    def test_avr_payload_limit_and_single_channel(self):
        driver, fake, _ = self._mcu("avr_atmega328p")
        caps = driver.capabilities()
        self.assertEqual(caps.max_payload_bytes, 96)
        self.assertEqual(caps.max_channels, 1)
        self.assertEqual(caps.aux_channels, ())
        self.assertFalse(caps.supports_alarm_limits)
        driver.connect()
        channels = driver.read_channels()
        self.assertEqual(set(channels), {"pv_control"})
        with self.assertRaises(DriverWriteBlockedError):
            driver.set_mode("manual", confirm=True)

        def huge_responder(req):
            return json.dumps({"id": req.get("id"), "ok": True, "pad": "x" * 140}) + "\n"

        drv_big, _fake_big, _ = self._mcu("avr_atmega328p", responder=lambda req: (None if False else None))
        drv_big._transport_factory = None  # não usar fábrica; injeta transporte diretamente
        big = FakeJsonTransport(lambda req: (huge_responder(req)).encode("utf-8"))
        drv_big._transport = big
        drv_big._connected = True
        with self.assertRaises(DriverProtocolError):
            drv_big.read_channels()
        self.assertGreaterEqual(drv_big._framing_errors, 1)

    def test_mcu_timeout_retry_invalid_json_wrong_id_and_retry_backoff(self):
        driver, fake, sleeps = self._mcu("rp2040", responder=lambda _req: None, retries=1)
        self.assertEqual(driver.capabilities().max_channels, 2)
        driver.connect()
        with self.assertRaises(DriverTimeoutError):
            driver.read_channels()
        self.assertEqual(driver._timeout_errors, 2)
        self.assertEqual(driver._retry_count, 1)
        self.assertEqual(len(sleeps), 1)
        self.assertGreaterEqual(sleeps[0], 0.049)

        drv_json, fake_json, _ = self._mcu("rp2040", responder=lambda _req: b"nao-e-json\n", retries=0)
        drv_json.connect()
        with self.assertRaises(DriverProtocolError):
            drv_json.read_channels()
        self.assertEqual(drv_json._framing_errors, 1)
        self.assertFalse(drv_json.read_status().comm_ok)

        def wrong_id(req):
            resp = default_mcu_responder(req)
            resp = dict(resp)
            resp["id"] = int(req.get("id", 0)) + 99
            return resp

        drv_id, _fake_id, _ = self._mcu("rp2350", responder=wrong_id, retries=0)
        self.assertEqual(drv_id.capabilities().max_channels, 4)
        drv_id.connect()
        with self.assertRaises(DriverProtocolError):
            drv_id.read_channels()
        self.assertEqual(drv_id._framing_errors, 1)

    def test_stm32_capabilities_and_validation(self):
        driver, fake, _ = self._mcu("stm32")
        caps = driver.capabilities()
        self.assertEqual(caps.max_channels, 3)
        self.assertEqual(caps.aux_channels, ("pv_aux", "pv_aux_2"))
        self.assertEqual(caps.local_watchdog_timeout_s, 1.5)
        self.assertTrue(caps.extra.get("can_gateway"))
        driver.connect()
        driver.validate_channels()  # 120.5 °C dentro da faixa e termopar K
        with self.assertRaises(DriverChannelError):
            driver.validate_channels(thermocouple_type="B")
        fake.responder = lambda req: (
            {"id": req["id"], "ok": True, "channels": {"tc0": 1500.0, "tc1": 20.0, "tc2": 20.0}}
            if req["cmd"] == "read" else default_mcu_responder(req)
        )
        with self.assertRaises(DriverChannelError):
            driver.validate_channels()


# ---------------------------------------------------------------------------
# Simulação e replay HIL determinístico
# ---------------------------------------------------------------------------
class SimulationAndReplayDriverTests(unittest.TestCase):
    def test_simulated_furnace_driver_and_backend_adapter(self):
        driver = SimulatedFurnaceDriver()
        caps = driver.capabilities()
        self.assertTrue(caps.simulation)
        self.assertEqual(caps.aux_channels, ("pv_aux",))
        backend = DriverBackend(driver)
        backend.open()
        self.assertTrue(backend.connected)
        self.assertTrue(backend.is_simulated)
        self.assertTrue(backend.supports_average_duty)
        self.assertIsNotNone(backend.furnace)
        backend.write_duty(100.0)
        backend.tick(10.0)
        channels = backend.read_channels()
        self.assertGreater(channels["pv_control"].temp_c, 25.0)
        self.assertGreaterEqual(channels["pv_aux"].temp_c, channels["pv_control"].temp_c)
        info = backend.test_communication()
        self.assertTrue(info["ok"])
        self.assertEqual(info["device_id"], "simulated-furnace")
        backend.close()
        self.assertEqual(driver.duty_pct, 0.0)

        full = SimulatedFurnaceDriver(role=DriverRole.FULL_LOOP)
        self.assertFalse(full.capabilities().supports_duty)
        full.connect()
        with self.assertRaises(DriverWriteBlockedError):
            full.set_output(50.0)

    def test_hil_replay_is_deterministic_with_aux_and_fault(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "bancada.csv"
            csv_path.write_text(
                "timestamp_iso,elapsed_s,state,seg_idx,sp_c,pv_c,duty_pct,fault_code,pv_aux_c\n"
                "2026-01-01T00:00:00+00:00,0,SOAK,1,900,890,40,,875\n"
                "2026-01-01T00:00:10+00:00,10,SOAK,1,900,900,35,,880\n"
                "2026-01-01T00:00:20+00:00,20,SOAK,1,900,905,30,,885\n",
                encoding="utf-8",
            )

            def run_snapshot(loop: bool):
                drv = HilReplayDriver(csv_path=csv_path, speed=2.0, loop=loop)
                drv.connect()
                trace = []
                for _ in range(5):
                    ch = drv.read_channels()
                    trace.append((round(ch["pv_control"].temp_c, 3), round(ch["pv_aux"].temp_c, 3)))
                    drv.advance(10.0)  # 20 s de bancada por passo
                return drv, trace

            drv_a, trace_a = run_snapshot(loop=True)
            drv_b, trace_b = run_snapshot(loop=True)
            self.assertEqual(trace_a, trace_b)  # determinístico
            self.assertEqual(trace_a[0], (890.0, 875.0))
            self.assertEqual(trace_a[1], (905.0, 885.0))
            self.assertEqual(trace_a[2][0], 890.0)  # loop voltou ao início
            self.assertTrue(drv_a.session_record()["driver_id"] == "hil_replay")
            self.assertFalse(drv_a.capabilities().supports_setpoint)

            drv_nl, trace_nl = run_snapshot(loop=False)
            self.assertEqual(trace_nl[-1], (905.0, 885.0))  # fica na última linha
            self.assertTrue(drv_nl.ended)

        # Perfil embarcado aponta para o CSV de exemplo e funciona via DriverBackend.
        backend = DriverBackend(create_driver("hil_replay"))
        backend.open()
        self.assertTrue(backend.is_simulated)
        backend.tick(5.0)
        first = backend.read_temperature()
        self.assertTrue(math.isfinite(first.temp_c))
        info = backend.test_communication()
        self.assertTrue(info["ok"])
        self.assertIn("hil_replay_exemplo.csv", info["device_id"])
        backend.close()

    def test_hil_replay_fault_mapping_and_bad_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "falha.csv"
            csv_path.write_text(
                "elapsed_s,pv_c,fault_code\n0,25,SENSOR_OPEN\n1,26,\n",
                encoding="utf-8",
            )
            drv = HilReplayDriver(csv_path=csv_path)
            drv.connect()
            reading = drv.read_channels()["pv_control"]
            self.assertEqual(reading.fault, "open")
            self.assertTrue(math.isnan(reading.temp_c))
            drv.advance(1.0)
            reading = drv.read_channels()["pv_control"]
            self.assertIsNone(reading.fault)
            self.assertAlmostEqual(reading.temp_c, 26.0)

            bad = Path(tmp) / "sem_pv.csv"
            bad.write_text("elapsed_s,outra\n0,1\n", encoding="utf-8")
            with self.assertRaises(DriverConfigError):
                HilReplayDriver(csv_path=bad).connect()
            with self.assertRaises(DriverConfigError):
                HilReplayDriver(csv_path=Path(tmp) / "nao_existe.csv").connect()


# ---------------------------------------------------------------------------
# Integração com o worker (JSON de sessão e FULL_LOOP)
# ---------------------------------------------------------------------------
class WorkerDriverIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from forno_app.ui.worker import EngineWorker

            self.EngineWorker = EngineWorker
        except Exception as exc:  # pragma: no cover - ambiente sem PySide6
            self.skipTest(f"PySide6 indisponível: {exc}")

    def test_worker_writes_hardware_session_json_and_full_loop_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            worker = self.EngineWorker(
                EngineConfig(),
                tmp_path / "logs",
                tmp_path / "session_state.json",
            )
            backend = DriverBackend(create_driver("simulated_furnace"))
            worker._handle_connect(backend)
            session_path = tmp_path / "hardware_session.json"
            self.assertTrue(session_path.is_file())
            data = json.loads(session_path.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], 1)
            self.assertEqual(data["driver_id"], "simulated_furnace")
            self.assertEqual(data["transport"], "simulation")
            self.assertEqual(data["role"], "SUPERVISED_DUTY")
            self.assertEqual(data["register_map_version"], "sim-1.0")
            self.assertEqual(len(data["config_hash"]), 64)
            self.assertIsInstance(data["capabilities"], dict)
            self.assertEqual(data["capabilities"]["control_channel"], "pv_control")
            worker._close_backend()

            # Saída em FULL_LOOP envia SP ao MCU/controlador em vez de duty.
            fake = FakeJsonTransport()
            driver = create_driver("esp32_s3", role="FULL_LOOP", transport_factory=lambda: fake)
            backend2 = DriverBackend(driver)
            backend2.open()
            worker._backend = backend2
            sample = TelemetrySample(
                timestamp_iso="2026-01-01T00:00:00.000+00:00",
                elapsed_s=1.0, state="RAMP", seg_idx=0, sp_c=850.0, pv_c=500.0,
                duty_pct=50.0, fault_code="",
            )
            worker._apply_output(backend2, sample)
            self.assertEqual(fake.requests[-1]["cmd"], "sp")
            self.assertAlmostEqual(fake.requests[-1]["sp_c"], 850.0)
            backend2.close()

            # Em SUPERVISED_DUTY o adaptador envia duty ao driver.
            fake2 = FakeJsonTransport()
            driver2 = create_driver("esp32", role="SUPERVISED_DUTY", transport_factory=lambda: fake2)
            backend3 = DriverBackend(driver2)
            backend3.open()
            sample2 = TelemetrySample(
                timestamp_iso="2026-01-01T00:00:00.000+00:00",
                elapsed_s=1.0, state="RAMP", seg_idx=0, sp_c=850.0, pv_c=500.0,
                duty_pct=42.0, fault_code="",
            )
            worker._apply_output(backend3, sample2)
            self.assertEqual(fake2.requests[0]["cmd"], "duty")
            self.assertAlmostEqual(fake2.requests[0]["duty_pct"], 42.0)
            self.assertEqual(fake2.requests[-1]["cmd"], "ping")
            self.assertFalse(backend3.full_loop)
            backend3.close()
            worker._close_backend()


if __name__ == "__main__":
    unittest.main()
