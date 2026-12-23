import math
import unittest
from datetime import datetime, timezone

from forno_app.core.engine import ControlEngine, EngineConfig
from forno_app.core.pid import PIDGains
from forno_app.core.profile import Profile, Segment
from forno_app.core.safety import (
    FaultCode,
    SafetyConfig,
    SafetyMonitor,
    SensorReading,
)
from forno_app.core.state_machine import FurnaceState
from forno_app.io.simulator import SimulatedBackend, SimulatedFurnace


def fast_safety_cfg(**kw):
    cfg = SafetyConfig(freeze_time_s=5.0, freeze_delta_c=0.5, freeze_min_duty_pct=50.0,
                       sp_overshoot_margin_c=30.0, sp_overshoot_time_s=3.0,
                       runaway_rise_c=5.0, runaway_max_duty_pct=5.0)
    for k, v in kw.items():
        setattr(cfg, k, v)
    return cfg


class SafetyMonitorTests(unittest.TestCase):
    def test_sensor_open_short_comm(self):
        for fault, code in (
            ("open", FaultCode.SENSOR_OPEN),
            ("short", FaultCode.SENSOR_SHORT),
            ("comm", FaultCode.COMM_LOSS),
        ):
            mon = SafetyMonitor(fast_safety_cfg())
            res = mon.evaluate(SensorReading(math.nan, fault), 1.0, "RAMP", 100.0, 50.0, 1000.0, True)
            self.assertEqual(res, code)
            self.assertTrue(mon.latched)
            # Trava até reset manual
            res2 = mon.evaluate(SensorReading(50.0, None), 1.0, "RAMP", 100.0, 50.0, 1000.0, True)
            self.assertEqual(res2, code)
            mon.reset()
            self.assertFalse(mon.latched)
            self.assertIsNone(mon.evaluate(SensorReading(50.0, None), 1.0, "RAMP", 100.0, 50.0, 1000.0, True))

    def test_nan_and_out_of_range(self):
        mon = SafetyMonitor(fast_safety_cfg())
        self.assertEqual(mon.evaluate(SensorReading(math.nan), 1.0, "IDLE", 25.0, 0.0, None, False), FaultCode.SENSOR_RANGE)
        mon.reset()
        self.assertEqual(mon.evaluate(SensorReading(float("inf")), 1.0, "IDLE", 25.0, 0.0, None, False), FaultCode.SENSOR_RANGE)
        mon.reset()
        self.assertEqual(mon.evaluate(SensorReading(-50.0), 1.0, "IDLE", 25.0, 0.0, None, False), FaultCode.SENSOR_RANGE)
        mon.reset()
        self.assertEqual(mon.evaluate(SensorReading(1300.0), 1.0, "IDLE", 25.0, 0.0, None, False), FaultCode.SENSOR_RANGE)

    def test_overtemp_absolute_and_profile(self):
        mon = SafetyMonitor(fast_safety_cfg())
        self.assertEqual(mon.evaluate(SensorReading(1151.0), 1.0, "SOAK", 900.0, 10.0, 1000.0, True), FaultCode.OVERTEMP)
        mon.reset()
        # max_temp_c do perfil + margem (20 °C)
        self.assertEqual(mon.evaluate(SensorReading(921.0), 1.0, "SOAK", 900.0, 10.0, 900.0, True), FaultCode.OVERTEMP)
        mon.reset()
        self.assertIsNone(mon.evaluate(SensorReading(919.0), 1.0, "SOAK", 900.0, 10.0, 900.0, True))

    def test_sensor_freeze_under_power(self):
        mon = SafetyMonitor(fast_safety_cfg())
        # 4 s de valor constante (limite 5 s) -> ok
        for _ in range(4):
            self.assertIsNone(mon.evaluate(SensorReading(300.0), 1.0, "RAMP", 500.0, 80.0, 1000.0, True))
        # 5ª leitura -> congela
        res = mon.evaluate(SensorReading(300.0), 1.0, "RAMP", 500.0, 80.0, 1000.0, True)
        self.assertEqual(res, FaultCode.SENSOR_FREEZE)

    def test_sensor_freeze_needs_duty_and_watch(self):
        mon = SafetyMonitor(fast_safety_cfg())
        for _ in range(20):
            # duty baixo (< 50 %): não dispara
            self.assertIsNone(mon.evaluate(SensorReading(300.0), 1.0, "SOAK", 300.0, 20.0, 1000.0, True))
            # duty alto, mas fora de regime de aquecimento (patamar estável): não dispara
            self.assertIsNone(mon.evaluate(SensorReading(300.0), 1.0, "SOAK", 300.0, 80.0, 1000.0, False))

    def test_sensor_freeze_resets_when_temperature_changes(self):
        mon = SafetyMonitor(fast_safety_cfg())
        for _ in range(4):
            mon.evaluate(SensorReading(300.0), 1.0, "RAMP", 500.0, 80.0, 1000.0, True)
        # Variou 0.6 °C (> delta): reinicia contagem
        mon.evaluate(SensorReading(300.6), 1.0, "RAMP", 500.0, 80.0, 1000.0, True)
        for _ in range(4):
            self.assertIsNone(mon.evaluate(SensorReading(300.6), 1.0, "RAMP", 500.0, 80.0, 1000.0, True))
        res = mon.evaluate(SensorReading(300.6), 1.0, "RAMP", 500.0, 80.0, 1000.0, True)
        self.assertEqual(res, FaultCode.SENSOR_FREEZE)

    def test_thermal_runaway_when_heater_off_in_cool(self):
        mon = SafetyMonitor(fast_safety_cfg())
        for pv in (100.0, 101.0, 102.0, 103.0):
            self.assertIsNone(mon.evaluate(SensorReading(pv), 1.0, "COOL", 50.0, 0.0, 1000.0, False))
        # sobe 5 °C acima do mínimo com duty 0 -> runaway
        res = mon.evaluate(SensorReading(105.0), 1.0, "COOL", 50.0, 0.0, 1000.0, False)
        self.assertEqual(res, FaultCode.THERMAL_RUNAWAY)

    def test_thermal_runaway_overshoot_above_setpoint(self):
        mon = SafetyMonitor(fast_safety_cfg())
        for _ in range(2):
            self.assertIsNone(
                mon.evaluate(SensorReading(835.0), 1.0, "SOAK", 800.0, 10.0, 1000.0, False, sp_overshoot_watch=True)
            )
        res = mon.evaluate(SensorReading(835.0), 1.0, "SOAK", 800.0, 10.0, 1000.0, False, sp_overshoot_watch=True)
        self.assertEqual(res, FaultCode.THERMAL_RUNAWAY)


class EngineTests(unittest.TestCase):
    def make_engine(self):
        cfg = EngineConfig(
            pid_gains=PIDGains(kp=0.5, ki=0.01, kd=10.0),
            ssr_window_s=2.0,
            safety=fast_safety_cfg(),
        )
        return ControlEngine(cfg)

    def test_fault_forces_zero_and_latches_until_manual_reset(self):
        eng = self.make_engine()
        prof = Profile(name="t", max_temp_c=500.0, segments=[Segment(name="s", target_c=120.0, ramp_rate_c_h=600.0, soak_min=1.0, cooling_end_c=50.0)])
        eng.start(prof, 25.0)
        ts = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        # Primeiro passo válido aquece
        s = eng.step(SensorReading(25.0), 1.0, ts)
        self.assertEqual(s.state, "RAMP")
        self.assertGreater(s.duty_pct, 0.0)
        # Falha de termopar aberto -> FAULT, duty 0
        s = eng.step(SensorReading(math.nan, "open"), 1.0, ts)
        self.assertEqual(s.state, "FAULT")
        self.assertEqual(s.fault_code, "SENSOR_OPEN")
        self.assertEqual(s.duty_pct, 0.0)
        self.assertFalse(s.heater_on)
        # Mesmo com leitura válida, continua em FAULT (travado)
        s = eng.step(SensorReading(30.0), 1.0, ts)
        self.assertEqual(s.state, "FAULT")
        self.assertEqual(s.duty_pct, 0.0)
        self.assertEqual(s.fault_code, "SENSOR_OPEN")
        # Iniciar perfil em FAULT é recusado
        with self.assertRaises(RuntimeError):
            eng.start(prof, 30.0)
        # Reset manual volta para IDLE sem religar
        self.assertTrue(eng.reset_fault())
        self.assertEqual(eng.state, FurnaceState.IDLE)
        self.assertEqual(eng.fault_code, FaultCode.NONE)
        s = eng.step(SensorReading(30.0), 1.0, ts)
        self.assertEqual(s.state, "IDLE")
        self.assertEqual(s.duty_pct, 0.0)
        self.assertFalse(s.heater_on)

    def test_pause_resume_next_abort_and_manual_override(self):
        eng = self.make_engine()
        prof = Profile(
            name="t",
            max_temp_c=500.0,
            segments=[
                Segment(name="a", target_c=120.0, ramp_rate_c_h=600.0, soak_min=1.0, cooling_end_c=50.0),
                Segment(name="b", target_c=180.0, ramp_rate_c_h=600.0, soak_min=0.0, cooling_end_c=50.0),
            ],
        )
        eng.start(prof, 50.0)
        ts = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        eng.step(SensorReading(50.0), 1.0, ts)
        self.assertTrue(eng.pause())
        self.assertEqual(eng.state, FurnaceState.HOLD)
        with self.assertRaises(RuntimeError):
            eng.set_manual_override(True, 50.0)
        s = eng.step(SensorReading(50.0), 1.0, ts)
        self.assertEqual(s.state, "HOLD")
        self.assertEqual(s.seg_idx, 0)
        self.assertTrue(eng.resume())
        self.assertEqual(eng.state, FurnaceState.RAMP)
        self.assertTrue(eng.next_segment())
        self.assertEqual(eng.state, FurnaceState.RAMP)
        s = eng.step(SensorReading(50.0), 1.0, ts)
        self.assertEqual(s.seg_idx, 1)
        eng.abort()
        self.assertEqual(eng.state, FurnaceState.IDLE)
        # Override manual só em IDLE
        eng.set_manual_override(True, 60.0)
        s = eng.step(SensorReading(50.0), 1.0, ts)
        self.assertEqual(s.state, "IDLE")
        self.assertAlmostEqual(s.duty_pct, 60.0)
        eng.set_manual_override(False)
        s = eng.step(SensorReading(50.0), 1.0, ts)
        self.assertEqual(s.duty_pct, 0.0)
        self.assertFalse(s.heater_on)

    def test_finish_cycle_manual_and_abort_return_terminal_samples(self):
        eng = self.make_engine()
        prof = Profile(
            name="t",
            max_temp_c=500.0,
            segments=[
                Segment(name="a", target_c=120.0, ramp_rate_c_h=60.0, soak_min=30.0, cooling_end_c=50.0),
            ],
        )
        ts = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        eng.start(prof, 50.0)
        s = eng.step(SensorReading(50.0), 1.0, ts)
        self.assertEqual(s.state, "RAMP")
        done = eng.finish_cycle()
        self.assertIsNotNone(done)
        assert done is not None
        self.assertEqual(done.state, "DONE")
        self.assertEqual(done.event, "profile_complete")
        self.assertEqual(done.duty_pct, 0.0)
        self.assertFalse(done.heater_on)
        self.assertEqual(eng.state, FurnaceState.DONE)
        self.assertFalse(eng.runner.active)
        # Em DONE não há novo encerramento nem aquecimento.
        self.assertIsNone(eng.finish_cycle())
        s = eng.step(SensorReading(50.0), 1.0, ts)
        self.assertEqual(s.state, "DONE")
        self.assertEqual(s.duty_pct, 0.0)
        # Novo ciclo é permitido a partir de DONE; abortar devolve amostra IDLE.
        eng.start(prof, 50.0)
        s = eng.step(SensorReading(50.0), 1.0, ts)
        self.assertEqual(s.state, "RAMP")
        seg_before = eng.runner.seg_idx
        aborted = eng.abort()
        self.assertIsNotNone(aborted)
        assert aborted is not None
        self.assertEqual(aborted.state, "IDLE")
        self.assertEqual(aborted.event, "abort")
        self.assertEqual(aborted.duty_pct, 0.0)
        self.assertEqual(aborted.seg_idx, seg_before)
        self.assertEqual(eng.state, FurnaceState.IDLE)

    def test_controlled_cooling_does_not_heat_above_setpoint(self) -> None:
        """PV caindo acima do SP não pode ligar o aquecedor no resfriamento controlado."""
        eng = self.make_engine()
        prof = Profile(
            name="cool",
            max_temp_c=150.0,
            segments=[
                Segment(
                    name="s",
                    target_c=100.0,
                    ramp_rate_c_h=3600.0,
                    soak_min=0.0,
                    controlled_cooling=True,
                    cooling_rate_c_h=3600.0,
                    cooling_end_c=50.0,
                )
            ],
        )
        ts = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        eng.start(prof, 100.0)  # já no alvo, sem patamar -> COOL controlado
        s = eng.step(SensorReading(100.0), 1.0, ts)
        self.assertEqual(s.state, "COOL")
        # PV acima do SP caindo 0,5 °C/s: o termo derivativo produziria duty
        # positivo sem o bloqueio; com o bloqueio o aquecedor fica desligado.
        s = eng.step(SensorReading(99.5), 1.0, ts)
        self.assertEqual(s.state, "COOL")
        self.assertLess(s.sp_c, 99.5)
        self.assertEqual(s.duty_pct, 0.0)
        self.assertFalse(s.heater_on)
        # Controlando abaixo do SP, o PID volta a poder aquecer para segurar a taxa.
        s = eng.step(SensorReading(97.0), 1.0, ts)
        self.assertGreaterEqual(s.duty_pct, 0.0)

    def test_profile_runs_to_done_in_simulator(self):
        eng = self.make_engine()
        # Perfil curto: 25 -> 26 °C, patamar 3 s, resfriamento controlado 0,5 °C.
        prof = Profile(
            name="curto",
            max_temp_c=100.0,
            segments=[
                Segment(
                    name="s",
                    target_c=26.0,
                    ramp_rate_c_h=3600.0,
                    soak_min=0.05,
                    controlled_cooling=True,
                    cooling_rate_c_h=3600.0,
                    cooling_end_c=25.5,
                )
            ],
        )
        furnace = SimulatedFurnace(order=1, t_initial_c=25.0, c_j_per_k=1000.0, h_w_per_k=0.5,
                                   power_max_w=1000.0, transport_delay_s=0.0, noise_sigma_c=0.0)
        backend = SimulatedBackend(furnace)
        backend.open()
        eng.start(prof, backend.read_temperature().temp_c)
        ts = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        state = None
        for _ in range(600):
            backend.tick(0.5)
            sample = eng.step(backend.read_temperature(), 0.5, ts)
            backend.write_heater(sample.heater_on)
            state = sample.state
            if state in ("DONE", "FAULT"):
                break
        self.assertEqual(state, "DONE", f"estado final inesperado: {state}")
        # Em DONE o aquecedor fica desligado
        backend.tick(0.5)
        sample = eng.step(backend.read_temperature(), 0.5, ts)
        self.assertEqual(sample.state, "DONE")
        self.assertEqual(sample.duty_pct, 0.0)
        self.assertFalse(sample.heater_on)

    def test_snapshot_and_config_restore(self):
        eng = self.make_engine()
        eng.set_pid_gains(PIDGains(kp=1.2, ki=0.02, kd=50.0))
        eng.set_ssr_window(3.0)
        snap = eng.snapshot()
        self.assertEqual(snap["ssr_window_s"], 3.0)
        self.assertAlmostEqual(snap["pid"]["kp"], 1.2)
        eng2 = self.make_engine()
        eng2.restore_config_from_snapshot(snap)
        self.assertAlmostEqual(eng2.pid.gains.kp, 1.2)
        self.assertAlmostEqual(eng2.ssr.window_s, 3.0)
        # Restaurar snapshot nunca inicia aquecimento
        self.assertEqual(eng2.state, FurnaceState.IDLE)


if __name__ == "__main__":
    unittest.main()
