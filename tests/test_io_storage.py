import csv
import math
import struct
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from forno_app.core.engine import TelemetrySample
from forno_app.core.profile import Profile, Segment
from forno_app.core.safety import SensorReading
from forno_app.io.backend import BackendError
from forno_app.io.serial_modbus import SerialModbusBackend, modbus_crc16
from forno_app.io.simulator import SimulatedBackend, SimulatedFurnace
from forno_app.storage.csv_logger import CSV_HEADER, CsvLogger
from forno_app.storage.profile_store import ProfileStore
from forno_app.storage.state_store import StateStore


def sample(i=0, **kw):
    data = dict(
        timestamp_iso="2026-01-01T12:00:00.000+00:00",
        elapsed_s=float(i),
        state="RAMP",
        seg_idx=0,
        sp_c=100.0,
        pv_c=95.5,
        duty_pct=42.25,
        fault_code="",
    )
    data.update(kw)
    return TelemetrySample(**data)


class SimulatorTests(unittest.TestCase):
    def test_heating_and_first_order(self):
        furn = SimulatedFurnace(order=1, t_initial_c=25.0, c_j_per_k=1000.0, h_w_per_k=0.5,
                                power_max_w=2000.0, transport_delay_s=0.0, noise_sigma_c=0.0)
        for _ in range(10):
            furn.step(1.0, True)
        self.assertGreater(furn.true_temp_c, 35.0)
        # Sem aquecimento, volta a cair em direção ao ambiente
        t_peak = furn.true_temp_c
        for _ in range(50):
            furn.step(1.0, False)
        self.assertLess(furn.true_temp_c, t_peak)

    def test_transport_delay_and_sensor_faults(self):
        furn = SimulatedFurnace(order=1, t_initial_c=25.0, c_j_per_k=1000.0, h_w_per_k=0.5,
                                power_max_w=2000.0, transport_delay_s=5.0, noise_sigma_c=0.0)
        furn.step(1.0, True)
        self.assertAlmostEqual(furn.delayed_temp_c(), 25.0, places=6)  # atraso ainda não venceu
        for _ in range(10):
            furn.step(1.0, True)
        self.assertGreater(furn.delayed_temp_c(), 25.0)
        furn.sensor_fault = "open"
        r = furn.read_sensor()
        self.assertEqual(r.fault, "open")
        self.assertTrue(math.isnan(r.temp_c))
        furn.sensor_fault = None
        furn.frozen = True
        r1 = furn.read_sensor()
        furn.step(1.0, True)
        r2 = furn.read_sensor()
        self.assertEqual(r1.temp_c, r2.temp_c)

    def test_backend_interface(self):
        backend = SimulatedBackend()
        backend.open()
        self.assertTrue(backend.connected)
        backend.write_heater(True)
        t0 = backend.read_temperature().temp_c
        backend.tick(10.0)
        t1 = backend.read_temperature().temp_c
        self.assertGreater(t1, t0)
        backend.close()
        self.assertFalse(backend.connected)


class FakeSerial:
    def __init__(self):
        self.written = b""
        self.responses = []
        self.is_open = True
        self._buf = b""

    def reset_input_buffer(self):
        self._buf = b""

    def write(self, data):
        self.written = bytes(data)
        if self.responses:
            self._buf = self.responses.pop(0)

    def flush(self):
        pass

    def read(self, n):
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def close(self):
        self.is_open = False


def crc_frame(payload: bytes) -> bytes:
    return payload + struct.pack("<H", modbus_crc16(payload))


class SerialModbusTests(unittest.TestCase):
    def test_crc_known_vector(self):
        # Vetor clássico Modbus: 01 03 00 00 00 0A -> CRC 0xCDC5 (C5 CD no fio)
        self.assertEqual(modbus_crc16(bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x0A])), 0xCDC5)

    def test_read_temperature_and_write_heater(self):
        backend = SerialModbusBackend(port="/dev/fake", slave_id=1, retries=0)
        fake = FakeSerial()
        backend._serial = fake
        # Resposta: slave 1, func 0x04, 4 bytes: temp 850.5 -> 8505 (0x2139), status 0
        temp_raw = int(round(850.5 * 10))
        payload = struct.pack(">BBBBhh", 1, 0x04, 4, 0, temp_raw, 0) if False else struct.pack(">BBBB", 1, 0x04, 4, 0) + struct.pack(">hh", temp_raw, 0)
        # Corrige layout: id+func+bytecount+2 registros
        payload = struct.pack(">BB", 1, 0x04) + bytes([4]) + struct.pack(">hh", temp_raw, 0)
        fake.responses.append(crc_frame(payload))
        reading = backend.read_temperature()
        self.assertIsNone(reading.fault)
        self.assertAlmostEqual(reading.temp_c, 850.5, places=3)
        # Escrita do SSR: eco exato
        req = struct.pack(">BBHH", 1, 0x06, 0x0000, 1)
        fake.responses.append(crc_frame(req))
        backend.write_heater(True)
        self.assertEqual(fake.written, crc_frame(req))

    def test_sensor_status_and_comm_errors(self):
        backend = SerialModbusBackend(port="/dev/fake", slave_id=1, retries=0)
        fake = FakeSerial()
        backend._serial = fake
        payload = struct.pack(">BB", 1, 0x04) + bytes([4]) + struct.pack(">hh", 0, 1)
        fake.responses.append(crc_frame(payload))
        self.assertEqual(backend.read_temperature().fault, "open")
        payload = struct.pack(">BB", 1, 0x04) + bytes([4]) + struct.pack(">hh", 0, 2)
        fake.responses.append(crc_frame(payload))
        self.assertEqual(backend.read_temperature().fault, "short")
        # Timeout (sem resposta)
        fake.responses.clear()
        with self.assertRaises(BackendError):
            backend.read_temperature()
        # CRC inválido
        bad = bytearray(crc_frame(payload))
        bad[-1] ^= 0xFF
        fake.responses.append(bytes(bad))
        with self.assertRaises(BackendError):
            backend.read_temperature()


class StorageTests(unittest.TestCase):
    def test_csv_logger_header_rows_append_and_nan(self):
        with tempfile.TemporaryDirectory() as tmp:
            logger = CsvLogger(tmp, filename="log.csv", flush_interval_s=0.0, fsync_interval_s=0.0)
            logger.log(sample(0))
            logger.log(sample(1, pv_c=float("nan"), state="FAULT", fault_code="SENSOR_OPEN", duty_pct=0.0))
            logger.close()
            self.assertTrue(logger.closed)
            with open(Path(tmp) / "log.csv", newline="", encoding="utf-8") as fh:
                rows = list(csv.reader(fh))
            self.assertEqual(rows[0], CSV_HEADER)
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1][2], "RAMP")
            self.assertEqual(rows[1][6], "42.25")
            self.assertEqual(rows[2][5], "nan")
            self.assertEqual(rows[2][7], "SENSOR_OPEN")
            # Append-only: reabrir não duplica cabeçalho
            logger2 = CsvLogger(tmp, filename="log.csv")
            logger2.log(sample(2))
            logger2.close()
            with open(Path(tmp) / "log.csv", newline="", encoding="utf-8") as fh:
                rows2 = list(csv.reader(fh))
            self.assertEqual(rows2[0], CSV_HEADER)
            self.assertEqual(len(rows2), 4)

    def test_metadata_finalize_cycle_updates_only_last_cycle(self):
        import json

        with tempfile.TemporaryDirectory() as tmp:
            logger = CsvLogger(tmp, filename="forno_fin.csv")
            try:
                self.assertIsNone(logger.finalize_cycle({"outcome": "x"}))
                logger.write_metadata({"profile": {"name": "A"}})
                logger.write_metadata({"profile": {"name": "B"}})
                path = logger.finalize_cycle(
                    {
                        "outcome": "completed_manual",
                        "final_state": "DONE",
                        "final_elapsed_s": 12.5,
                        "finished_at": "2026-01-01T12:00:00.000+00:00",
                    }
                )
                self.assertEqual(path, Path(tmp) / "forno_fin.meta.json")
            finally:
                logger.close()
            meta = json.loads((Path(tmp) / "forno_fin.meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["schema_version"], 1)
            self.assertEqual(len(meta["cycles"]), 2)
            self.assertEqual(meta["cycles"][0]["profile"], {"name": "A"})
            self.assertNotIn("outcome", meta["cycles"][0])
            self.assertEqual(meta["cycles"][1]["profile"], {"name": "B"})
            self.assertEqual(meta["cycles"][1]["outcome"], "completed_manual")
            self.assertEqual(meta["cycles"][1]["final_state"], "DONE")
            self.assertAlmostEqual(meta["cycles"][1]["final_elapsed_s"], 12.5)
            with open(Path(tmp) / "forno_fin.csv", newline="", encoding="utf-8") as fh:
                self.assertEqual(list(csv.reader(fh))[0], CSV_HEADER)

    def test_profile_store_save_load_export_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ProfileStore(Path(tmp) / "perfis")
            profile = Profile(
                name="Teste de perfil",
                material="SAE 4140",
                max_temp_c=1000.0,
                segments=[Segment(name="a", target_c=850.0, ramp_rate_c_h=300.0, soak_min=30.0)],
            )
            path = store.save(profile)
            self.assertTrue(path.exists())
            loaded = store.load(path)
            self.assertEqual(loaded.to_dict(), profile.to_dict())
            self.assertEqual(len(store.list_files()), 1)
            export_path = Path(tmp) / "export.json"
            store.export_profile(profile, export_path)
            self.assertEqual(store.import_profile(export_path).name, "Teste de perfil")
            with self.assertRaises(FileExistsError):
                store.save(profile, filename=path.name, overwrite=False)

    def test_state_store_roundtrip_and_interrupted_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = StateStore(Path(tmp) / "state.json")
            self.assertIsNone(state.load())
            self.assertIsNone(state.load_interrupted())
            snap = {"state": "RAMP", "profile": {"schema_version": 1, "name": "x", "segments": []}, "seg_idx": 1}
            state.save(snap)
            self.assertEqual(state.load(), snap)
            self.assertEqual(state.load_interrupted(), snap)
            state.save({"state": "DONE", "profile": snap["profile"]})
            self.assertIsNone(state.load_interrupted())
            state.clear()
            self.assertIsNone(state.load())


if __name__ == "__main__":
    unittest.main()
