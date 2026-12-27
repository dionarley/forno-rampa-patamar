"""Testes de geometria/massa (WorkpieceSpec), escalonamento de perfis, ganhos
por carga, segurança adaptativa, JSON legado e metadados de CSV."""

from __future__ import annotations

import csv
import json
import math
import tempfile
import unittest
from pathlib import Path

from forno_app.core.engine import ControlEngine, EngineConfig, TelemetrySample
from forno_app.core.geometry import INCH_MM, WorkpieceSpec
from forno_app.core.load_profiles import (
    LoadGainProfile,
    default_gain_profiles,
    resolve_load_tuning,
    select_gain_profile,
)
from forno_app.core.pid import PIDGains
from forno_app.core.profile import PROFILE_SCHEMA_VERSION, Profile, Segment
from forno_app.core.profile_scaler import (
    ScalingPolicy,
    compute_rate_cap,
    compute_soak_delay_min,
    compute_soak_min,
    detect_scaling_preset,
    estimate_profile_duration_s,
    quench_advice,
    scale_profile,
    scale_profile_all_segments,
    scaling_preset_policy,
)
from forno_app.core.safety import SafetyConfig, SensorReading
from forno_app.core.state_machine import FurnaceState, ProfileRunner
from forno_app.io.headless_sim import run_simulation
from forno_app.io.simulator import SimulatedFurnace
from forno_app.storage.csv_logger import CSV_HEADER, CsvLogger


def make_spec(**kwargs) -> WorkpieceSpec:
    base = dict(
        material_liga="SAE_4140",
        geometria="cilindro_solido",
        diametro_mm=50.0,
        comprimento_mm=300.0,
        densidade_kg_m3=7850.0,
    )
    base.update(kwargs)
    return WorkpieceSpec(**base)


def make_profile(
    *,
    policy: ScalingPolicy | None = None,
    workpiece: WorkpieceSpec | None = None,
    segments: list[Segment] | None = None,
    gain_profiles: list[LoadGainProfile] | None = None,
) -> Profile:
    default_segments = [
        Segment(
            name="Pré-aquecimento",
            target_c=650.0,
            ramp_rate_c_h=150.0,
            soak_min=20.0,
            scale_mode="geometry",
            cooling_rate_c_h=120.0,
            cooling_end_c=80.0,
        ),
        Segment(
            name="Austenitização",
            target_c=850.0,
            ramp_rate_c_h=200.0,
            soak_min=45.0,
            scale_mode="geometry",
            controlled_cooling=False,
            cooling_rate_c_h=120.0,
            cooling_end_c=80.0,
        ),
    ]
    return Profile(
        name="Teste escalonado",
        material="SAE 4140",
        max_temp_c=1000.0,
        segments=segments if segments is not None else default_segments,
        schema_version=PROFILE_SCHEMA_VERSION,
        workpiece=workpiece,
        scaling_policy=policy if policy is not None else ScalingPolicy(),
        gain_profiles=list(gain_profiles or []),
    )


class GeometryTests(unittest.TestCase):
    def test_solid_cylinder_mass_section_and_relative_thermal_mass(self):
        spec = make_spec()
        self.assertEqual(spec.validate(), [])
        expected_mass = math.pi * (50.0 ** 2) / 4.0 * 300.0 * 7850.0 * 1e-9
        self.assertAlmostEqual(spec.massa_efetiva_kg, expected_mass, places=9)
        self.assertAlmostEqual(spec.massa_efetiva_kg, 4.624032, places=5)
        self.assertAlmostEqual(spec.espessura_secao_efetiva_mm, 25.0)
        self.assertAlmostEqual(spec.secao_critica_in, 25.0 / INCH_MM, places=12)
        self.assertAlmostEqual(spec.secao_critica_in, 0.984252, places=5)
        self.assertAlmostEqual(spec.massa_termica_relativa, expected_mass, places=9)
        self.assertFalse(spec.massa_override)

    def test_hollow_tube_has_thinner_section_and_less_mass_than_solid(self):
        solid = make_spec()
        tube = make_spec(geometria="tubo_oco", diametro_interno_mm=40.0)
        self.assertEqual(tube.validate(), [])
        expected_tube_mass = math.pi * (50.0 ** 2 - 40.0 ** 2) / 4.0 * 300.0 * 7850.0 * 1e-9
        self.assertAlmostEqual(tube.massa_efetiva_kg, expected_tube_mass, places=9)
        self.assertAlmostEqual(tube.espessura_secao_efetiva_mm, 5.0)
        self.assertAlmostEqual(tube.secao_critica_in, 5.0 / INCH_MM)
        # Mesmo diâmetro externo: tubo tem menos massa e seção crítica bem menor.
        self.assertLess(tube.massa_efetiva_kg, solid.massa_efetiva_kg)
        self.assertLess(tube.secao_critica_in, solid.secao_critica_in)
        self.assertLess(tube.massa_termica_relativa, solid.massa_termica_relativa)

    def test_block_and_custom_geometry(self):
        block = make_spec(geometria="bloco", diametro_mm=40.0, largura_mm=40.0, altura_mm=60.0, comprimento_mm=100.0)
        self.assertEqual(block.validate(), [])
        self.assertAlmostEqual(block.espessura_secao_efetiva_mm, 20.0)  # menor dimensão / 2
        self.assertAlmostEqual(block.massa_efetiva_kg, 40.0 * 60.0 * 100.0 * 7850.0 * 1e-9, places=9)

        custom = WorkpieceSpec(
            material_liga="AA_6061",
            geometria="custom",
            volume_mm3=500000.0,
            espessura_secao_mm=12.5,
            densidade_kg_m3=2700.0,
        )
        self.assertEqual(custom.validate(), [])
        self.assertAlmostEqual(custom.massa_efetiva_kg, 500000.0 * 2700.0 * 1e-9, places=9)
        self.assertAlmostEqual(custom.secao_critica_in, 12.5 / INCH_MM)

    def test_mass_override_and_serialization(self):
        spec = make_spec(massa_kg=7.5)
        self.assertTrue(spec.massa_override)
        self.assertAlmostEqual(spec.massa_efetiva_kg, 7.5)
        self.assertAlmostEqual(spec.massa_termica_relativa, 7.5)
        data = spec.to_dict()
        restored = WorkpieceSpec.from_dict(data)
        self.assertEqual(restored.to_dict(), data)
        # JSON sem a chave massa_override: massa_kg positiva explícita é tratada
        # como sobrescrita; massa_kg ausente ou <= 0 usa a massa calculada.
        legacy_like = dict(data)
        legacy_like.pop("massa_override")
        restored2 = WorkpieceSpec.from_dict(legacy_like)
        self.assertTrue(restored2.massa_override)
        self.assertAlmostEqual(restored2.massa_efetiva_kg, 7.5)
        no_mass = dict(legacy_like)
        no_mass["massa_kg"] = None
        restored3 = WorkpieceSpec.from_dict(no_mass)
        self.assertFalse(restored3.massa_override)
        self.assertAlmostEqual(restored3.massa_efetiva_kg, spec.massa_calculada_kg, places=6)

    def test_invalid_workpieces_rejected(self):
        self.assertTrue(make_spec(diametro_mm=0.0).validate())
        self.assertTrue(make_spec(comprimento_mm=-1.0).validate())
        self.assertTrue(make_spec(geometria="tubo_oco", diametro_interno_mm=None).validate())
        self.assertTrue(make_spec(geometria="tubo_oco", diametro_interno_mm=50.0).validate())
        self.assertTrue(make_spec(densidade_kg_m3=0.0).validate())
        self.assertTrue(make_spec(espessura_secao_mm=-2.0).validate())
        self.assertTrue(make_spec(geometria="custom").validate())
        with self.assertRaises(ValueError):
            make_spec(geometria="esfera").validated()


class ScalingPolicyTests(unittest.TestCase):
    def test_soak_formula_floor_and_ceiling_clamping(self):
        policy = ScalingPolicy()
        spec = make_spec()
        soak, clamped = compute_soak_min(policy, spec)
        self.assertAlmostEqual(soak, 20.0 + 15.0 * spec.secao_critica_in, places=9)
        self.assertEqual(clamped, "")

        floor_policy = ScalingPolicy(soak_base_min=0.0, soak_min_per_in=0.1, soak_floor_min=10.0)
        self.assertEqual(compute_soak_min(floor_policy, spec), (10.0, "piso"))

        ceiling_policy = ScalingPolicy(soak_base_min=20.0, soak_min_per_in=10000.0, soak_ceiling_min=480.0)
        self.assertEqual(compute_soak_min(ceiling_policy, spec), (480.0, "teto"))

    def test_soak_min_per_mm_overrides_per_in_clamps_and_roundtrips(self):
        spec = make_spec()  # 25 mm de seção efetiva
        policy = ScalingPolicy(soak_base_min=20.0, soak_min_per_in=15.0, soak_min_per_mm=3.0)
        soak, clamped = compute_soak_min(policy, spec)
        self.assertAlmostEqual(soak, 20.0 + 3.0 * 25.0, places=9)
        self.assertEqual(clamped, "")
        legacy = ScalingPolicy(soak_base_min=20.0, soak_min_per_in=15.0)
        legacy_soak, legacy_clamped = compute_soak_min(legacy, spec)
        self.assertAlmostEqual(legacy_soak, 20.0 + 15.0 * spec.secao_critica_in, places=9)
        self.assertEqual(legacy_clamped, "")

        ceiling = ScalingPolicy(soak_base_min=20.0, soak_min_per_mm=100.0, soak_ceiling_min=480.0)
        self.assertEqual(compute_soak_min(ceiling, spec), (480.0, "teto"))
        floor = ScalingPolicy(soak_base_min=0.0, soak_min_per_mm=0.05, soak_floor_min=10.0)
        self.assertEqual(compute_soak_min(floor, spec), (10.0, "piso"))
        self.assertTrue(ScalingPolicy(soak_min_per_mm=-0.1).validate())
        self.assertTrue(ScalingPolicy(soak_min_per_mm=1.0).validate() == [])

        data = policy.to_dict()
        self.assertEqual(data["soak_min_per_mm"], 3.0)
        self.assertEqual(ScalingPolicy.from_dict(data).to_dict(), data)
        legacy_data = dict(data)
        legacy_data.pop("soak_min_per_mm")
        self.assertEqual(ScalingPolicy.from_dict(legacy_data).soak_min_per_mm, 0.0)

    def test_scale_profile_uses_mm_rule_and_preserves_process_metadata(self):
        spec = make_spec()  # 25 mm
        policy = ScalingPolicy(
            enabled=True,
            soak_base_min=15.0,
            soak_min_per_in=15.0,
            soak_min_per_mm=3.0,
        )
        seg = Segment(
            name="Austenitização",
            target_c=850.0,
            ramp_rate_c_h=400.0,
            soak_min=20.0,
            scale_mode="geometry",
        )
        profile = make_profile(policy=policy, workpiece=spec, segments=[seg])
        profile.cooling_medium = "oleo"
        profile.atmosphere = "ar"
        profile.soak_rule_min_per_mm = 3.0
        profile.taxonomy_path = "Têmpera e revenimento > Eixos > SAE 4140"
        profile.catalog_version = "2026.12-open.9"
        profile.data_source_ref = "data/alloys_open/catalog.json#teste"
        profile.validated()

        result = scale_profile(profile)
        adjusted = result.profile.segments[0]
        self.assertAlmostEqual(adjusted.soak_min, 15.0 + 3.0 * 25.0, places=6)
        soak_diff = next(
            d for d in result.diffs if d.segment_index == 0 and d.field == "soak_min"
        )
        self.assertIn("15 + 3×25.000 mm", soak_diff.rule)
        self.assertIn("90.0 min", soak_diff.rule)
        # Metadados de processo/catálogo preservados no perfil escalonado.
        self.assertEqual(result.profile.cooling_medium, "oleo")
        self.assertEqual(result.profile.atmosphere, "ar")
        self.assertEqual(result.profile.soak_rule_min_per_mm, 3.0)
        self.assertEqual(result.profile.taxonomy_path, profile.taxonomy_path)
        self.assertEqual(result.profile.catalog_version, profile.catalog_version)
        self.assertEqual(result.profile.data_source_ref, profile.data_source_ref)

    def test_rate_caps_scale_with_thickness_and_mass_and_clamp(self):
        policy = ScalingPolicy()
        ref = make_spec(espessura_secao_mm=25.0, massa_kg=1.0)
        thick = make_spec(espessura_secao_mm=50.0, massa_kg=1.0)
        heavy = make_spec(espessura_secao_mm=25.0, massa_kg=8.0)
        cap_ref = compute_rate_cap(policy, ref)
        self.assertLess(compute_rate_cap(policy, thick), cap_ref)
        self.assertLess(compute_rate_cap(policy, heavy), cap_ref)
        self.assertAlmostEqual(cap_ref, 600.0)  # referência: 25 mm e 1 kg
        # Piso e teto da política limitam o teto calculado.
        thin = make_spec(espessura_secao_mm=1.0, massa_kg=1.0)
        low = ScalingPolicy(ramp_ceiling_c_h=100.0, ramp_cap_base_c_h=600.0)
        self.assertAlmostEqual(compute_rate_cap(low, thin), 100.0)
        high = ScalingPolicy(ramp_floor_c_h=80.0, ramp_cap_base_c_h=50.0)
        self.assertAlmostEqual(compute_rate_cap(high, ref), 80.0)
        # Resfriamento tem fórmula e limites próprios.
        cool = ScalingPolicy()
        self.assertAlmostEqual(compute_rate_cap(cool, make_spec(espessura_secao_mm=25.0, massa_kg=1.0), cooling=True), 300.0)

    def test_soak_delay_clamped_to_max(self):
        policy = ScalingPolicy(soak_delay_per_in_min=100.0, soak_delay_max_min=60.0)
        spec = make_spec()
        self.assertAlmostEqual(compute_soak_delay_min(policy, spec), 60.0)
        policy2 = ScalingPolicy(soak_delay_per_in_min=5.0)
        self.assertAlmostEqual(compute_soak_delay_min(policy2, spec), 5.0 * spec.secao_critica_in)
        self.assertEqual(compute_soak_delay_min(ScalingPolicy(), spec), 0.0)

    def test_scale_profile_adjusts_geometry_segments_and_respects_fixed_override(self):
        spec = make_spec()
        policy = ScalingPolicy(
            enabled=True,
            soak_base_min=20.0,
            soak_min_per_in=15.0,
            ramp_cap_base_c_h=180.0,
            soak_delay_per_in_min=5.0,
        )
        segments = [
            Segment(name="Geo 1", target_c=650.0, ramp_rate_c_h=150.0, soak_min=20.0, scale_mode="geometry"),
            Segment(name="Fixo", target_c=700.0, ramp_rate_c_h=60.0, soak_min=10.0, scale_mode="fixed"),
            Segment(
                name="Geo 2",
                target_c=850.0,
                ramp_rate_c_h=400.0,
                soak_min=45.0,
                scale_mode="geometry",
                controlled_cooling=True,
                cooling_rate_c_h=1000.0,
                cooling_end_c=80.0,
            ),
        ]
        profile = make_profile(policy=policy, workpiece=spec, segments=segments)
        profile.validated()
        original_dict = profile.to_dict()
        result = scale_profile(profile)
        # Perfil original não é modificado.
        self.assertEqual(profile.to_dict(), original_dict)

        adjusted = result.profile.segments
        cap = 180.0 * (1.0 / spec.massa_efetiva_kg) ** 0.25
        self.assertAlmostEqual(adjusted[0].ramp_rate_c_h, cap, places=6)
        self.assertLess(adjusted[0].ramp_rate_c_h, 150.0)
        self.assertAlmostEqual(adjusted[0].soak_min, 20.0 + 15.0 * spec.secao_critica_in, places=6)
        self.assertAlmostEqual(adjusted[0].soak_delay_min, 5.0 * spec.secao_critica_in, places=6)

        # Segmento fixo: override explícito não é alterado pela política.
        self.assertEqual(adjusted[1].ramp_rate_c_h, 60.0)
        self.assertEqual(adjusted[1].soak_min, 10.0)
        self.assertEqual(adjusted[1].soak_delay_min, 0.0)

        # Segundo segmento: rampa limitada, patamar base (45 min) preservado
        # por ser maior que o calculado, resfriamento controlado limitado.
        self.assertAlmostEqual(adjusted[2].ramp_rate_c_h, cap, places=6)
        self.assertEqual(adjusted[2].soak_min, 45.0)
        cool_cap = 300.0 * (1.0 / spec.massa_efetiva_kg) ** 0.25
        self.assertAlmostEqual(adjusted[2].cooling_rate_c_h, cool_cap, places=6)

        diff_fields = {(d.segment_index, d.field) for d in result.changed_diffs}
        self.assertIn((0, "ramp_rate_c_h"), diff_fields)
        self.assertIn((0, "soak_min"), diff_fields)
        self.assertIn((0, "soak_delay_min"), diff_fields)
        self.assertIn((2, "ramp_rate_c_h"), diff_fields)
        self.assertIn((2, "cooling_rate_c_h"), diff_fields)
        self.assertFalse(any(d.segment_index == 1 and d.changed for d in result.changed_diffs))
        self.assertEqual(result.adjusted_segments, [0, 2])
        # Formato do diff: valor_base -> valor_ajustado
        text = result.changed_lines_pt()[0]
        self.assertIn("→", text)
        self.assertIn("°C/h", text)
        # Alerta de meio de têmpera para seção 0,984 in (exige óleo/agitação).
        self.assertEqual(result.quench_medium, "oleo_aquecido_agitado")
        self.assertIn("óleo aquecido", result.quench_alert)
        self.assertTrue(result.total_duration_s > 0.0)
        self.assertEqual(result.to_dict()["adjusted_segments"], [0, 2])

    def test_ramp_is_never_accelerated_above_base_value(self):
        spec = make_spec()
        policy = ScalingPolicy(enabled=True, ramp_cap_base_c_h=600.0)
        seg = Segment(name="Lenta", target_c=200.0, ramp_rate_c_h=50.0, soak_min=0.0, scale_mode="geometry")
        result = scale_profile(make_profile(policy=policy, workpiece=spec, segments=[seg]))
        self.assertEqual(result.profile.segments[0].ramp_rate_c_h, 50.0)
        self.assertFalse(any(d.field == "ramp_rate_c_h" and d.changed for d in result.diffs))

    def test_disabled_policy_leaves_segments_untouched(self):
        spec = make_spec()
        policy = ScalingPolicy(enabled=False)
        profile = make_profile(policy=policy, workpiece=spec)
        result = scale_profile(profile)
        self.assertEqual(result.changed_diffs, [])
        self.assertEqual(result.adjusted_segments, [])
        self.assertEqual(
            [s.to_dict() for s in result.profile.segments],
            [s.to_dict() for s in profile.segments],
        )

    def test_enabled_policy_without_workpiece_is_invalid(self):
        profile = make_profile(policy=ScalingPolicy(enabled=True), workpiece=None)
        self.assertTrue(any("workpiece" in e for e in profile.validate()))
        with self.assertRaises(ValueError):
            scale_profile(profile)

    def test_quench_medium_thresholds(self):
        policy = ScalingPolicy()
        thin = make_spec(diametro_mm=10.0)  # raio 5 mm = 0,197 in <= 0,25
        medium = make_spec(diametro_mm=20.0)  # raio 10 mm = 0,394 in
        thick = make_spec(diametro_mm=40.0)  # raio 20 mm = 0,787 in >= 0,60
        self.assertEqual(quench_advice(policy, thin), ("ar_calmo", ""))
        self.assertEqual(quench_advice(policy, medium), ("resfriamento_rapido", ""))
        medio, alerta = quench_advice(policy, thick)
        self.assertEqual(medio, "oleo_aquecido_agitado")
        self.assertIn("óleo aquecido", alerta)

    def test_policy_validation_rejects_inconsistent_limits(self):
        self.assertTrue(ScalingPolicy(soak_floor_min=50.0, soak_ceiling_min=10.0).validate())
        self.assertTrue(ScalingPolicy(ramp_floor_c_h=10.0, ramp_ceiling_c_h=5.0).validate())
        self.assertTrue(ScalingPolicy(quench_air_max_in=0.8, quench_oil_threshold_in=0.5).validate())
        self.assertTrue(ScalingPolicy(version=99).validate())
        with self.assertRaises(ValueError):
            ScalingPolicy.from_dict({"version": 1, "soak_base_min": "abc"})


class LoadGainAndSafetyTests(unittest.TestCase):
    def test_gain_profile_selected_by_mass_and_specificity(self):
        spec = make_spec()  # ~4,624 kg -> faixa 0,5–5 kg
        band = select_gain_profile(spec)
        self.assertIsNotNone(band)
        self.assertEqual(band.name, "Carga média (0,5 a 5 kg)")
        self.assertEqual((band.kp, band.ki, band.kd, band.ssr_window_s), (3.0, 0.04, 400.0, 2.0))
        # Faixas mais pesadas mudam ganhos/janela.
        heavy = select_gain_profile(make_spec(diametro_mm=150.0, comprimento_mm=600.0))
        self.assertIsNotNone(heavy)
        self.assertGreaterEqual(heavy.min_mass_kg, 25.0)
        self.assertEqual(heavy.name, "Carga muito pesada (> 25 kg)")
        # Perfil específico para a liga tem prioridade sobre faixa genérica.
        custom = LoadGainProfile("4140 médio", 3.0, 6.0, 4.1, 0.05, 510.0, 2.5, material_liga="SAE_4140")
        generic = LoadGainProfile("Genérico", 0.0, 10.0, 1.0, 0.01, 10.0, 1.0)
        chosen = select_gain_profile(spec, [generic, custom])
        self.assertEqual(chosen.name, "4140 médio")
        # Nome explícito força o perfil.
        forced = make_spec(gain_profile="Genérico")
        self.assertEqual(select_gain_profile(forced, [generic, custom]).name, "Genérico")

    def test_resolve_load_tuning_respects_workpiece_and_policy(self):
        profile = make_profile(policy=ScalingPolicy(enabled=True), workpiece=make_spec())
        base = PIDGains(1.0, 0.01, 50.0)
        gains, window, band = resolve_load_tuning(profile, base, 1.5)
        self.assertEqual((gains.kp, gains.ki, gains.kd), (3.0, 0.04, 400.0))
        self.assertEqual(window, 2.0)
        self.assertIsNotNone(band)

        # Sem peça: mantém base.
        no_spec = make_profile(policy=ScalingPolicy(enabled=False), workpiece=None)
        gains2, window2, band2 = resolve_load_tuning(no_spec, base, 1.5)
        self.assertEqual(gains2, base)
        self.assertEqual(window2, 1.5)
        self.assertIsNone(band2)

        # Política pode desativar perfis de carga.
        off = make_profile(
            policy=ScalingPolicy(enabled=True, use_load_gain_profiles=False),
            workpiece=make_spec(),
        )
        gains3, window3, band3 = resolve_load_tuning(off, base, 1.5)
        self.assertEqual(gains3, base)
        self.assertIsNone(band3)

    def test_safety_limits_scale_with_mass_and_cap(self):
        base = SafetyConfig()
        self.assertEqual(base.load_scale_for_mass(None), 1.0)
        self.assertEqual(base.load_scale_for_mass(0.0), 1.0)
        self.assertEqual(base.load_scale_for_mass(0.5), 1.0)
        mass = 8.0
        scaled = base.scaled_for_mass(mass)
        expected = mass ** base.load_lag_exponent
        self.assertAlmostEqual(scaled.load_scale_applied, expected, places=9)
        self.assertAlmostEqual(scaled.freeze_time_s, base.freeze_time_s * expected)
        self.assertAlmostEqual(scaled.sp_overshoot_time_s, base.sp_overshoot_time_s * expected)
        self.assertAlmostEqual(scaled.runaway_rise_c, base.runaway_rise_c * expected)
        self.assertGreater(scaled.sp_overshoot_margin_c, base.sp_overshoot_margin_c)
        # Cargas extremas ficam limitadas pelo teto max_load_scale.
        huge = base.scaled_for_mass(1.0e12)
        self.assertAlmostEqual(huge.load_scale_applied, base.max_load_scale)

    def test_engine_applies_scaled_profile_gains_and_safety(self):
        spec = make_spec()
        policy = ScalingPolicy(
            enabled=True,
            ramp_cap_base_c_h=180.0,
            soak_delay_per_in_min=5.0,
            use_load_gain_profiles=True,
        )
        profile = make_profile(policy=policy, workpiece=spec)
        base_cfg = EngineConfig(pid_gains=PIDGains(1.0, 0.01, 50.0), ssr_window_s=1.5, safety=SafetyConfig())
        engine = ControlEngine(base_cfg)
        engine.start(profile, 25.0)

        self.assertEqual(engine.state, FurnaceState.RAMP)
        # Perfil efetivo escalonado; base preservado com valores originais.
        self.assertIsNotNone(engine.base_profile)
        self.assertIsNotNone(engine.scaling_result)
        self.assertEqual(engine.base_profile.segments[0].ramp_rate_c_h, 150.0)
        cap = 180.0 * (1.0 / spec.massa_efetiva_kg) ** 0.25
        self.assertAlmostEqual(engine.profile.segments[0].ramp_rate_c_h, cap, places=6)
        self.assertAlmostEqual(engine.profile.segments[0].soak_delay_min, 5.0 * spec.secao_critica_in, places=6)
        # Ganhos por faixa de carga (4,624 kg -> carga média).
        self.assertEqual(engine.pid.gains.kp, 3.0)
        self.assertEqual(engine.ssr.window_s, 2.0)
        self.assertIsNotNone(engine.active_gain_profile)
        self.assertEqual(engine.active_gain_profile.name, "Carga média (0,5 a 5 kg)")
        # Limites de segurança proporcionais à massa.
        self.assertAlmostEqual(engine.effective_safety_config.load_scale_applied, spec.massa_efetiva_kg ** 0.35, places=6)
        self.assertGreater(engine.safety.config.freeze_time_s, base_cfg.safety.freeze_time_s)

        eff = engine.effective_config_dict()
        self.assertEqual(eff["kp"], 3.0)
        self.assertEqual(eff["ssr_window_s"], 2.0)
        self.assertEqual(eff["gain_profile"], "Carga média (0,5 a 5 kg)")
        self.assertAlmostEqual(eff["load_scale_factor"], spec.massa_efetiva_kg ** 0.35, places=6)
        self.assertAlmostEqual(eff["workpiece"]["massa_kg"], 4.624032, places=5)
        self.assertAlmostEqual(eff["workpiece"]["secao_critica_in"], 0.984252, places=5)

        # Iniciar um segundo ciclo sem peça restaura ganhos/janela-base do usuário.
        plain = make_profile(
            policy=ScalingPolicy(enabled=False),
            workpiece=None,
            segments=[
                Segment(
                    name="Sem peça",
                    target_c=100.0,
                    ramp_rate_c_h=600.0,
                    soak_min=0.0,
                    cooling_end_c=50.0,
                )
            ],
        )
        engine.start(plain, 25.0)
        self.assertIsNone(engine.active_gain_profile)
        self.assertEqual(engine.pid.gains, PIDGains(1.0, 0.01, 50.0))
        self.assertEqual(engine.ssr.window_s, 1.5)
        self.assertEqual(engine.effective_safety_config.load_scale_applied, 1.0)
        # Restaura o ciclo escalonado para conferir os metadados abaixo.
        engine.start(profile, 25.0)

        meta = engine.cycle_metadata()
        self.assertEqual(meta["profile"]["schema_version"], PROFILE_SCHEMA_VERSION)
        self.assertEqual(meta["workpiece"]["geometria"], "cilindro_solido")
        self.assertIn("scaling", meta)
        self.assertTrue(meta["scaling"]["policy_enabled"])
        self.assertTrue(meta["scaling"]["changed_diffs"])
        self.assertEqual(meta["effective_config"]["gain_profile"], "Carga média (0,5 a 5 kg)")

        # Um passo de controle continua funcional e entrega setpoint em rampa.
        sample = engine.step(SensorReading(temp_c=25.0), 1.0)
        self.assertEqual(sample.state, "RAMP")
        self.assertGreater(sample.duty_pct, 0.0)

    def test_soak_delay_consumed_before_soak_timer(self):
        profile = make_profile(
            policy=ScalingPolicy(enabled=False),
            workpiece=None,
            segments=[
                Segment(
                    name="Com atraso",
                    target_c=100.0,
                    ramp_rate_c_h=3600.0,
                    soak_min=0.05,       # 3 s
                    soak_delay_min=0.05,  # 3 s
                    cooling_end_c=50.0,
                )
            ],
        )
        runner = ProfileRunner(soak_tolerance_c=2.0)
        runner.start(profile, 100.0)
        out = runner.tick(100.0, 1.0)  # consome 1 s do atraso de 3 s
        self.assertEqual(out.state, FurnaceState.SOAK)
        self.assertAlmostEqual(out.soak_remaining_s, 5.0, places=6)
        out = runner.tick(100.0, 4.0)  # 2 s restantes de atraso + 2 s de patamar
        self.assertEqual(out.state, FurnaceState.SOAK)
        self.assertAlmostEqual(out.soak_remaining_s, 1.0, places=6)
        out = runner.tick(100.0, 1.0)  # completa o 1 s restante de patamar
        self.assertEqual(out.state, FurnaceState.COOL)
        self.assertAlmostEqual(estimate_profile_duration_s(profile, 100.0), 6.0, places=6)


class ProfilePersistenceTests(unittest.TestCase):
    def test_legacy_schema_v1_json_loads_with_defaults(self):
        legacy = {
            "schema_version": 1,
            "name": "Legado v1",
            "description": "sem workpiece",
            "material": "SAE 1045",
            "max_temp_c": 900.0,
            "segments": [
                {
                    "name": "Rampa",
                    "target_c": 200.0,
                    "ramp_rate_c_h": 120.0,
                    "soak_min": 10.0,
                    "controlled_cooling": False,
                    "cooling_rate_c_h": 100.0,
                    "cooling_end_c": 80.0,
                }
            ],
        }
        profile = Profile.from_json(json.dumps(legacy))
        self.assertEqual(profile.schema_version, PROFILE_SCHEMA_VERSION)
        self.assertIsNone(profile.workpiece)
        self.assertFalse(profile.scaling_policy.enabled)
        self.assertEqual(profile.gain_profiles, [])
        seg = profile.segments[0]
        self.assertEqual(seg.scale_mode, "fixed")
        self.assertEqual(seg.soak_delay_min, 0.0)
        # Escalonamento desligado não altera nada.
        result = scale_profile(profile)
        self.assertEqual(result.adjusted_segments, [])
        self.assertEqual(result.profile.segments[0].ramp_rate_c_h, 120.0)
        # Serializa no schema atual com blocos novos e recarrega igual.
        data = profile.to_dict()
        self.assertEqual(data["schema_version"], PROFILE_SCHEMA_VERSION)
        self.assertIsNone(data["workpiece"])
        self.assertIn("scaling_policy", data)
        self.assertIn("gain_profiles", data)
        self.assertIn("scale_mode", data["segments"][0])
        self.assertEqual(Profile.from_dict(data).to_dict(), data)

    def test_schema_v2_with_workpiece_policy_and_gains_roundtrip(self):
        policy = ScalingPolicy(enabled=True, soak_delay_per_in_min=2.5)
        spec = make_spec(massa_kg=5.0)
        gains = default_gain_profiles()[:2]
        profile = make_profile(policy=policy, workpiece=spec, gain_profiles=gains)
        data = profile.to_dict()
        restored = Profile.from_dict(data)
        self.assertEqual(restored.to_dict(), data)
        self.assertTrue(restored.scaling_policy.enabled)
        self.assertEqual(restored.workpiece.massa_kg, 5.0)
        self.assertTrue(restored.workpiece.massa_override)
        self.assertEqual(len(restored.gain_profiles), 2)
        self.assertEqual(restored.segments[0].scale_mode, "geometry")

    def test_invalid_schema_workpiece_and_policy_rejected(self):
        base = {
            "schema_version": 3,
            "name": "Futuro",
            "segments": [{"name": "S", "target_c": 100.0, "ramp_rate_c_h": 100.0}],
        }
        with self.assertRaises(ValueError):
            Profile.from_dict(base)
        bad_seg = {
            "schema_version": 2,
            "name": "Modo inválido",
            "segments": [{"name": "S", "target_c": 100.0, "ramp_rate_c_h": 100.0, "scale_mode": "turbo"}],
        }
        # Segment.from_dict valida no momento da carga.
        with self.assertRaises(ValueError):
            Profile.from_dict(bad_seg)
        bad_workpiece = {
            "schema_version": 2,
            "name": "Peça inválida",
            "workpiece": {"geometria": "tubo_oco", "diametro_mm": 50.0, "comprimento_mm": 100.0},
            "segments": [{"name": "S", "target_c": 100.0, "ramp_rate_c_h": 100.0}],
        }
        with self.assertRaises(ValueError):
            Profile.from_dict(bad_workpiece)
        bad_policy = {
            "schema_version": 2,
            "name": "Política inválida",
            "scaling_policy": {"version": 99, "enabled": True},
            "segments": [{"name": "S", "target_c": 100.0, "ramp_rate_c_h": 100.0}],
        }
        with self.assertRaises(ValueError):
            Profile.from_dict(bad_policy)

    def test_shipped_scaled_example_profile(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "profiles"
            / "sae4140_tempera_oleo_eixo_escalonado.json"
        )
        self.assertTrue(path.is_file())
        profile = Profile.from_json(path.read_text(encoding="utf-8"))
        self.assertEqual(profile.validate(), [])
        self.assertEqual(profile.schema_version, PROFILE_SCHEMA_VERSION)
        self.assertIsNotNone(profile.workpiece)
        self.assertAlmostEqual(profile.workpiece.massa_efetiva_kg, 4.624032, places=4)
        self.assertAlmostEqual(profile.workpiece.secao_critica_in, 0.984252, places=4)
        self.assertTrue(profile.scaling_policy.enabled)
        result = scale_profile(profile)
        self.assertEqual(result.adjusted_segments, [0, 1])
        self.assertEqual(result.quench_medium, "oleo_aquecido_agitado")
        self.assertTrue(result.quench_alert)
        self.assertLess(result.profile.segments[1].ramp_rate_c_h, 200.0)
        self.assertGreater(result.profile.segments[0].soak_min, 20.0)
        self.assertGreater(result.profile.segments[0].soak_delay_min, 0.0)
        gains, window, band = resolve_load_tuning(profile)
        self.assertIsNotNone(band)
        self.assertEqual(band.name, "Eixo médio (2 a 8 kg)")
        self.assertAlmostEqual(gains.kp, 3.2)
        self.assertAlmostEqual(window, 2.5)


class HeadlessMetadataTests(unittest.TestCase):
    def test_headless_simulation_reports_scaled_cycle_and_sidecar(self):
        spec = WorkpieceSpec(
            material_liga="SAE_4140",
            geometria="custom",
            volume_mm3=100000.0,
            espessura_secao_mm=10.0,
            densidade_kg_m3=7850.0,
        )
        policy = ScalingPolicy(enabled=True, ramp_cap_base_c_h=600.0)
        profile = make_profile(
            policy=policy,
            workpiece=spec,
            segments=[
                Segment(
                    name="Curto escalonado",
                    target_c=60.0,
                    ramp_rate_c_h=3600.0,
                    soak_min=0.05,
                    scale_mode="geometry",
                    controlled_cooling=True,
                    cooling_rate_c_h=6000.0,
                    cooling_end_c=50.0,
                )
            ],
        )
        profile.max_temp_c = 120.0
        with tempfile.TemporaryDirectory() as tmp:
            result = run_simulation(
                profile,
                dt_s=1.0,
                max_hours=6.0,
                log_dir=tmp,
                furnace=SimulatedFurnace(t_initial_c=25.0, noise_sigma_c=0.0),
                quiet=True,
            )
            self.assertEqual(result["state"], "DONE")
            self.assertIsNotNone(result["workpiece"])
            self.assertEqual(result["workpiece"]["geometria"], "custom")
            self.assertTrue(result["scaling"]["policy_enabled"])
            self.assertIn("changed_diffs", result["scaling"])
            self.assertTrue(result["effective_config"]["gain_profile"])
            self.assertTrue(Path(result["log_path"]).is_file())
            meta_path = Path(result["metadata_path"])
            self.assertTrue(meta_path.is_file())
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            self.assertEqual(meta["cycles"][0]["workpiece"]["geometria"], "custom")
            self.assertTrue(meta["cycles"][0]["effective_config"]["workpiece"]["massa_override"] is False)


class CsvMetadataTests(unittest.TestCase):
    def test_sidecar_metadata_preserves_csv_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = ControlEngine(
                EngineConfig(pid_gains=PIDGains(1.0, 0.01, 50.0), ssr_window_s=1.5, safety=SafetyConfig())
            )
            spec = make_spec()
            policy = ScalingPolicy(enabled=True, ramp_cap_base_c_h=180.0)
            profile = make_profile(policy=policy, workpiece=spec)
            engine.start(profile, 25.0)
            logger = CsvLogger(tmp, filename="forno_teste.csv")
            try:
                sample = TelemetrySample(
                    timestamp_iso="2026-01-01T12:00:00.000+00:00",
                    elapsed_s=0.0,
                    state="RAMP",
                    seg_idx=0,
                    sp_c=25.0,
                    pv_c=25.0,
                    duty_pct=50.0,
                    fault_code="",
                )
                logger.log(sample)
                meta_path = logger.write_metadata(engine.cycle_metadata())
                self.assertTrue(meta_path.is_file())
                self.assertEqual(meta_path.name, "forno_teste.meta.json")
                logger.write_metadata(engine.cycle_metadata())
                logger.close()
            finally:
                pass

            with open(Path(tmp) / "forno_teste.csv", newline="", encoding="utf-8") as fh:
                rows = list(csv.reader(fh))
            self.assertEqual(rows[0], CSV_HEADER)
            self.assertEqual(
                CSV_HEADER,
                [
                    "timestamp_iso",
                    "elapsed_s",
                    "state",
                    "seg_idx",
                    "sp_c",
                    "pv_c",
                    "duty_pct",
                    "fault_code",
                ],
            )
            self.assertEqual(len(rows), 2)
            self.assertEqual(len(rows[1]), 8)

            meta = json.loads((Path(tmp) / "forno_teste.meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["schema_version"], 1)
            self.assertEqual(meta["csv_file"], "forno_teste.csv")
            self.assertEqual(len(meta["cycles"]), 2)
            cycle = meta["cycles"][0]
            self.assertEqual(cycle["workpiece"]["geometria"], "cilindro_solido")
            self.assertAlmostEqual(cycle["workpiece"]["massa_kg"], 4.624032, places=5)
            self.assertAlmostEqual(cycle["workpiece"]["secao_critica_in"], 0.984252, places=5)
            self.assertEqual(cycle["effective_config"]["gain_profile"], "Carga média (0,5 a 5 kg)")
            self.assertAlmostEqual(cycle["effective_config"]["kp"], 3.0)
            self.assertAlmostEqual(cycle["effective_config"]["ssr_window_s"], 2.0)
            self.assertTrue(cycle["scaling"]["policy_enabled"])
            self.assertTrue(cycle["scaling"]["changed_diffs"])
            self.assertGreater(cycle["effective_config"]["load_scale_factor"], 1.0)


class ScalingPresetAndAllSegmentsTests(unittest.TestCase):
    def test_presets_validate_and_are_detected(self) -> None:
        for name in ("padrao", "conservador", "rapido"):
            policy = scaling_preset_policy(name)
            self.assertEqual(policy.validate(), [])
            self.assertEqual(detect_scaling_preset(policy), name)
        self.assertGreater(
            scaling_preset_policy("conservador").soak_min_per_mm,
            scaling_preset_policy("padrao").soak_min_per_mm,
        )
        custom = scaling_preset_policy("padrao")
        custom.ramp_cap_base_c_h = 123.0
        self.assertEqual(detect_scaling_preset(custom), "personalizado")
        self.assertEqual(detect_scaling_preset(None), "padrao")
        with self.assertRaises(ValueError):
            scaling_preset_policy("inexistente")

    def test_all_segments_runtime_does_not_mutate_base_profile(self) -> None:
        segments = [
            Segment(
                name="Aquecimento",
                target_c=850.0,
                ramp_rate_c_h=600.0,
                soak_min=10.0,
                scale_mode="fixed",
                cooling_rate_c_h=120.0,
                cooling_end_c=80.0,
            )
        ]
        profile = make_profile(
            policy=scaling_preset_policy("conservador", enabled=False),
            segments=segments,
        )
        spec = make_spec(diametro_mm=100.0, comprimento_mm=300.0)
        result = scale_profile_all_segments(profile, workpiece=spec)
        # Original intacto: modo e política gravados não mudam.
        self.assertEqual(profile.segments[0].scale_mode, "fixed")
        self.assertFalse(profile.scaling_policy.enabled)
        # Efetivo: escalona, nunca acelera a rampa nem reduz o patamar-base.
        self.assertTrue(result.profile.scaling_policy.enabled)
        self.assertEqual(result.profile.segments[0].scale_mode, "geometry")
        self.assertLess(result.profile.segments[0].ramp_rate_c_h, 600.0)
        self.assertGreaterEqual(result.profile.segments[0].soak_min, 10.0)
        self.assertGreater(result.base_duration_s, 0.0)
        self.assertEqual(result.to_dict()["base_duration_s"], result.base_duration_s)


if __name__ == "__main__":
    unittest.main()
