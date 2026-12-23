"""Testes de sinalização física/lógica: LEDs, baliza, buzzer, bancada e UI."""

from __future__ import annotations

import json
import os
import struct
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from forno_app.core.engine import EngineConfig, TelemetrySample
from forno_app.core.safety import SensorReading
from forno_app.core.signaling import (
    DEFAULT_SIGNAL_BITS,
    OFF_SIGNAL,
    SignalCommand,
    automatic_signal_for_sample,
    signal_for_alert,
    silence_signal,
)
from forno_app.io.backend import BackendError
from forno_app.io.drivers import (
    DriverBackend,
    DriverReadOnlyError,
    DriverRole,
    DriverWriteBlockedError,
    SimulatedFurnaceDriver,
    create_driver,
    load_profiles,
    modbus_crc16,
)
from forno_app.io.drivers.transports import Transport
from forno_app.io.serial_modbus import SerialModbusBackend
from forno_app.io.signal_bench import BENCH_SEQUENCE, run_signal_sequence

try:
    from PySide6.QtWidgets import QApplication

    _HAS_QT = True
except Exception:  # pragma: no cover - ambiente sem PySide6
    QApplication = None  # type: ignore[assignment]
    _HAS_QT = False


def _wait(app, condition, timeout: float = 4.0, step: float = 0.01) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(step)
    app.processEvents()
    return bool(condition())


# ---------------------------------------------------------------------------
# Transportes falsos
# ---------------------------------------------------------------------------
class FakeModbusSlave(Transport):
    """Escravo Modbus-RTU em memória (lê/escreve registradores e registra escritas)."""

    def __init__(self, slave_id: int = 1, regs: dict[int, int] | None = None) -> None:
        self.slave_id = slave_id
        self.regs: dict[int, int] = dict(regs or {})
        self.writes: list[bytes] = []
        self._open = False
        self._buf = bytearray()

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def write(self, data: bytes) -> None:
        self.writes.append(bytes(data))
        if len(data) < 4:
            return
        payload, crc = data[:-2], struct.unpack("<H", data[-2:])[0]
        if modbus_crc16(payload) != crc:
            return
        slave, func = payload[0], payload[1]
        if slave != self.slave_id:
            return
        if func in (3, 4):
            addr, count = struct.unpack(">HH", payload[2:6])
            vals = [int(self.regs.get(addr + i, 0)) & 0xFFFF for i in range(count)]
            body = bytes([slave, func, 2 * count]) + struct.pack(">" + "H" * count, *vals)
            self._buf = bytearray(body + struct.pack("<H", modbus_crc16(body)))
        elif func == 6:
            addr, value = struct.unpack(">HH", payload[2:6])
            self.regs[addr] = value
            self._buf = bytearray(data)
        else:
            body = bytes([slave, func | 0x80, 0x01])
            self._buf = bytearray(body + struct.pack("<H", modbus_crc16(body)))

    def read(self, size: int) -> bytes:
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    def readline(self, max_bytes: int = 4096) -> bytes:
        out = bytes(self._buf)
        self._buf.clear()
        return out

    def reset_input_buffer(self) -> None:
        self._buf.clear()


class FakeJsonTransport(Transport):
    """Transporte JSON em memória: responde ``ok`` e guarda os pedidos decodificados."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self._open = False
        self._buf = bytearray()

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def write(self, data: bytes) -> None:
        line = data.decode("utf-8").strip()
        if not line:
            return
        req = json.loads(line)
        self.requests.append(req)
        resp = {"id": req.get("id"), "ok": True}
        self._buf = bytearray(json.dumps(resp).encode("utf-8") + b"\n")

    def read(self, size: int) -> bytes:
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    def readline(self, max_bytes: int = 4096) -> bytes:
        idx = self._buf.find(b"\n")
        if idx >= 0:
            out = bytes(self._buf[: idx + 1])
            del self._buf[: idx + 1]
            return out
        out = bytes(self._buf)
        self._buf.clear()
        return out

    def reset_input_buffer(self) -> None:
        self._buf.clear()


class FakeSerial:
    def __init__(self) -> None:
        self.is_open = True
        self.written: list[bytes] = []
        self.responses: list[bytes] = []

    def reset_input_buffer(self) -> None:
        pass

    def write(self, data: bytes) -> None:
        self.written.append(bytes(data))

    def flush(self) -> None:
        pass

    def read(self, size: int) -> bytes:
        if not self.responses:
            return b""
        resp = self.responses.pop(0)
        out = resp[:size]
        rest = resp[size:]
        if rest:
            self.responses.insert(0, rest)
        return out

    def close(self) -> None:
        self.is_open = False


def _frame(payload: bytes) -> bytes:
    return payload + struct.pack("<H", modbus_crc16(payload))


# ---------------------------------------------------------------------------
# Lógica pura
# ---------------------------------------------------------------------------
class SignalingCoreTests(unittest.TestCase):
    def test_patterns_drive_leds_beacon_and_buzzer(self) -> None:
        self.assertEqual(
            DEFAULT_SIGNAL_BITS,
            {"led_red": 0, "led_amber": 1, "led_green": 2, "beacon": 3, "buzzer": 4},
        )
        danger = signal_for_alert("danger")
        self.assertEqual(danger.mode, "danger")
        self.assertTrue(danger.led_red)
        self.assertFalse(danger.led_amber)
        self.assertFalse(danger.led_green)
        self.assertEqual(danger.leds, ("red",))
        self.assertTrue(danger.buzzer)
        self.assertEqual(danger.beacon, "red")
        self.assertEqual(danger.bitmask(), 1 | 8 | 16)
        wire = danger.to_wire()
        self.assertEqual(wire["mode"], 3)
        self.assertEqual(wire["led_red"], 1)
        self.assertEqual(wire["led_amber"], 0)
        self.assertEqual(wire["led_green"], 0)
        self.assertEqual(wire["beacon"], 3)
        self.assertEqual(wire["buzzer"], 1)
        self.assertIn("LED vermelho", danger.label_pt())

        warning = signal_for_alert("warning")
        self.assertTrue(warning.led_amber)
        self.assertFalse(warning.led_red)
        self.assertEqual(warning.beacon, "amber")
        self.assertEqual(warning.bitmask(), 2 | 8 | 16)
        self.assertIn("LED laranja", warning.label_pt())

        notice = signal_for_alert("notice")
        self.assertTrue(notice.led_green)
        self.assertFalse(notice.led_red or notice.led_amber)
        self.assertEqual(notice.beacon, "green")
        self.assertEqual(notice.bitmask(), 4 | 8 | 16)
        self.assertIn("LED verde", notice.label_pt())

        # Operação normal e pausa: indicação visual silenciosa (sem buzzer).
        run = signal_for_alert("run", buzzer=True)
        self.assertEqual(run.mode, "run")
        self.assertTrue(run.led_green)
        self.assertFalse(run.led_red or run.led_amber)
        self.assertFalse(run.buzzer)
        self.assertEqual(run.beacon, "green")
        self.assertEqual(run.bitmask(), 4 | 8)
        self.assertEqual(run.mode_code, 1)
        self.assertIn("LED verde", run.label_pt())

        hold = signal_for_alert("hold", buzzer=True)
        self.assertEqual(hold.mode, "hold")
        self.assertTrue(hold.led_amber)
        self.assertFalse(hold.led_red or hold.led_green)
        self.assertFalse(hold.buzzer)
        self.assertEqual(hold.beacon, "amber")
        self.assertEqual(hold.bitmask(), 2 | 8)
        self.assertEqual(hold.mode_code, 2)
        self.assertIn("LED laranja", hold.label_pt())

        # Silenciar um modo já silencioso preserva o LED correspondente.
        self.assertEqual(silence_signal("run"), run)
        self.assertEqual(silence_signal("hold"), hold)

        self.assertEqual(signal_for_alert("off"), OFF_SIGNAL)
        self.assertFalse(OFF_SIGNAL.active)
        self.assertEqual(OFF_SIGNAL.bitmask(), 0)
        with self.assertRaises(ValueError):
            signal_for_alert("inexistente")
        with self.assertRaises(ValueError):
            SignalCommand(mode="xpto")

    def test_silence_keeps_led_and_beacon_and_turns_off_buzzer(self) -> None:
        # Perigo: LED vermelho + baliza vermelha permanecem, apenas buzzer silencia.
        d = silence_signal("danger")
        self.assertEqual(d.mode, "danger")
        self.assertFalse(d.buzzer)
        self.assertTrue(d.led_red)
        self.assertEqual(d.beacon, "red")
        self.assertEqual(d.bitmask(), 1 | 8)
        # Aviso: LED laranja + baliza âmbar permanecem.
        w = silence_signal("warning")
        self.assertFalse(w.buzzer)
        self.assertTrue(w.led_amber)
        self.assertFalse(w.led_red or w.led_green)
        self.assertEqual(w.beacon, "amber")
        self.assertEqual(w.bitmask(), 2 | 8)
        # Conclusão/informação é momentânea: silenciar apaga tudo.
        n = silence_signal("notice")
        self.assertEqual(n, OFF_SIGNAL)
        self.assertFalse(n.active)
        self.assertEqual(n.bitmask(), 0)

    def test_automatic_signal_mapping_from_telemetry(self) -> None:
        self.assertEqual(
            automatic_signal_for_sample(state="FAULT", fault_code="OVERTEMP"),
            ("FAULT:OVERTEMP", "danger"),
        )
        self.assertEqual(
            automatic_signal_for_sample(state="HOLD", guard_action="HOLD_SOAK", alarm_codes="DEVIATION_CRIT"),
            ("GUARD:HOLD_SOAK:DEVIATION_CRIT", "warning"),
        )
        self.assertEqual(
            automatic_signal_for_sample(state="RAMP", guard_action="NOTIFY_AUDIO_CMD", alarm_codes="DEVIATION_WARN"),
            ("GUARD:NOTIFY_AUDIO_CMD:DEVIATION_WARN", "warning"),
        )
        self.assertEqual(
            automatic_signal_for_sample(state="DONE", event="profile_complete", profile_name="P1"),
            ("DONE:P1", "notice"),
        )
        # Execução normal acende o verde sem buzzer; pausa usa laranja silencioso.
        for state in ("RAMP", "SOAK", "COOL"):
            with self.subTest(state=state):
                self.assertEqual(automatic_signal_for_sample(state=state), ("RUN", "run"))
        self.assertEqual(automatic_signal_for_sample(state="HOLD"), ("HOLD", "hold"))
        # Conclusão permanece verde (sem buzzer) após a rajada de notice.
        self.assertEqual(
            automatic_signal_for_sample(state="DONE", profile_name="P1"),
            ("DONE_HOLD:P1", "run"),
        )
        self.assertEqual(automatic_signal_for_sample(state="IDLE"), ("", "off"))


# ---------------------------------------------------------------------------
# Drivers e protocolos
# ---------------------------------------------------------------------------
class DriverSignalingTests(unittest.TestCase):
    def test_all_mcu_json_profiles_expose_led_fields(self) -> None:
        profiles = load_profiles()
        for pid in ("esp32", "esp32_s3", "rp2040", "rp2350", "avr_atmega328p", "stm32"):
            with self.subTest(profile=pid):
                prof = profiles[pid]
                self.assertTrue(prof.capabilities().supports_signaling)
                conf = prof.json_map["set_signaling"]
                self.assertEqual(conf["cmd"], "signal")
                for key in ("led_red_field", "led_amber_field", "led_green_field"):
                    self.assertTrue(conf.get(key))
        self.assertTrue(profiles["simulated_furnace"].capabilities().supports_signaling)
        self.assertTrue(profiles["esp32_modbus"].capabilities().supports_signaling)
        self.assertFalse(profiles["modbus_generic"].capabilities().supports_signaling)
        self.assertFalse(profiles["novus_n1040"].capabilities().supports_signaling)

    def test_simulated_driver_records_signal_history_and_failsafe(self) -> None:
        driver = SimulatedFurnaceDriver()
        self.assertTrue(driver.capabilities().supports_signaling)
        with self.assertRaises(Exception):
            driver.write_signaling(signal_for_alert("danger"))  # desconectado
        driver.connect()
        commands = [
            signal_for_alert("danger"),
            silence_signal("danger"),
            signal_for_alert("warning"),
            OFF_SIGNAL,
        ]
        for cmd in commands:
            driver.write_signaling(cmd)
        self.assertEqual(driver.signal_history, commands)
        self.assertEqual(driver.signal, OFF_SIGNAL)
        driver.write_signaling(signal_for_alert("notice"))
        driver.disconnect()
        self.assertEqual(driver.signal, OFF_SIGNAL)
        self.assertEqual(driver.duty_pct, 0.0)

        ro = SimulatedFurnaceDriver(role=DriverRole.READ_ONLY_MONITOR)
        ro.connect()
        with self.assertRaises(DriverReadOnlyError):
            ro.write_signaling(signal_for_alert("danger"))

    def test_driver_backend_routes_signaling_and_rejects_unsupported(self) -> None:
        sim = SimulatedFurnaceDriver()
        backend = DriverBackend(sim)
        self.assertTrue(backend.supports_signaling)
        backend.open()
        backend.write_signaling(signal_for_alert("notice"))
        self.assertEqual(sim.signal.mode, "notice")
        self.assertTrue(sim.signal.led_green)
        backend.close()

        unsupported = DriverBackend(create_driver("modbus_generic"))
        self.assertFalse(unsupported.supports_signaling)
        with self.assertRaises(BackendError):
            unsupported.write_signaling(signal_for_alert("danger"))

    def test_mcu_json_sends_led_beacon_and_buzzer_fields(self) -> None:
        fake = FakeJsonTransport()
        driver = create_driver("esp32", transport_factory=lambda: fake)
        driver.connect()
        driver.write_signaling(signal_for_alert("danger"))
        req = fake.requests[-1]
        self.assertEqual(req["cmd"], "signal")
        self.assertEqual(req["mode"], 3)
        self.assertEqual(req["buzzer"], 1)
        self.assertEqual(req["beacon"], 3)
        self.assertEqual(req["led_red"], 1)
        self.assertEqual(req["led_amber"], 0)
        self.assertEqual(req["led_green"], 0)

        driver.write_signaling(silence_signal("danger"))
        req = fake.requests[-1]
        self.assertEqual(req["mode"], 3)
        self.assertEqual(req["buzzer"], 0)
        self.assertEqual(req["beacon"], 3)
        self.assertEqual(req["led_red"], 1)

        driver.write_signaling(signal_for_alert("warning"))
        req = fake.requests[-1]
        self.assertEqual(req["led_amber"], 1)
        self.assertEqual(req["led_red"], 0)
        self.assertEqual(req["beacon"], 2)

        driver.write_signaling(signal_for_alert("notice"))
        req = fake.requests[-1]
        self.assertEqual(req["led_green"], 1)
        self.assertEqual(req["beacon"], 1)
        self.assertEqual((req["mode"], req["buzzer"]), (1, 1))

        # Operação normal/pausa usam os mesmos códigos de cor do firmware,
        # porém silenciosos e com os LEDs correspondentes acesos.
        driver.write_signaling(signal_for_alert("run"))
        req = fake.requests[-1]
        self.assertEqual(
            (req["mode"], req["buzzer"], req["beacon"], req["led_red"], req["led_amber"], req["led_green"]),
            (1, 0, 1, 0, 0, 1),
        )
        driver.write_signaling(signal_for_alert("hold"))
        req = fake.requests[-1]
        self.assertEqual(
            (req["mode"], req["buzzer"], req["beacon"], req["led_red"], req["led_amber"], req["led_green"]),
            (2, 0, 2, 0, 1, 0),
        )

        driver.write_signaling(OFF_SIGNAL)
        req = fake.requests[-1]
        self.assertEqual(
            (req["mode"], req["buzzer"], req["beacon"], req["led_red"], req["led_amber"], req["led_green"]),
            (0, 0, 0, 0, 0, 0),
        )

        ro = create_driver("esp32", role="READ_ONLY_MONITOR", transport_factory=lambda: FakeJsonTransport())
        ro.connect()
        with self.assertRaises(DriverReadOnlyError):
            ro.write_signaling(signal_for_alert("danger"))

    def test_modbus_esp32_profile_commands_leds_beacon_buzzer_and_duty(self) -> None:
        fake = FakeModbusSlave(regs={0: 8505, 1: 0})
        clock = [0.0]
        driver = create_driver(
            "esp32_modbus",
            transport_factory=lambda: fake,
            clock_fn=lambda: clock[0],
        )
        driver.connect()
        caps = driver.capabilities()
        self.assertTrue(caps.supports_signaling)
        self.assertTrue(caps.supports_duty)
        self.assertEqual(driver.read_channels()["pv_control"].temp_c, 850.5)

        # Duty 0..100 % -> registro 2 (0..1000 por mil). Escritas de duty são
        # limitadas a write_rate_limit_hz (10 Hz): avança o relógio entre elas.
        driver.set_output(0.0)
        self.assertEqual(fake.regs[2], 0)
        clock[0] += 0.2
        driver.set_output(50.0)
        self.assertEqual(fake.regs[2], 500)
        clock[0] += 0.2
        driver.set_output(100.0)
        self.assertEqual(fake.regs[2], 1000)

        # Sinalização -> registro 1 (máscara de bits dos LEDs/baliza/buzzer).
        driver.write_signaling(signal_for_alert("danger"))
        self.assertEqual(fake.regs[1], 25)
        driver.write_signaling(silence_signal("danger"))
        self.assertEqual(fake.regs[1], 9)
        driver.write_signaling(signal_for_alert("warning"))
        self.assertEqual(fake.regs[1], 26)
        driver.write_signaling(signal_for_alert("notice"))
        self.assertEqual(fake.regs[1], 28)
        driver.write_signaling(OFF_SIGNAL)
        self.assertEqual(fake.regs[1], 0)
        # Escrita 0x06 no endereço 1, eco exato (CRC válido).
        signal_frames = [w for w in fake.writes if len(w) == 8 and w[1] == 0x06 and w[2:4] == b"\x00\x01"]
        self.assertGreaterEqual(len(signal_frames), 5)
        for frame in signal_frames:
            self.assertEqual(modbus_crc16(frame[:-2]), struct.unpack("<H", frame[-2:])[0])

        # Registro de status inválido -> falha tipada.
        fake.regs[1] = 1
        self.assertEqual(driver.read_channels()["pv_control"].fault, "open")
        fake.regs[1] = 2
        self.assertEqual(driver.read_channels()["pv_control"].fault, "short")
        fake.regs[1] = 3
        reading = driver.read_channels()["pv_control"]
        self.assertEqual(reading.fault, "range")
        self.assertTrue(reading.temp_c != reading.temp_c or reading.fault == "range")

        # Somente leitura não comanda sinalizadores.
        ro = create_driver("esp32_modbus", role="READ_ONLY_MONITOR", transport_factory=lambda: FakeModbusSlave())
        ro.connect()
        with self.assertRaises(DriverReadOnlyError):
            ro.write_signaling(signal_for_alert("danger"))

        generic = create_driver("modbus_generic", transport_factory=lambda: FakeModbusSlave())
        generic.connect()
        with self.assertRaises(DriverWriteBlockedError):
            generic.write_signaling(signal_for_alert("danger"))

    def test_legacy_serial_modbus_signaling_bitmask(self) -> None:
        backend = SerialModbusBackend(port="/dev/fake", slave_id=1, retries=0)
        fake = FakeSerial()
        backend._serial = fake
        cmd = signal_for_alert("warning")
        req = struct.pack(">BBHH", 1, 0x06, 0x0001, cmd.bitmask())
        fake.responses.append(_frame(req))
        backend.write_signaling(cmd)
        self.assertEqual(fake.written[-1], _frame(req))
        self.assertTrue(backend.supports_signaling)

    def test_cli_bench_sequence_exercises_leds_beacon_and_buzzer(self) -> None:
        driver = SimulatedFurnaceDriver()
        driver.connect()
        logs: list[str] = []
        emitted = run_signal_sequence(
            driver,
            sleep_fn=lambda _s: None,
            scale=0.0,
            out=logs.append,
        )
        self.assertEqual(len(emitted), len(BENCH_SEQUENCE) + 1)
        modes = [(c.mode, c.buzzer, c.beacon, c.leds) for c in emitted]
        self.assertEqual(
            modes,
            [
                ("danger", True, "red", ("red",)),
                ("danger", False, "red", ("red",)),
                ("off", False, "off", ()),
                ("warning", True, "amber", ("amber",)),
                ("off", False, "off", ()),
                ("notice", True, "green", ("green",)),
                ("off", False, "off", ()),
                ("off", False, "off", ()),
            ],
        )
        self.assertEqual(driver.signal_history, emitted)
        joined = "\n".join(logs)
        self.assertIn("LEDs(verde=0,laranja=0,vermelho=1)", joined)
        self.assertIn("LEDs(verde=1,laranja=0,vermelho=0)", joined)


# ---------------------------------------------------------------------------
# Worker: lógica de alarme -> sinalização física com prioridade e silenciamento
# ---------------------------------------------------------------------------
class WorkerSignalingTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from forno_app.ui.worker import EngineWorker

            self.EngineWorker = EngineWorker
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"PySide6 indisponível: {exc}")

    def _sample(self, **kwargs) -> TelemetrySample:
        base = dict(
            timestamp_iso="2026-01-01T00:00:00.000+00:00",
            elapsed_s=1.0,
            state="IDLE",
            seg_idx=0,
            sp_c=25.0,
            pv_c=25.0,
            duty_pct=0.0,
            fault_code="",
        )
        base.update(kwargs)
        return TelemetrySample(**base)

    def test_worker_test_patterns_priority_silence_and_disconnect(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            worker = self.EngineWorker(EngineConfig(), root / "logs", root / "session_state.json")
            events: list[tuple[SignalCommand, bool, str]] = []
            worker.signalChanged.connect(lambda cmd, sent, detail: events.append((cmd, sent, detail)))
            driver = SimulatedFurnaceDriver()
            backend = DriverBackend(driver)
            worker._handle_connect(backend)
            self.assertTrue(worker._backend is backend)
            self.assertEqual(driver.signal, OFF_SIGNAL)

            # Ciclo ativo normal: LED verde + baliza, buzzer silenciado.
            worker._update_signal_from_sample(self._sample(state="RAMP"))
            self.assertEqual(driver.signal.mode, "run")
            self.assertTrue(driver.signal.led_green)
            self.assertFalse(driver.signal.led_red or driver.signal.led_amber)
            self.assertFalse(driver.signal.buzzer)
            self.assertEqual(driver.signal.beacon, "green")
            # Pausa sem guarda: laranja silencioso.
            worker._update_signal_from_sample(self._sample(state="HOLD"))
            self.assertEqual(driver.signal.mode, "hold")
            self.assertTrue(driver.signal.led_amber)
            self.assertFalse(driver.signal.led_green or driver.signal.led_red)
            self.assertFalse(driver.signal.buzzer)
            self.assertEqual(driver.signal.beacon, "amber")
            # Volta a executar: verde novamente.
            worker._update_signal_from_sample(self._sample(state="SOAK"))
            self.assertEqual(driver.signal.mode, "run")
            self.assertTrue(driver.signal.led_green)

            # Teste de bancada sobrepõe temporariamente a operação normal;
            # ao desligar o teste, o verde da operação é restaurado.
            worker._handle_test_signal("danger")
            self.assertEqual(driver.signal.mode, "danger")
            self.assertTrue(driver.signal.buzzer)
            # Se o operador silenciar o teste, mudanças de estado silenciosas
            # (run/hold) não podem fazer o buzzer do teste soar de novo.
            worker._handle_ack_signal()
            self.assertEqual(driver.signal.mode, "danger")
            self.assertFalse(driver.signal.buzzer)
            worker._update_signal_from_sample(self._sample(state="HOLD"))
            self.assertEqual(driver.signal.mode, "danger")
            self.assertFalse(driver.signal.buzzer)
            worker._update_signal_from_sample(self._sample(state="RAMP"))
            self.assertEqual(driver.signal.mode, "danger")
            self.assertFalse(driver.signal.buzzer)
            worker._handle_test_signal("off")
            self.assertEqual(driver.signal.mode, "run")
            self.assertTrue(driver.signal.led_green)
            self.assertFalse(driver.signal.buzzer)
            worker._update_signal_from_sample(self._sample(state="SOAK"))
            self.assertEqual(driver.signal.mode, "run")
            # Em IDLE os sinalizadores ficam apagados; segue o teste da bancada.
            worker._update_signal_from_sample(self._sample(state="IDLE"))
            self.assertEqual(driver.signal, OFF_SIGNAL)

            # Padrão de bancada: LEDs + baliza + buzzer.
            worker._handle_test_signal("danger")
            self.assertEqual(driver.signal.mode, "danger")
            self.assertTrue(driver.signal.buzzer)
            self.assertTrue(driver.signal.led_red)
            self.assertEqual(driver.signal.beacon, "red")
            self.assertTrue(events[-1][1])  # enviado ao hardware simulado
            self.assertIn("enviado ao hardware", events[-1][2])

            # Silenciar: buzzer desliga, LED vermelho e baliza permanecem.
            worker._handle_ack_signal()
            self.assertFalse(driver.signal.buzzer)
            self.assertTrue(driver.signal.led_red)
            self.assertEqual(driver.signal.beacon, "red")

            # Novo teste recoloca o buzzer; depois aviso e conclusão trocam o LED.
            worker._handle_test_signal("warning")
            self.assertTrue(driver.signal.buzzer)
            self.assertTrue(driver.signal.led_amber)
            self.assertFalse(driver.signal.led_red)
            self.assertEqual(driver.signal.beacon, "amber")
            worker._handle_test_signal("notice")
            self.assertTrue(driver.signal.led_green)
            self.assertEqual(driver.signal.beacon, "green")
            worker._handle_test_signal("off")
            self.assertEqual(driver.signal, OFF_SIGNAL)

            # Alarme real tem prioridade sobre o teste de bancada.
            worker._handle_test_signal("notice")
            worker._update_signal_from_sample(
                self._sample(state="FAULT", fault_code="OVERTEMP")
            )
            self.assertEqual(driver.signal.mode, "danger")
            self.assertTrue(driver.signal.led_red)
            self.assertTrue(driver.signal.buzzer)
            self.assertEqual(worker._test_signal_key, "")
            worker._handle_test_signal("notice")
            self.assertEqual(driver.signal.mode, "danger")
            self.assertTrue(driver.signal.led_red)

            # Silenciar perigo mantém LED vermelho + baliza; resetar apaga.
            worker._handle_ack_signal()
            self.assertFalse(driver.signal.buzzer)
            self.assertTrue(driver.signal.led_red)
            self.assertEqual(driver.signal.beacon, "red")
            worker._reset_signals_for_new_cycle()
            self.assertEqual(driver.signal, OFF_SIGNAL)

            # Aviso de supervisão acende LED laranja + baliza âmbar.
            worker._update_signal_from_sample(
                self._sample(state="HOLD", guard_action="HOLD_SOAK", alarm_codes="DEVIATION_CRIT")
            )
            self.assertEqual(driver.signal.mode, "warning")
            self.assertTrue(driver.signal.led_amber)
            self.assertEqual(driver.signal.beacon, "amber")
            worker._handle_ack_signal()
            self.assertFalse(driver.signal.buzzer)
            self.assertTrue(driver.signal.led_amber)
            # Novo alarme real (depois de um teste silenciado) volta a soar.
            worker._handle_test_signal("danger")
            worker._handle_ack_signal()  # silencia o aviso real, não o teste oculto
            self.assertEqual(driver.signal.mode, "warning")
            self.assertFalse(driver.signal.buzzer)
            worker._update_signal_from_sample(
                self._sample(state="FAULT", fault_code="OVERTEMP")
            )
            self.assertEqual(driver.signal.mode, "danger")
            self.assertTrue(driver.signal.buzzer)
            worker._reset_signals_for_new_cycle()

            # Conclusão: notice (verde + buzzer) no evento e depois verde
            # silencioso persistente até o próximo início/reset.
            worker._update_signal_from_sample(
                self._sample(state="DONE", event="profile_complete")
            )
            self.assertEqual(driver.signal.mode, "notice")
            self.assertTrue(driver.signal.led_green)
            self.assertTrue(driver.signal.buzzer)
            worker._update_signal_from_sample(self._sample(state="DONE"))
            self.assertEqual(driver.signal.mode, "run")
            self.assertTrue(driver.signal.led_green)
            self.assertFalse(driver.signal.buzzer)

            # Desconectar apaga os sinalizadores físicos e emite estado desligado.
            worker._close_backend()
            self.assertEqual(driver.signal, OFF_SIGNAL)
            self.assertEqual(events[-1][0], OFF_SIGNAL)
            self.assertFalse(events[-1][1])

    def test_worker_without_hardware_reports_simulated_signal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            worker = self.EngineWorker(EngineConfig(), root / "logs", root / "session_state.json")
            events: list[tuple[SignalCommand, bool, str]] = []
            worker.signalChanged.connect(lambda cmd, sent, detail: events.append((cmd, sent, detail)))
            worker._handle_test_signal("warning")
            self.assertTrue(events)
            cmd, sent, detail = events[-1]
            self.assertEqual(cmd.mode, "warning")
            self.assertTrue(cmd.led_amber)
            self.assertFalse(sent)
            self.assertIn("sem hardware", detail)


# ---------------------------------------------------------------------------
# UI: LEDs na barra de status e na bancada de teste
# ---------------------------------------------------------------------------
@unittest.skipUnless(_HAS_QT, "PySide6 não disponível neste ambiente")
class SignalLedUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtCore import QSettings

        cls._settings_dir = tempfile.TemporaryDirectory()
        QSettings.setPath(
            QSettings.Format.NativeFormat, QSettings.Scope.UserScope, cls._settings_dir.name
        )
        cls.app = QApplication.instance() or QApplication([])
        from forno_app.ui.main_window import MainWindow

        cls.MainWindow = MainWindow

    @classmethod
    def tearDownClass(cls) -> None:
        cls._settings_dir.cleanup()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.window = self.MainWindow()
        self.window._confirm = lambda *a, **k: True
        self.window.audio_alerts._backend = "silent"
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.audio_alerts.stop()
        self.window._confirm = lambda *a, **k: True
        self.window.close()
        self.app.processEvents()
        self.window.worker.wait(4000)
        self.tmp.cleanup()

    def test_status_bar_leds_follow_signal_and_bench_dialog(self) -> None:
        w = self.window
        leds = w.signal_leds
        self.assertFalse(leds.green or leds.amber or leds.red)
        self.assertLessEqual(w.minimumSizeHint().width(), 900)

        w._on_signal_changed(signal_for_alert("danger"), False, "simulado: sem hardware conectado")
        self.assertTrue(leds.red)
        self.assertFalse(leds.amber or leds.green)
        self.assertIn("LED vermelho", leds.toolTip())
        self.assertIn("simulado", leds.toolTip())

        w._on_signal_changed(silence_signal("danger"), True, "enviado ao hardware")
        self.assertTrue(leds.red)  # LED/baliza permanecem após silenciar buzzer
        self.assertNotIn("buzzer ligado", leds.toolTip().lower())

        w._on_signal_changed(signal_for_alert("warning"), True, "enviado ao hardware")
        self.assertTrue(leds.amber)
        self.assertFalse(leds.red or leds.green)
        self.assertIn("LED laranja", leds.toolTip())

        w._on_signal_changed(signal_for_alert("notice"), True, "enviado ao hardware")
        self.assertTrue(leds.green)
        self.assertFalse(leds.red or leds.amber)
        self.assertIn("LED verde", leds.toolTip())

        w._on_signal_changed(signal_for_alert("run"), True, "enviado ao hardware")
        self.assertTrue(leds.green)
        self.assertFalse(leds.red or leds.amber)
        self.assertIn("LED verde", leds.toolTip())

        w._on_signal_changed(signal_for_alert("hold"), True, "enviado ao hardware")
        self.assertTrue(leds.amber)
        self.assertFalse(leds.red or leds.green)
        self.assertIn("LED laranja", leds.toolTip())

        w._on_signal_changed(OFF_SIGNAL, True, "enviado ao hardware")
        self.assertFalse(leds.green or leds.amber or leds.red)
        self.assertLessEqual(w.minimumSizeHint().width(), 900)

        # Bancada de teste: diálogo não modal com os LEDs e controles dos três padrões.
        w._on_signal_bench_clicked()
        self.app.processEvents()
        dialog = w.signal_bench_dialog
        self.assertIsNotNone(dialog)
        self.assertIn("LED vermelho", dialog.danger_btn.text())
        self.assertIn("LED laranja", dialog.warning_btn.text())
        self.assertIn("LED verde", dialog.notice_btn.text())
        self.assertIn("LED e baliza", dialog.silence_btn.toolTip())
        self.assertFalse(dialog.led_panel.red or dialog.led_panel.amber or dialog.led_panel.green)

        # Disparo manual no modo simulado (sem tocar beep) atualiza LEDs e registro.
        dialog.trigger("danger", beep=False, physical=True)
        self.assertTrue(_wait(self.app, lambda: dialog.led_panel.red))
        dialog.trigger("off", beep=False, physical=True)
        self.assertTrue(_wait(self.app, lambda: not dialog.led_panel.red))
        dialog.silence()
        dialog._stop_sequence(reset_label=False)
        dialog.close()
        self.app.processEvents()
        self.assertTrue(_wait(self.app, lambda: w.signal_bench_dialog is None))

    def test_virtual_furnace_run_lights_green_and_done_keeps_it_on(self) -> None:
        from forno_app.core.profile import Profile, Segment

        w = self.window
        w._apply_log_dir(str(Path(self.tmp.name) / "logs"))
        w.worker.set_time_scale(20.0)
        w.connect_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._connected, 5.0), w.conn_status_label.text())
        profile = Profile(
            name="Teste LEDs execução",
            max_temp_c=120.0,
            segments=[
                Segment(
                    name="Curto",
                    target_c=30.0,
                    ramp_rate_c_h=3600.0,
                    soak_min=0.5,
                    controlled_cooling=True,
                    cooling_rate_c_h=6000.0,
                    cooling_end_c=28.0,
                )
            ],
        )
        w.profile_combo.addItem(profile.name, profile)
        w.profile_combo.setCurrentIndex(w.profile_combo.count() - 1)
        w.start_btn.click()
        self.assertTrue(
            _wait(self.app, lambda: w._current_state in ("RAMP", "SOAK"), 5.0),
            w._current_state,
        )
        self.assertTrue(
            _wait(self.app, lambda: w.signal_leds.green and w._last_signal_command is not None
                  and w._last_signal_command.mode == "run", 5.0),
            f"LEDs={w.signal_leds.mode} cmd={w._last_signal_command}",
        )
        driver = w.worker._backend.driver
        self.assertEqual(driver.signal.mode, "run")
        self.assertFalse(driver.signal.buzzer)
        self.assertTrue(driver.signal.led_green)
        self.assertTrue(
            _wait(self.app, lambda: w._current_state == "DONE", 25.0),
            w._current_state,
        )
        # Após a rajada de notice, o verde permanece aceso sem buzzer.
        self.assertTrue(
            _wait(
                self.app,
                lambda: w.signal_leds.green
                and w._last_signal_command is not None
                and w._last_signal_command.mode == "run"
                and not w._last_signal_command.buzzer,
                4.0,
            ),
            f"LEDs={w.signal_leds.mode} cmd={w._last_signal_command}",
        )

    def test_sequence_runs_through_led_states_in_bench(self) -> None:
        w = self.window
        w._on_signal_bench_clicked()
        self.app.processEvents()
        dialog = w.signal_bench_dialog
        self.assertIsNotNone(dialog)
        dialog._sequence_scale = 0.01
        dialog.start_sequence()
        self.assertTrue(_wait(self.app, lambda: not dialog.sequence_running, 3.0))
        self.assertIn("concluída", dialog.sequence_status_label.text())
        self.assertFalse(dialog.led_panel.red or dialog.led_panel.amber or dialog.led_panel.green)
        log_text = dialog.log_view.toPlainText()
        self.assertIn("LED=vermelho:1", log_text)
        self.assertIn("LED=vermelho:0/laranja:1/verde:0", log_text)
        self.assertIn("LED=vermelho:0/laranja:0/verde:1", log_text)
        dialog.close()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
