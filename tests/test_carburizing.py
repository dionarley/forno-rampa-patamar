"""Testes de cementação em caixa: ciclo longo, supervisão, checkpoint e UI.

Cobre:
* patamar longo (12–48 h) com relógio monotônico (deriva zero);
* estratégias ``strict_soak`` x ``accumulated_soak``;
* supervisão multiponto (desvio, ``delta_t_max``, atraso de sensor, runaway);
* ações ``LOG_ONLY`` / ``NOTIFY_AUDIO_CMD`` / ``HOLD_SOAK`` / ``FAULT``;
* checkpoint atômico, ``profile_hash`` e retomada/reinício;
* rotação/retenção de CSV sem perda de linhas;
* pré-voo, gráfico (faixas/marcadores) e diálogo de retomada na UI.
"""

from __future__ import annotations

import copy
import csv
import json
import math
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from forno_app.core.carburizing import (
    CASE_DEPTH_DISCLAIMER_PT,
    DEFAULT_PREFLIGHT_ITEMS,
    CarburizingConfig,
    CarburizingSupervisor,
    GuardAction,
    action_severity,
    diffusion_factor,
    estimate_case_depth_mm,
    estimate_profile_case_depth_mm,
    fault_code_for_alarm,
)
from forno_app.core.engine import ControlEngine, EngineConfig, TelemetrySample, compute_profile_hash
from forno_app.core.geometry import WorkpieceSpec
from forno_app.core.profile import Profile, Segment
from forno_app.core.profile_scaler import ScalingPolicy, format_duration_pt, scale_profile
from forno_app.core.safety import FaultCode, SensorReading
from forno_app.core.state_machine import FurnaceState, ProfileRunner
from forno_app.storage.csv_logger import CSV_HEADER, CsvLogger
from forno_app.storage.state_store import ACTIVE_STATES, StateStore

try:
    from PySide6.QtWidgets import QApplication, QMessageBox

    _HAS_QT = True
except Exception:  # pragma: no cover - depende do ambiente
    QApplication = None  # type: ignore[assignment]
    QMessageBox = None  # type: ignore[assignment]
    _HAS_QT = False


REPO_ROOT = Path(__file__).resolve().parents[1]
LONG_PROFILE_PATH = REPO_ROOT / "profiles" / "sae1020_cementacao_caixa_ciclo_longo.json"


def make_carb_profile(
    soak_duration_s: float = 10.0,
    strategy: str = "accumulated_soak",
    *,
    target_c: float = 100.0,
    ramp_rate_c_h: float = 3600.0,
    soak_tolerance_c: float = 3.0,
    deviation_warn_c: float = 10.0,
    deviation_crit_c: float = 25.0,
    delta_t_max_c: float = 40.0,
    max_dpvdt_c_min: float = 40.0,
    sensor_lag_max_s: float = 600.0,
    warn_action: str = "NOTIFY_AUDIO_CMD",
    crit_action: str = "HOLD_SOAK",
    runaway_action: str = "FAULT",
    delta_t_action: str = "FAULT",
    sensor_lag_action: str = "HOLD_SOAK",
    cooling_end_c: float = 20.0,
) -> Profile:
    seg = Segment(
        name="Cementação em caixa (teste)",
        target_c=target_c,
        ramp_rate_c_h=ramp_rate_c_h,
        soak_min=soak_duration_s / 60.0,
        soak_duration_s=float(soak_duration_s),
        soak_strategy=strategy,
        soak_tolerance_c=soak_tolerance_c,
        deviation_warn_c=deviation_warn_c,
        deviation_crit_c=deviation_crit_c,
        delta_t_max_c=delta_t_max_c,
        max_dpvdt_c_min=max_dpvdt_c_min,
        sensor_lag_max_s=sensor_lag_max_s,
        warn_action=warn_action,
        crit_action=crit_action,
        runaway_action=runaway_action,
        delta_t_action=delta_t_action,
        sensor_lag_action=sensor_lag_action,
        controlled_cooling=False,
        cooling_rate_c_h=120.0,
        cooling_end_c=cooling_end_c,
    )
    profile = Profile(
        name="Ciclo de cementação (teste)",
        material="SAE 1020",
        max_temp_c=1000.0,
        schema_version=2,
        segments=[seg],
        carburizing=CarburizingConfig(box_seal_required=True, preflight_items=list(DEFAULT_PREFLIGHT_ITEMS)),
    )
    profile.validated()
    return profile


def ts_sample(i: float, **kw) -> TelemetrySample:
    data = dict(
        timestamp_iso="2026-01-01T12:00:00.000+00:00",
        elapsed_s=float(i),
        state="SOAK",
        seg_idx=0,
        sp_c=100.0,
        pv_c=100.0,
        duty_pct=0.0,
        fault_code="",
    )
    data.update(kw)
    return TelemetrySample(**data)


# ---------------------------------------------------------------------------
# Perfil de exemplo / estimativa de camada
# ---------------------------------------------------------------------------
class CarburizingProfileTests(unittest.TestCase):
    def test_long_cycle_example_profile_structure_and_roundtrip(self):
        profile = Profile.from_json(LONG_PROFILE_PATH.read_text(encoding="utf-8"))
        profile.validated()
        self.assertEqual(profile.schema_version, 2)
        self.assertEqual(profile.material, "SAE 1020")
        self.assertTrue(profile.is_carburizing)
        self.assertIsNotNone(profile.carburizing)
        self.assertTrue(profile.carburizing.box_seal_required)
        self.assertEqual(len(profile.segments), 5)
        self.assertTrue(any(seg.soak_duration_s == 86400.0 for seg in profile.segments))
        self.assertTrue(any(seg.controlled_cooling for seg in profile.segments[:-1]))
        self.assertTrue(profile.carburizing.preflight_items)

        # Roundtrip JSON preserva duração exata, estratégia e regras de processo.
        rebuilt = Profile.from_dict(profile.to_dict())
        self.assertEqual(rebuilt.to_dict(), profile.to_dict())
        self.assertEqual(rebuilt.to_json(), profile.to_json())

        preview_duration = profile.preview_curve(start_temp_c=25.0, dt_s=30.0)[-1][0]
        scaled = scale_profile(profile)
        self.assertAlmostEqual(preview_duration, scaled.total_duration_s, delta=120.0)
        self.assertGreater(scaled.total_duration_s / 3600.0, 36.0)
        self.assertLess(scaled.total_duration_s / 3600.0, 48.0)

    def test_intermediate_controlled_cooling_requires_carburizing_block(self):
        segs = [
            Segment(name="a", target_c=900.0, ramp_rate_c_h=150.0, soak_min=1.0),
            Segment(
                name="cool",
                target_c=600.0,
                ramp_rate_c_h=150.0,
                soak_min=0.0,
                controlled_cooling=True,
                cooling_rate_c_h=120.0,
                cooling_end_c=100.0,
            ),
            Segment(name="b", target_c=880.0, ramp_rate_c_h=150.0, soak_min=1.0),
        ]
        plain = Profile(name="Sem bloco", max_temp_c=980.0, segments=copy.deepcopy(segs))
        self.assertTrue(plain.validate())
        carb = Profile(
            name="Com bloco",
            max_temp_c=980.0,
            segments=copy.deepcopy(segs),
            carburizing=CarburizingConfig(),
        )
        self.assertEqual(carb.validate(), [])

    def test_standard_profile_roundtrip_does_not_enable_carburizing(self):
        # to_dict() sempre serializa soak_duration_s; reabrir um perfil comum
        # salvo pelo editor não pode ativar pré-voo/supervisão de cementação.
        for name in ("sae4140_tempera_oleo.json", "aa7075_envelhecimento_t6.json"):
            text = (REPO_ROOT / "profiles" / name).read_text(encoding="utf-8")
            profile = Profile.from_json(text)
            self.assertFalse(profile.is_carburizing, name)
            roundtrip = Profile.from_json(profile.to_json())
            self.assertFalse(roundtrip.is_carburizing, name)
            self.assertEqual(roundtrip.to_dict(), profile.to_dict())
        long_profile = Profile.from_json(LONG_PROFILE_PATH.read_text(encoding="utf-8"))
        self.assertTrue(long_profile.is_carburizing)
        self.assertTrue(Profile.from_json(long_profile.to_json()).is_carburizing)

    def test_depth_estimate_is_indicative_sqrt_t_and_arrhenius(self):
        self.assertAlmostEqual(diffusion_factor(900.0, 900.0, 140000.0), 1.0, places=12)
        self.assertLess(diffusion_factor(800.0, 900.0, 140000.0), 1.0)
        self.assertAlmostEqual(estimate_case_depth_mm(3600.0, 900.0, k_mm_sqrt_h=0.4), 0.4, places=9)
        self.assertAlmostEqual(estimate_case_depth_mm(4 * 3600.0, 900.0, k_mm_sqrt_h=0.4), 0.8, places=9)
        self.assertLess(estimate_case_depth_mm(3600.0, 800.0, k_mm_sqrt_h=0.4), 0.4)
        self.assertEqual(estimate_case_depth_mm(0.0, 900.0), 0.0)
        self.assertIn("metalografia", CASE_DEPTH_DISCLAIMER_PT.lower())
        profile = Profile.from_json(LONG_PROFILE_PATH.read_text(encoding="utf-8"))
        depth = estimate_profile_case_depth_mm(profile)
        self.assertGreater(depth, 1.5)
        self.assertLess(depth, 2.5)

    def test_profile_scaler_preserves_carburizing_and_exact_soak(self):
        profile = Profile.from_json(LONG_PROFILE_PATH.read_text(encoding="utf-8"))
        profile.scaling_policy = ScalingPolicy(enabled=True, soak_base_min=20.0)
        profile.workpiece = WorkpieceSpec(
            material_liga="SAE 1020",
            geometria="cilindro_solido",
            diametro_mm=60.0,
            comprimento_mm=300.0,
            massa_kg=7.0,
            densidade_kg_m3=7850.0,
        )
        result = scale_profile(profile)
        eff = result.profile
        self.assertIsNotNone(eff.carburizing)
        self.assertTrue(eff.carburizing.box_seal_required)
        eff_long = next(seg for seg in eff.segments if "difusão longa" in seg.name)
        # O patamar longo é piso de segurança: não pode ser reduzido pelo scaler.
        self.assertGreaterEqual(eff_long.soak_duration_effective_s, 86400.0)
        self.assertAlmostEqual(eff_long.soak_duration_s, eff_long.soak_min * 60.0, places=6)

    def test_intermediate_controlled_cooling_runs_between_segments(self):
        profile = Profile(
            name="Composto curto",
            max_temp_c=980.0,
            carburizing=CarburizingConfig(),
            segments=[
                Segment(name="a", target_c=100.0, ramp_rate_c_h=3600.0, soak_min=0.05, cooling_end_c=50.0),
                Segment(
                    name="b",
                    target_c=100.0,
                    ramp_rate_c_h=3600.0,
                    soak_min=0.0,
                    controlled_cooling=True,
                    cooling_rate_c_h=360.0,
                    cooling_end_c=60.0,
                ),
                Segment(name="c", target_c=150.0, ramp_rate_c_h=3600.0, soak_min=0.0, cooling_end_c=50.0),
            ],
        )
        runner = ProfileRunner()
        runner.start(profile, 100.0)
        seen = []
        mono = 0.0
        for _ in range(4000):
            out = runner.tick(runner.setpoint_c, 1.0, monotonic_s=mono)
            mono += 1.0
            seen.append((out.seg_idx, out.state.value))
            if out.state is FurnaceState.RAMP and out.seg_idx == 2:
                break
        self.assertIn((1, "COOL"), seen)
        self.assertIn((2, "RAMP"), seen)
        # No tick da transição o segmento seguinte parte da temperatura final do
        # resfriamento (60 °C), sem avançar a rampa nesse mesmo passo.
        self.assertAlmostEqual(runner.setpoint_c, 60.0, places=9)
        # No passo seguinte a rampa de 3600 °C/h avança exatamente 1 °C/s.
        out = runner.tick(runner.setpoint_c, 1.0, monotonic_s=mono)
        self.assertEqual(out.state, FurnaceState.RAMP)
        self.assertEqual(out.seg_idx, 2)
        self.assertAlmostEqual(out.setpoint_c, 61.0, places=9)


# ---------------------------------------------------------------------------
# Patamar longo, estratégias e supervisor
# ---------------------------------------------------------------------------
class LongSoakAndSupervisorTests(unittest.TestCase):
    def test_long_soak_48h_zero_drift_with_monotonic_anchor(self):
        duration_s = 48 * 3600.0  # 172800 s
        profile = make_carb_profile(soak_duration_s=duration_s, strategy="strict_soak")
        runner = ProfileRunner(soak_tolerance_c=3.0)
        runner.start(profile, 100.0)
        # dt propositalmente dessincronizado do relógio monotônico (perda de
        # ticks/atraso de escalonamento): o patamar segue o relógio monotônico.
        step_mono = 30.0
        mono = 0.0
        completed_at = None
        for i in range(int(duration_s / step_mono) + 5):
            mono += step_mono
            out = runner.tick(100.0, 1.0, monotonic_s=mono)
            if out.state is not FurnaceState.SOAK:
                completed_at = mono
                self.assertEqual(out.state, FurnaceState.COOL)
                break
            self.assertLessEqual(out.soak_accum_s, duration_s)
        # O primeiro tick em mono=30 representa o intervalo [29, 30] s (âncora
        # monotônica em mono - dt = 29 s). Com passos de 30 s, o primeiro tick
        # que cruza 172800 s é mono=172830; o acumulado é limitado exatamente à
        # duração de 48 h (sem deriva residual).
        self.assertIsNotNone(completed_at)
        self.assertAlmostEqual(completed_at, duration_s + step_mono, places=6)
        self.assertAlmostEqual(runner.soak_accum_s, duration_s, places=6)

    def test_soak_strategies_strict_resets_accumulated_preserves(self):
        duration_s = 120.0
        # accumulated_soak: sair da banda pausa a contagem e preserva o acumulado.
        acc = make_carb_profile(soak_duration_s=duration_s, strategy="accumulated_soak")
        r_acc = ProfileRunner(soak_tolerance_c=3.0)
        r_acc.start(acc, 100.0)
        mono = 0.0
        for _ in range(60):
            mono += 1.0
            out = r_acc.tick(100.0, 1.0, monotonic_s=mono)
        self.assertAlmostEqual(out.soak_accum_s, 60.0, places=9)
        # 50 s fora da banda (acima da histerese de 3 °C)
        for _ in range(50):
            mono += 1.0
            out = r_acc.tick(120.0, 1.0, monotonic_s=mono)
        self.assertAlmostEqual(out.soak_accum_s, 60.0, places=9)
        self.assertEqual(out.state, FurnaceState.SOAK)
        # Retorna à banda: completa os 60 s restantes (não reinicia).
        for _ in range(59):
            mono += 1.0
            out = r_acc.tick(100.0, 1.0, monotonic_s=mono)
            self.assertEqual(out.state, FurnaceState.SOAK)
        self.assertAlmostEqual(out.soak_accum_s, 119.0, places=9)
        mono += 1.0
        out = r_acc.tick(100.0, 1.0, monotonic_s=mono)
        self.assertEqual(out.state, FurnaceState.COOL)

        # strict_soak: sair da banda zera o progresso e emite soak_reset.
        strict = make_carb_profile(soak_duration_s=duration_s, strategy="strict_soak")
        r_str = ProfileRunner(soak_tolerance_c=3.0)
        r_str.start(strict, 100.0)
        mono = 0.0
        for _ in range(45):
            mono += 1.0
            out = r_str.tick(100.0, 1.0, monotonic_s=mono)
        self.assertAlmostEqual(out.soak_accum_s, 45.0, places=9)
        mono += 1.0
        out = r_str.tick(120.0, 1.0, monotonic_s=mono)
        self.assertEqual(out.event, "soak_reset")
        self.assertAlmostEqual(out.soak_accum_s, 0.0, places=9)
        # Voltar à banda conta do zero: 60 s ainda não completa 120 s.
        for _ in range(60):
            mono += 1.0
            out = r_str.tick(100.0, 1.0, monotonic_s=mono)
        self.assertEqual(out.state, FurnaceState.SOAK)
        self.assertAlmostEqual(out.soak_accum_s, 60.0, places=9)

    def test_supervisor_actions_multipoint_delta_t_lag_runaway(self):
        self.assertEqual(action_severity("FAULT"), 4)
        self.assertGreater(action_severity("HOLD_SOAK"), action_severity("NOTIFY_AUDIO_CMD"))
        self.assertGreater(action_severity("NOTIFY_AUDIO_CMD"), action_severity("LOG_ONLY"))
        self.assertEqual(fault_code_for_alarm("DELTA_T_MAX"), FaultCode.LOAD_TEMP_DEVIATION)
        self.assertEqual(fault_code_for_alarm("SENSOR_LAG"), FaultCode.SENSOR_LAG)
        self.assertEqual(fault_code_for_alarm("RUNAWAY_DPVDT"), FaultCode.RUNAWAY_RATE)

        def seg(**kw):
            data = dict(
                name="s",
                target_c=100.0,
                ramp_rate_c_h=100.0,
                soak_min=10.0,
                soak_duration_s=600.0,
                deviation_warn_c=10.0,
                deviation_crit_c=25.0,
                delta_t_max_c=40.0,
                max_dpvdt_c_min=30.0,
                sensor_lag_max_s=5.0,
                warn_action="NOTIFY_AUDIO_CMD",
                crit_action="HOLD_SOAK",
                runaway_action="FAULT",
                delta_t_action="FAULT",
                sensor_lag_action="HOLD_SOAK",
            )
            data.update(kw)
            return Segment(**data)

        def evaluate(
            sup,
            pv,
            aux=100.0,
            dt=1.0,
            segment=None,
            phase="SOAK",
            state="SOAK",
            duty=50.0,
            aux_fault=None,
        ):
            return sup.evaluate(
                pv_control_c=pv,
                pv_aux_c=aux,
                aux_fault=aux_fault,
                dt_s=dt,
                segment=segment or seg(),
                phase=phase,
                state=state,
                setpoint_c=100.0,
                prev_duty_pct=duty,
                auto_hold_latched=False,
            )

        # Desvio: warn -> NOTIFY_AUDIO_CMD (com áudio); crit -> HOLD_SOAK.
        sup = CarburizingSupervisor()
        d = evaluate(sup, 112.0)
        self.assertEqual(d.action, "NOTIFY_AUDIO_CMD")
        self.assertTrue(d.audio)
        self.assertTrue(d.is_new)
        self.assertIn("DEVIATION_WARN", d.reason)
        d2 = evaluate(sup, 112.0)
        self.assertFalse(d2.is_new)
        d = evaluate(sup, 130.0)
        self.assertEqual(d.action, "HOLD_SOAK")
        self.assertTrue(d.hold)
        self.assertIn("DEVIATION_CRIT", d.reason)

        # delta_t_max e falha do termopar auxiliar.
        sup = CarburizingSupervisor()
        d = evaluate(sup, 100.0, aux=40.0)
        self.assertEqual(d.action, "FAULT")
        self.assertEqual(d.fault_code, FaultCode.LOAD_TEMP_DEVIATION)
        self.assertIn("DELTA_T_MAX", d.reason)
        self.assertAlmostEqual(d.delta_t_c, 60.0)

        # Precedência: FAULT (delta_t) > HOLD_SOAK (desvio crítico).
        sup = CarburizingSupervisor()
        d = evaluate(sup, 130.0, aux=40.0)
        self.assertEqual(d.action, "FAULT")
        self.assertEqual(d.fault_code, FaultCode.LOAD_TEMP_DEVIATION)
        self.assertIn("DEVIATION_CRIT", d.reason)
        self.assertIn("DELTA_T_MAX", d.reason)

        # Falha reportada pelo driver do termopar auxiliar -> AUX_SENSOR_FAULT;
        # com delta_t_action=LOG_ONLY a decisão apenas registra (sem áudio).
        sup = CarburizingSupervisor()
        d = evaluate(
            sup,
            100.0,
            aux=None,
            aux_fault="missing",
            segment=seg(delta_t_action="LOG_ONLY"),
        )
        self.assertEqual(d.action, "LOG_ONLY")
        self.assertFalse(d.audio)
        self.assertIn("AUX_SENSOR_FAULT", d.reason)

        # Atraso de sensor: PV_carga > warn atrás do controle por >= sensor_lag_max_s.
        sup = CarburizingSupervisor()
        lag_seg = seg(delta_t_max_c=200.0, sensor_lag_max_s=4.0)
        for _ in range(3):
            d = evaluate(sup, 100.0, aux=80.0, dt=1.0, segment=lag_seg)
            self.assertFalse(d.active)
        d = evaluate(sup, 100.0, aux=80.0, dt=1.0, segment=lag_seg)
        self.assertEqual(d.action, "HOLD_SOAK")
        self.assertIn("SENSOR_LAG", d.reason)

        # Runaway dPV/dt com pouco/no aquecimento -> FAULT.
        sup = CarburizingSupervisor()
        evaluate(sup, 100.0, aux=None, dt=1.0, duty=0.0)
        d = evaluate(sup, 106.0, aux=None, dt=1.0, duty=0.0)
        self.assertEqual(d.action, "FAULT")
        self.assertEqual(d.fault_code, FaultCode.RUNAWAY_RATE)
        self.assertGreater(d.slope_c_min, 30.0)
        # Com aquecimento comandado (duty alto) a subida é esperada: não dispara.
        sup = CarburizingSupervisor()
        evaluate(sup, 100.0, aux=None, dt=1.0, duty=80.0, phase="RAMP", state="RAMP")
        d = evaluate(sup, 106.0, aux=None, dt=1.0, duty=80.0, phase="RAMP", state="RAMP")
        self.assertFalse(d.active)


# ---------------------------------------------------------------------------
# Motor: HOLD_SOAK, FAULT de processo, checkpoint e retomada
# ---------------------------------------------------------------------------
class CarburizingEngineTests(unittest.TestCase):
    def test_engine_hold_soak_preserves_accumulated_progress_and_auto_resumes(self):
        profile = make_carb_profile(
            soak_duration_s=5.0,
            strategy="accumulated_soak",
            max_dpvdt_c_min=1_000_000.0,  # isola o desvio de temperatura do runaway
        )
        engine = ControlEngine(EngineConfig())
        engine.start(profile, 100.0, box_seal_ack=True)
        self.assertTrue(engine.box_seal_ack)

        s1 = engine.step(SensorReading(100.0), 1.0, monotonic_s=1.0)
        self.assertEqual(s1.state, "SOAK")
        self.assertAlmostEqual(s1.soak_accum_s, 1.0, places=9)

        # Desvio crítico (> 25 °C): pausa automática HOLD_SOAK preservando 1 s.
        s2 = engine.step(SensorReading(130.0), 1.0, monotonic_s=2.0)
        self.assertEqual(s2.state, "HOLD")
        self.assertEqual(s2.guard_action, "HOLD_SOAK")
        self.assertIn("DEVIATION_CRIT", s2.alarm_codes)
        self.assertTrue(s2.audio_alert)
        self.assertAlmostEqual(s2.soak_accum_s, 1.0, places=9)
        self.assertEqual(engine.state, FurnaceState.HOLD)

        # Enquanto o desvio persiste, o patamar não avança.
        s3 = engine.step(SensorReading(130.0), 1.0, monotonic_s=3.0)
        self.assertEqual(s3.state, "HOLD")
        self.assertAlmostEqual(s3.soak_accum_s, 1.0, places=9)
        self.assertFalse(s3.audio_alert)  # mesmo alarme não repete áudio

        # Retorno à banda: retomada automática; não conta o tick da retomada.
        s4 = engine.step(SensorReading(100.0), 1.0, monotonic_s=4.0)
        self.assertEqual(s4.state, "SOAK")
        self.assertEqual(s4.event, "auto_resume")
        self.assertAlmostEqual(s4.soak_accum_s, 1.0, places=9)

        s5 = engine.step(SensorReading(100.0), 1.0, monotonic_s=5.0)
        self.assertAlmostEqual(s5.soak_accum_s, 2.0, places=9)
        for k in range(6, 8):
            s = engine.step(SensorReading(100.0), 1.0, monotonic_s=float(k))
            self.assertEqual(s.state, "SOAK")
            self.assertAlmostEqual(s.soak_accum_s, float(k - 3), places=9)
        # Acumulado atinge 5 s exatos em mono=8 (1 s inicial + 4 s após a
        # retomada em mono=4; o tick da retomada não conta).
        s8 = engine.step(SensorReading(100.0), 1.0, monotonic_s=8.0)
        self.assertAlmostEqual(s8.soak_accum_s, 5.0, places=9)
        self.assertNotEqual(s8.state, "SOAK")

    def test_engine_delta_t_fault_latches_and_preserves_resumable_checkpoint(self):
        profile = make_carb_profile(
            soak_duration_s=30.0,
            strategy="accumulated_soak",
            delta_t_max_c=40.0,
            delta_t_action="FAULT",
        )
        engine = ControlEngine(EngineConfig())
        engine.start(profile, 100.0, box_seal_ack=True)
        s1 = engine.step(SensorReading(100.0, aux_temp_c=100.0), 1.0, monotonic_s=1.0)
        self.assertEqual(s1.state, "SOAK")
        self.assertAlmostEqual(s1.soak_accum_s, 1.0, places=9)

        # delta_t = 50 °C > 40 °C -> FAULT latched, saída 0%.
        s2 = engine.step(SensorReading(100.0, aux_temp_c=50.0), 1.0, monotonic_s=2.0)
        self.assertEqual(s2.state, "FAULT")
        self.assertEqual(s2.fault_code, "LOAD_TEMP_DEVIATION")
        self.assertEqual(s2.duty_pct, 0.0)
        self.assertFalse(s2.heater_on)
        self.assertEqual(engine.state, FurnaceState.FAULT)
        self.assertEqual(engine.fault_code, FaultCode.LOAD_TEMP_DEVIATION)

        # Latch: leitura normal seguinte não religa nem sai de FAULT.
        s3 = engine.step(SensorReading(100.0, aux_temp_c=100.0), 1.0, monotonic_s=3.0)
        self.assertEqual(s3.state, "FAULT")
        self.assertEqual(s3.duty_pct, 0.0)
        self.assertFalse(s3.heater_on)

        snap_fault = engine.snapshot()
        self.assertEqual(snap_fault["state"], "FAULT")
        self.assertEqual(snap_fault["fault_state"], "LOAD_TEMP_DEVIATION")
        self.assertEqual(snap_fault["profile_hash"], compute_profile_hash(profile))
        self.assertAlmostEqual(snap_fault["elapsed_soak_s"], 2.0, places=9)

        checkpoint = engine.process_checkpoint
        self.assertIsNotNone(checkpoint)
        assert checkpoint is not None
        self.assertIn(checkpoint["state"], ACTIVE_STATES)
        self.assertEqual(checkpoint["fault_state"], "LOAD_TEMP_DEVIATION")
        self.assertEqual(checkpoint["profile_hash"], compute_profile_hash(profile))
        self.assertAlmostEqual(checkpoint["elapsed_soak_s"], 2.0, places=9)

        # Reset manual obrigatório; não retoma sozinho.
        self.assertTrue(engine.reset_fault())
        self.assertEqual(engine.state, FurnaceState.IDLE)
        s4 = engine.step(SensorReading(100.0, aux_temp_c=100.0), 1.0, monotonic_s=4.0)
        self.assertEqual(s4.state, "IDLE")
        self.assertEqual(s4.duty_pct, 0.0)
        # Checkpoint continua disponível após o reset para retomada manual.
        self.assertEqual(engine.process_checkpoint, checkpoint)

        resumed = ControlEngine(EngineConfig())
        resumed.restore_from_snapshot(checkpoint, 100.0, box_seal_ack=True)
        self.assertEqual(resumed.state, FurnaceState.SOAK)
        self.assertAlmostEqual(resumed.runner.soak_accum_s, 2.0, places=9)
        s5 = resumed.step(SensorReading(100.0, aux_temp_c=100.0), 1.0, monotonic_s=1.0)
        self.assertEqual(s5.state, "SOAK")
        self.assertAlmostEqual(s5.soak_accum_s, 3.0, places=9)

    def test_engine_runaway_and_warn_actions(self):
        runaway_profile = make_carb_profile(
            soak_duration_s=30.0,
            strategy="accumulated_soak",
            max_dpvdt_c_min=20.0,
            runaway_action="FAULT",
        )
        engine = ControlEngine(EngineConfig())
        engine.start(runaway_profile, 100.0, box_seal_ack=True)
        engine.step(SensorReading(100.0), 1.0, monotonic_s=1.0)
        s = engine.step(SensorReading(106.0), 1.0, monotonic_s=2.0)
        self.assertEqual(s.state, "FAULT")
        self.assertEqual(s.fault_code, "RUNAWAY_RATE")
        self.assertEqual(s.duty_pct, 0.0)
        self.assertIsNotNone(engine.process_checkpoint)

        # Aviso (warn) com NOTIFY_AUDIO_CMD mantém o ciclo e sinaliza áudio.
        warn_profile = make_carb_profile(
            soak_duration_s=30.0,
            strategy="accumulated_soak",
            max_dpvdt_c_min=1_000_000.0,
            deviation_warn_c=10.0,
            deviation_crit_c=25.0,
            warn_action="NOTIFY_AUDIO_CMD",
        )
        engine2 = ControlEngine(EngineConfig())
        engine2.start(warn_profile, 100.0, box_seal_ack=True)
        s1 = engine2.step(SensorReading(112.0), 1.0, monotonic_s=1.0)
        self.assertEqual(s1.state, "SOAK")
        self.assertEqual(s1.guard_action, "NOTIFY_AUDIO_CMD")
        self.assertEqual(s1.alarm_codes, "DEVIATION_WARN")
        self.assertTrue(s1.audio_alert)

        # LOG_ONLY registra sem alarme sonoro.
        log_profile = make_carb_profile(
            soak_duration_s=30.0,
            strategy="accumulated_soak",
            max_dpvdt_c_min=1_000_000.0,
            deviation_warn_c=10.0,
            deviation_crit_c=25.0,
            warn_action="LOG_ONLY",
        )
        engine3 = ControlEngine(EngineConfig())
        engine3.start(log_profile, 100.0, box_seal_ack=True)
        s1 = engine3.step(SensorReading(112.0), 1.0, monotonic_s=1.0)
        self.assertEqual(s1.guard_action, "LOG_ONLY")
        self.assertFalse(s1.audio_alert)

    def test_checkpoint_roundtrip_resume_restart_hash_and_box_seal(self):
        profile = make_carb_profile(soak_duration_s=20.0, strategy="accumulated_soak")
        engine = ControlEngine(EngineConfig())
        # Pré-voo: caixa exige confirmação explícita de vedação.
        with self.assertRaises(ValueError):
            engine.start(profile, 100.0, box_seal_ack=False)
        self.assertEqual(engine.state, FurnaceState.IDLE)

        engine.start(profile, 100.0, box_seal_ack=True)
        # PV 1 °C abaixo do alvo (dentro da banda): PID acumula integral.
        for k in range(1, 7):
            engine.step(SensorReading(98.0), 1.0, monotonic_s=float(k))
        snap = engine.snapshot()
        self.assertEqual(snap["profile_hash"], compute_profile_hash(profile))
        self.assertEqual(snap["segment_idx"], 0)
        self.assertEqual(snap["seg_idx"], 0)
        self.assertAlmostEqual(snap["elapsed_soak_s"], 6.0, places=9)
        self.assertTrue(snap["box_seal_ack"])
        self.assertEqual(snap["fault_state"], "")
        self.assertAlmostEqual(snap["last_pv"], 98.0, places=9)
        self.assertAlmostEqual(snap["pid_integral"], engine.pid.integral, places=12)
        self.assertGreater(snap["pid_integral"], 0.0)

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "session_state.json"
            store = StateStore(path)
            store.save(snap)
            self.assertFalse(path.with_suffix(".json.tmp").exists())
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), snap)
            loaded = store.load_interrupted()
            self.assertEqual(loaded, snap)

        # Retomada do último estado válido (novo motor, mesmo processo).
        resumed = ControlEngine(EngineConfig())
        resumed.restore_from_snapshot(snap, 98.0, box_seal_ack=True)
        self.assertTrue(resumed.box_seal_ack)
        self.assertEqual(resumed.profile_hash, snap["profile_hash"])
        self.assertAlmostEqual(resumed.runner.soak_accum_s, 6.0, places=9)
        self.assertAlmostEqual(resumed.pid.integral, snap["pid_integral"], places=12)
        self.assertAlmostEqual(resumed.elapsed_s, snap["elapsed_s"], places=9)

        # Continua contando do acumulado: completa 20 s em mono=14.
        acc_prev = resumed.pid.integral
        integral_mid = None
        mono = 0.0
        state = None
        for k in range(14):
            mono += 1.0
            sample = resumed.step(SensorReading(98.0), 1.0, monotonic_s=mono)
            state = sample.state
            if k < 13:
                self.assertEqual(sample.state, "SOAK")
                self.assertAlmostEqual(sample.soak_accum_s, 7.0 + k, places=9)
            if k == 5:
                integral_mid = resumed.pid.integral
        self.assertNotEqual(state, "SOAK")
        # O integral do PID continua acumulando durante o patamar retomado...
        self.assertIsNotNone(integral_mid)
        self.assertGreater(integral_mid, acc_prev)
        # ...e é zerado ao entrar no resfriamento natural (saída desligada).
        self.assertEqual(resumed.pid.integral, 0.0)

        # Hash divergente ou perfil adulterado -> recusa retomada.
        bad_hash = copy.deepcopy(snap)
        bad_hash["profile_hash"] = "0" * 64
        with self.assertRaises(ValueError):
            ControlEngine(EngineConfig()).restore_from_snapshot(bad_hash, 98.0, box_seal_ack=True)
        tampered = copy.deepcopy(snap)
        tampered["profile"]["name"] = "Outro perfil"
        with self.assertRaises(ValueError):
            ControlEngine(EngineConfig()).restore_from_snapshot(tampered, 98.0, box_seal_ack=True)

        # Retomada de cementação exige nova confirmação de vedação.
        with self.assertRaises(ValueError):
            ControlEngine(EngineConfig()).restore_from_snapshot(snap, 98.0, box_seal_ack=False)

        # Reiniciar segmento: recomeça do zero a partir da temperatura atual.
        restarted = ControlEngine(EngineConfig())
        restarted.restore_from_snapshot(snap, 50.0, restart_segment=True, box_seal_ack=True)
        self.assertEqual(restarted.state, FurnaceState.RAMP)
        self.assertEqual(restarted.runner.seg_idx, 0)
        self.assertAlmostEqual(restarted.runner.soak_accum_s, 0.0, places=9)
        self.assertAlmostEqual(restarted.runner.setpoint_c, 50.0, places=9)


# ---------------------------------------------------------------------------
# CSV: rotação e retenção sem perda de linhas
# ---------------------------------------------------------------------------
class CsvRotationTests(unittest.TestCase):
    def _all_rows(self, directory: Path, stem: str) -> list[list[str]]:
        rows: list[list[str]] = []
        for path in sorted(directory.glob(f"{stem}*.csv")):
            with open(path, newline="", encoding="utf-8") as fh:
                data = list(csv.reader(fh))
            self.assertEqual(data[0], CSV_HEADER, path.name)
            for row in data[1:]:
                self.assertEqual(len(row), 8, (path.name, row))
                rows.append(row)
        return rows

    def test_rotation_keeps_every_row_and_sidecar_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            logger = CsvLogger(
                directory,
                filename="forno_rot.csv",
                flush_interval_s=0.0,
                fsync_interval_s=0.0,
                metadata={"cycle": 1, "profile": "teste"},
                max_bytes=700,
                retention_files=50,
            )
            for i in range(60):
                logger.log(ts_sample(i, elapsed_s=float(i)))
            logger.close()
            self.assertGreaterEqual(len(logger.rotated_files), 3)
            rows = self._all_rows(directory, "forno_rot")
            self.assertEqual(len(rows), 60)
            elapsed = sorted(float(r[1]) for r in rows)
            self.assertEqual(elapsed, [float(i) for i in range(60)])
            # Metadados laterais acompanham os arquivos rotacionados.
            rotated_meta = sorted(directory.glob("forno_rot.rot*.meta.json"))
            self.assertTrue(rotated_meta)
            meta = json.loads(rotated_meta[0].read_text(encoding="utf-8"))
            self.assertEqual(meta["cycles"][0]["profile"], "teste")
            self.assertGreater(CsvLogger.disk_free_bytes(directory), 0)

    def test_retention_limits_rotated_files(self):
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            logger = CsvLogger(
                directory,
                filename="forno_ret.csv",
                flush_interval_s=0.0,
                fsync_interval_s=0.0,
                max_bytes=400,
                retention_files=2,
            )
            for i in range(80):
                logger.log(ts_sample(i, elapsed_s=float(i)))
            logger.close()
            rotated = sorted(directory.glob("forno_ret.rot*.csv"))
            self.assertEqual(len(rotated), 2)
            self.assertTrue((directory / "forno_ret.csv").is_file())
            rows = self._all_rows(directory, "forno_ret")
            self.assertGreater(len(rows), 0)
            self.assertLess(len(rows), 80)


# ---------------------------------------------------------------------------
# UI: pré-voo, gráfico (faixas/marcadores), disco e retomada
# ---------------------------------------------------------------------------
@unittest.skipUnless(_HAS_QT, "PySide6 não disponível neste ambiente")
class CarburizingUiTests(unittest.TestCase):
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
        self.window.show()
        self.app.processEvents()
        self.window._apply_log_dir(str(Path(self.tmp.name) / "logs"))
        self.window.worker.set_time_scale(60.0)
        self.assertTrue(
            self._wait(lambda: self.window.log_path_label.text().startswith(self.tmp.name), 5.0)
        )

    def tearDown(self) -> None:
        self.window._confirm = lambda *a, **k: True
        self.window.close()
        self.app.processEvents()
        self.window.worker.wait(4000)
        self.tmp.cleanup()

    def _wait(self, condition, timeout: float = 10.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.app.processEvents()
            if condition():
                return True
            time.sleep(0.02)
        self.app.processEvents()
        return bool(condition())

    def _select_profile_containing(self, text: str) -> None:
        w = self.window
        for i in range(w.profile_combo.count()):
            if text.lower() in w.profile_combo.itemText(i).lower():
                w.profile_combo.setCurrentIndex(i)
                self.app.processEvents()
                return
        self.fail(f"perfil contendo {text!r} não encontrado no combo")

    def test_editor_roundtrip_preserves_carburizing_process_fields(self):
        w = self.window
        profile = Profile.from_json(LONG_PROFILE_PATH.read_text(encoding="utf-8"))
        w.editor.load_profile(profile)
        self.assertEqual(w.editor._update_validation_label(), [])
        rebuilt = w.editor.build_profile(validate=True)
        self.assertEqual(rebuilt.to_dict(), profile.to_dict())
        self.assertIsNotNone(rebuilt.carburizing)
        self.assertTrue(rebuilt.carburizing.box_seal_required)
        long_idx = next(i for i, s in enumerate(profile.segments) if "difusão longa" in s.name)
        seg = w.editor._row_to_segment(long_idx)
        self.assertEqual(seg.soak_strategy, "accumulated_soak")
        self.assertEqual(seg.soak_duration_s, 86400.0)
        self.assertEqual(seg.soak_tolerance_c, 5.0)
        self.assertEqual(seg.sensor_lag_action, "HOLD_SOAK")
        self.assertEqual(seg.max_dpvdt_c_min, 30.0)

    def test_preflight_panel_checklist_disk_start_guard_and_plot_bands(self):
        from forno_app.ui.plot import _axis_time

        w = self.window
        self._select_profile_containing("ciclo longo")
        if not w.section_carburizing.is_expanded():
            w.section_carburizing.toggle()
        self.app.processEvents()

        profile = w.current_profile()
        self.assertIsNotNone(profile)
        assert profile is not None
        self.assertTrue(profile.is_carburizing)
        self.assertEqual(len(w._preflight_checks), 4)
        joined = " | ".join(cb.text().lower() for cb in w._preflight_checks)
        self.assertIn("vedada", joined)
        self.assertIn("folga de expansão", joined)
        self.assertIn("termopar", joined)
        self.assertIn("corte físico independente", joined)
        self.assertFalse(w._preflight_ready())

        status = w.carb_status_label.text()
        self.assertIn("38h36min", status)
        self.assertIn("mm", status)
        self.assertIn("metalografia", w.carb_disclaimer_label.text().lower())

        # Faixas sombreadas de tolerância dos patamares (3 segmentos com soak).
        bands = w.plot.soak_bands
        self.assertEqual(len(bands), 3)
        self.assertTrue(any(abs(b[2] - 900.0) < 1e-6 and abs(b[3] - 5.0) < 1e-6 for b in bands))
        self.assertTrue(all(b[1] > b[0] for b in bands))
        # Escala de tempo em horas para ciclos longos.
        self.assertTrue(_axis_time(12 * 3600, 40 * 3600).endswith("h"))
        self.assertTrue(_axis_time(300, 600).endswith("min"))
        self.assertTrue(_axis_time(15, 60).endswith("s"))

        # Indicador de espaço em disco (livre e alerta de insuficiência).
        self.assertIn("livres", w.disk_space_label.text())
        with patch("forno_app.ui.main_window.CsvLogger.disk_free_bytes", return_value=50_000_000):
            w._update_disk_space_label(38.0 * 3600.0)
        self.assertIn("insuficiente", w.disk_space_label.text())
        self.assertIn("c92a2a", w.disk_space_label.styleSheet())
        w._render_carburizing_panel(profile)
        self.assertNotIn("insuficiente", w.disk_space_label.text())

        # Sem checklist completo o início é bloqueado com aviso.
        w.connect_btn.click()
        self.assertTrue(self._wait(lambda: w._connected, 5.0), w.conn_status_label.text())
        with patch("forno_app.ui.main_window.QMessageBox.warning") as warn:
            w.start_btn.click()
        self.assertTrue(warn.called)
        self.assertIn("pré-voo", warn.call_args.args[2].lower())
        self.assertEqual(w._current_state, "IDLE")

        for cb in w._preflight_checks:
            cb.setChecked(True)
        w.carb_seal_ack_check.setChecked(True)
        self.assertTrue(w._preflight_ready())
        w.start_btn.click()
        self.assertTrue(
            self._wait(lambda: w._current_state in ("RAMP", "SOAK"), 5.0), w._current_state
        )
        engine = w.worker._engine
        self.assertTrue(engine.box_seal_ack)
        self.assertEqual(engine.profile_hash, compute_profile_hash(engine.base_profile))
        # Checklist é zerado após o início (precisa ser reconfirmado em novo ciclo).
        self.assertFalse(any(cb.isChecked() for cb in w._preflight_checks))
        self.assertFalse(w.carb_seal_ack_check.isChecked())

        # Status ao vivo mostra progresso do patamar e ação/códigos da supervisão.
        live = TelemetrySample(
            timestamp_iso="2026-01-01T00:00:00+00:00",
            elapsed_s=120.0,
            state="HOLD",
            seg_idx=1,
            sp_c=900.0,
            pv_c=870.0,
            duty_pct=0.0,
            fault_code="",
            guard_action="HOLD_SOAK",
            alarm_codes="DEVIATION_CRIT",
            hold_reason="DEVIATION_CRIT",
            soak_accum_s=120.0,
            soak_duration_s=600.0,
            soak_remaining_s=480.0,
        )
        w._on_sample(live)
        live_txt = w.carb_live_label.text()
        self.assertIn("Patamar: 120 / 600 s", live_txt)
        self.assertIn("HOLD_SOAK", live_txt)
        self.assertIn("DEVIATION_CRIT", live_txt)
        self.assertIn("restante 0:08:00", live_txt)
        self.assertIn("c92a2a", w.carb_live_label.styleSheet())

        w.abort_btn.click()
        self.assertTrue(self._wait(lambda: w._current_state == "IDLE", 5.0), w._current_state)

    def test_plot_markers_for_hold_and_alarms(self):
        w = self.window
        w.plot.clear("Teste", 400.0)
        w.plot.add_sample(ts_sample(1.0, state="SOAK", pv_c=100.0))
        w.plot.add_sample(
            ts_sample(
                5.0,
                state="HOLD",
                hold_reason="HOLD_SOAK:DEVIATION_CRIT",
                guard_action="HOLD_SOAK",
                alarm_codes="DEVIATION_CRIT",
            )
        )
        w.plot.add_sample(
            ts_sample(10.0, state="SOAK", guard_action="NOTIFY_AUDIO_CMD", alarm_codes="DEVIATION_WARN")
        )
        w.plot.add_sample(
            ts_sample(
                20.0,
                state="FAULT",
                fault_code="LOAD_TEMP_DEVIATION",
                guard_action="FAULT",
                alarm_codes="DELTA_T_MAX",
            )
        )
        labels = [label for _, label in w.plot.markers]
        self.assertTrue(any("HOLD" in label for label in labels), labels)
        self.assertTrue(any("DEVIATION_CRIT" in label for label in labels), labels)
        self.assertTrue(any("DELTA_T_MAX" in label for label in labels), labels)
        self.assertTrue(any("FALHA" in label for label in labels), labels)

    def test_resume_dialog_modes_pending_connection_and_seal_rejection(self):
        w = self.window
        w.worker.set_time_scale(1.0)
        profile = make_carb_profile(
            soak_duration_s=600.0,
            strategy="accumulated_soak",
            target_c=25.0,
            cooling_end_c=20.0,
        )
        engine = ControlEngine(EngineConfig())
        engine.start(profile, 25.0, box_seal_ack=True)
        for k in range(1, 8):
            engine.step(SensorReading(25.0, aux_temp_c=25.0), 1.0, monotonic_s=float(k))
        snap = engine.snapshot()
        self.assertAlmostEqual(snap["elapsed_soak_s"], 7.0, places=9)
        w.state_store.save(snap)

        # Ainda desconectado: a escolha "Retomar" fica pendente e o forno não liga.
        w._ask_carburizing_resume_mode = lambda s, p: "resume"
        w.check_interrupted_session()
        self.assertIsNotNone(w._pending_resume)
        self.assertEqual(w._current_state, "IDLE")
        self.assertTrue(w.state_store.path.exists())

        # Ao conectar, a retomada pede confirmação de vedação; recusar mantém o checkpoint.
        w._confirm = lambda *a, **k: False
        w.connect_btn.click()
        self.assertTrue(self._wait(lambda: w._connected, 5.0), w.conn_status_label.text())
        self.app.processEvents()
        time.sleep(0.1)
        self.app.processEvents()
        self.assertEqual(w._current_state, "IDLE")
        self.assertTrue(w.state_store.path.exists())
        self.assertFalse(w.worker._engine.box_seal_ack)

        # Aceitar: restaura estado SOAK, acumulado e integral sem religar sozinho antes.
        # Desacelera o passo simulado para conferir o PID restaurado sem corrida com o worker.
        w.worker.set_time_scale(1e-9)
        w._confirm = lambda *a, **k: True
        w._pending_resume = (snap, "resume")
        w._continue_pending_resume()
        self.assertTrue(self._wait(lambda: w._current_state == "SOAK", 5.0), w._current_state)
        self.assertTrue(w.worker._engine.box_seal_ack)
        self.assertGreaterEqual(w.worker._engine.runner.soak_accum_s, 7.0)
        self.assertAlmostEqual(w.worker._engine.pid.integral, snap["pid_integral"], places=9)
        w.worker.set_time_scale(1.0)
        w.abort_btn.click()
        self.assertTrue(self._wait(lambda: w._current_state == "IDLE", 5.0), w._current_state)

        # Reiniciar segmento: recomeça do zero (acumulado < 7 s).
        w.state_store.save(snap)
        w._ask_carburizing_resume_mode = lambda s, p: "restart_segment"
        w.check_interrupted_session()
        self.assertTrue(self._wait(lambda: w._current_state == "SOAK", 5.0), w._current_state)
        self.assertLess(w.worker._engine.runner.soak_accum_s, 7.0)
        w.abort_btn.click()
        self.assertTrue(self._wait(lambda: w._current_state == "IDLE", 5.0), w._current_state)

        # Descartar/Abortar: remove o checkpoint e mantém IDLE.
        w.state_store.save(snap)
        w._ask_carburizing_resume_mode = lambda s, p: "discard"
        w.check_interrupted_session()
        self.assertFalse(w.state_store.path.exists())
        self.assertEqual(w._current_state, "IDLE")


if __name__ == "__main__":
    unittest.main()
