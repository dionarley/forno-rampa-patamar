import unittest

from forno_app.core.profile import (
    HARD_MAX_TEMP_C,
    Profile,
    RateUnit,
    Segment,
    c_h_to_c_min,
    c_min_to_c_h,
)
from forno_app.core.state_machine import FurnaceState, ProfileRunner


def simple_profile(**kwargs):
    defaults = dict(
        name="Teste",
        max_temp_c=1000.0,
        segments=[Segment(name="Seg 1", target_c=200.0, ramp_rate_c_h=600.0, soak_min=1.0)],
    )
    defaults.update(kwargs)
    return Profile(**defaults)


class ProfileTests(unittest.TestCase):
    def test_rate_unit_conversion(self):
        self.assertAlmostEqual(c_min_to_c_h(5.0), 300.0)
        self.assertAlmostEqual(c_h_to_c_min(300.0), 5.0)
        seg = Segment(ramp_rate_c_h=120.0)
        seg.set_ramp_rate(5.0, RateUnit.C_PER_MIN)
        self.assertAlmostEqual(seg.ramp_rate_c_h, 300.0)
        self.assertAlmostEqual(seg.ramp_rate_c_min, 5.0)
        seg.set_ramp_rate(240.0, RateUnit.C_PER_H)
        self.assertAlmostEqual(seg.get_ramp_rate(RateUnit.C_PER_MIN), 4.0)

    def test_valid_profile_and_json_roundtrip(self):
        profile = simple_profile(
            description="teste",
            segments=[
                Segment(name="A", target_c=650.0, ramp_rate_c_h=150.0, soak_min=15.0),
                Segment(
                    name="B",
                    target_c=850.0,
                    ramp_rate_c_h=200.0,
                    soak_min=45.0,
                    controlled_cooling=True,
                    cooling_rate_c_h=100.0,
                    cooling_end_c=120.0,
                ),
            ],
        )
        profile.validated()
        restored = Profile.from_json(profile.to_json())
        self.assertEqual(restored.to_dict(), profile.to_dict())

    def test_invalid_profiles_rejected(self):
        # Sem segmentos
        p = Profile(name="vazio", segments=[])
        self.assertTrue(any("1 segmento" in e for e in p.validate()))
        # Alvo acima do máximo
        p = simple_profile(segments=[Segment(name="x", target_c=950.0, ramp_rate_c_h=100.0)])
        p.max_temp_c = 900.0
        self.assertTrue(any("fora da faixa" in e for e in p.validate()))
        # Taxa zero
        p = simple_profile(segments=[Segment(name="x", target_c=100.0, ramp_rate_c_h=0.0)])
        self.assertTrue(any("taxa de rampa" in e for e in p.validate()))
        # Resfriamento controlado fora do último segmento
        p = simple_profile(
            segments=[
                Segment(name="a", target_c=100.0, ramp_rate_c_h=100.0, controlled_cooling=True),
                Segment(name="b", target_c=200.0, ramp_rate_c_h=100.0),
            ]
        )
        self.assertTrue(any("último segmento" in e for e in p.validate()))
        # Teto absoluto
        p = simple_profile(max_temp_c=HARD_MAX_TEMP_C + 10.0, segments=[Segment(name="x", target_c=200.0)])
        self.assertTrue(any("max_temp_c" in e for e in p.validate()))
        # JSON inválido
        with self.assertRaises(ValueError):
            Profile.from_json("{not json")
        with self.assertRaises(ValueError):
            Profile.from_json('{"schema_version": 1, "name": "x", "segments": []}')

    def test_preview_curve_includes_ramp_soak_and_controlled_cooling(self):
        p = simple_profile(
            segments=[
                Segment(
                    name="a",
                    target_c=110.0,
                    ramp_rate_c_h=360.0,  # 0.1 °C/s -> 850 s de rampa
                    soak_min=1.0,         # 60 s
                    controlled_cooling=False,
                ),
                Segment(
                    name="b",
                    target_c=200.0,
                    ramp_rate_c_h=360.0,  # +90 °C -> 900 s
                    soak_min=2.0,         # 120 s
                    controlled_cooling=True,
                    cooling_rate_c_h=360.0,  # -100 °C -> 1000 s
                    cooling_end_c=100.0,
                ),
            ]
        )
        pts = p.preview_curve(start_temp_c=25.0, dt_s=50.0)
        self.assertEqual(pts[0], (0.0, 25.0, 0))
        self.assertAlmostEqual(max(sp for _, sp, _ in pts), 200.0)
        self.assertAlmostEqual(pts[-1][1], 100.0, places=6)
        # t final = 850 + 60 + 900 + 120 + 1000 = 2930 s
        self.assertAlmostEqual(pts[-1][0], 2930.0, places=3)


class RunnerTests(unittest.TestCase):
    def test_ramp_rate_hours_and_soak_timer(self):
        p = simple_profile(
            segments=[Segment(name="s", target_c=120.0, ramp_rate_c_h=720.0, soak_min=1.0, cooling_end_c=50.0)]
        )  # 720 °C/h = 12 °C/min = 0.2 °C/s
        runner = ProfileRunner(soak_tolerance_c=2.0)
        runner.start(p, 100.0)
        out = runner.tick(100.0, 1.0)
        self.assertEqual(out.state, FurnaceState.RAMP)
        self.assertAlmostEqual(out.setpoint_c, 100.2, places=6)
        # 100 s a 0.2 °C/s -> 20 °C -> alvo 120
        for _ in range(99):
            out = runner.tick(100.0 + 0.0, 1.0)
        self.assertEqual(out.state, FurnaceState.SOAK)
        self.assertAlmostEqual(out.setpoint_c, 120.0)
        # Fora da banda: patamar não conta
        out = runner.tick(115.0, 60.0)
        self.assertEqual(out.state, FurnaceState.SOAK)
        self.assertAlmostEqual(out.soak_remaining_s, 60.0)
        # Dentro da banda: conta 60 s
        out = runner.tick(120.5, 30.0)
        self.assertEqual(out.state, FurnaceState.SOAK)
        self.assertAlmostEqual(out.soak_remaining_s, 30.0)
        out = runner.tick(119.0, 30.0)
        # Concluiu segmento -> vai para COOL natural
        self.assertEqual(out.state, FurnaceState.COOL)
        self.assertFalse(out.heater_allowed)
        self.assertEqual(out.setpoint_c, 50.0)
        # Aguarda PV <= cooling_end_c
        out = runner.tick(60.0, 10.0)
        self.assertEqual(out.state, FurnaceState.COOL)
        out = runner.tick(49.0, 10.0)
        self.assertEqual(out.state, FurnaceState.DONE)

    def test_controlled_cooling_rate(self):
        p = simple_profile(
            segments=[
                Segment(
                    name="a",
                    target_c=100.0,
                    ramp_rate_c_h=3600.0,  # 1 °C/s
                    soak_min=0.0,
                    controlled_cooling=True,
                    cooling_rate_c_h=360.0,  # 0.1 °C/s
                    cooling_end_c=60.0,
                )
            ]
        )
        runner = ProfileRunner()
        runner.start(p, 100.0)
        # Já no alvo, sem patamar -> inicia COOL controlado
        out = runner.tick(100.0, 1.0)
        self.assertEqual(out.state, FurnaceState.COOL)
        self.assertTrue(out.heater_allowed)
        self.assertAlmostEqual(out.setpoint_c, 99.9, places=6)
        # 400 s a 0.1 °C/s percorre 40 °C -> chega a 60 °C
        for _ in range(399):
            out = runner.tick(out.setpoint_c, 1.0)
        self.assertAlmostEqual(out.setpoint_c, 60.0, places=6)
        out = runner.tick(61.5, 1.0)
        self.assertEqual(out.state, FurnaceState.DONE)

    def test_pause_resume_hold_and_advance(self):
        p = simple_profile(
            segments=[
                Segment(name="a", target_c=120.0, ramp_rate_c_h=720.0, soak_min=1.0, cooling_end_c=50.0),
                Segment(name="b", target_c=200.0, ramp_rate_c_h=720.0, soak_min=0.0, cooling_end_c=50.0),
            ]
        )
        runner = ProfileRunner(soak_tolerance_c=2.0)
        runner.start(p, 100.0)
        runner.tick(100.0, 50.0)  # sp = 110
        self.assertTrue(runner.pause())
        held = runner.setpoint_c
        out = runner.tick(110.0, 100.0)
        self.assertEqual(out.state, FurnaceState.HOLD)
        self.assertAlmostEqual(out.setpoint_c, held)
        self.assertTrue(out.heater_allowed)
        self.assertTrue(runner.resume())
        out = runner.tick(110.0, 10.0)
        self.assertEqual(out.state, FurnaceState.RAMP)
        self.assertGreater(out.setpoint_c, held)
        # Avança segmento manualmente
        runner.advance_segment(120.0)
        out = runner.tick(120.0, 1.0)
        self.assertEqual(out.seg_idx, 1)
        self.assertEqual(out.state, FurnaceState.RAMP)
        # A rampa seguinte parte do setpoint atual (sem degrau): 112 + 0,2 °C
        self.assertAlmostEqual(out.setpoint_c, 112.2, places=6)

    def test_remaining_time_estimate(self):
        p = simple_profile(
            segments=[Segment(name="s", target_c=100.0, ramp_rate_c_h=3600.0, soak_min=1.0, cooling_end_c=50.0)]
        )
        runner = ProfileRunner()
        runner.start(p, 25.0)  # rampa: 75 s + patamar 60 s = 135 s
        out = runner.tick(25.0, 0.0)
        self.assertAlmostEqual(out.remaining_s, 135.0, places=6)


class ShippedProfilesTests(unittest.TestCase):
    def test_sae1020_profiles_and_density_are_available(self):
        from pathlib import Path

        from forno_app.core.geometry import known_material_density_kg_m3
        from forno_app.core.profile import Profile

        self.assertEqual(known_material_density_kg_m3("SAE 1020"), 7850.0)
        self.assertEqual(known_material_density_kg_m3("SAE_1020"), 7850.0)
        profiles_dir = Path(__file__).resolve().parents[1] / "profiles"
        sae1020 = []
        for path in sorted(profiles_dir.glob("*.json")):
            profile = Profile.from_json(path.read_text(encoding="utf-8"))
            if profile.material == "SAE 1020":
                sae1020.append(profile)
        self.assertGreaterEqual(len(sae1020), 3)
        names = " | ".join(p.name for p in sae1020)
        self.assertIn("Cementação", names)
        self.assertIn("Têmpera", names)
        self.assertIn("Revenido", names)
        cementacao = next(p for p in sae1020 if "Cementação" in p.name)
        self.assertTrue(any(seg.soak_min >= 120.0 for seg in cementacao.segments))

    def test_aerospace_materials_profiles_and_densities_are_available(self):
        from pathlib import Path

        from forno_app.core.geometry import known_material_density_kg_m3
        from forno_app.core.profile import Profile

        expected_density = {
            "17-4PH": 7800.0,
            "17-4 PH": 7800.0,
            "15-5PH": 7800.0,
            "Inconel 718": 8190.0,
            "Inconel_718": 8190.0,
            "A286": 7940.0,
            "Ti-6Al-4V": 4430.0,
            "300M": 7850.0,
        }
        for material, density in expected_density.items():
            with self.subTest(material=material):
                self.assertEqual(known_material_density_kg_m3(material), density)

        expected_counts = {
            "17-4PH": 3,
            "15-5PH": 2,
            "Inconel 718": 2,
            "A286": 2,
            "Ti-6Al-4V": 2,
            "300M": 2,
        }
        by_material: dict[str, list[Profile]] = {key: [] for key in expected_counts}
        profiles_dir = Path(__file__).resolve().parents[1] / "profiles"
        for path in sorted(profiles_dir.glob("*.json")):
            profile = Profile.from_json(path.read_text(encoding="utf-8"))
            if profile.material in by_material:
                by_material[profile.material].append(profile)
        for material, minimum in expected_counts.items():
            with self.subTest(material=material):
                self.assertGreaterEqual(len(by_material[material]), minimum)

        # 17-4PH: solubilização exige resfriamento abaixo de 32 °C e perfis de envelhecimento.
        ph174_names = " | ".join(p.name for p in by_material["17-4PH"])
        self.assertIn("Solubilização", ph174_names)
        self.assertIn("H900", ph174_names)
        self.assertIn("H1025", ph174_names)
        ph174_sol = next(p for p in by_material["17-4PH"] if "Solubilização" in p.name)
        self.assertEqual(ph174_sol.segments[0].cooling_end_c, 30.0)

        # Inconel 718: envelhecimento duplo 720 °C/8 h → 620 °C/8 h a 50 °C/h.
        in718_age = next(p for p in by_material["Inconel 718"] if "Envelhecimento" in p.name)
        self.assertEqual([seg.target_c for seg in in718_age.segments], [720.0, 620.0])
        self.assertAlmostEqual(in718_age.segments[1].ramp_rate_c_h, 50.0)
        self.assertEqual(
            [seg.soak_duration_effective_s for seg in in718_age.segments],
            [28800.0, 28800.0],
        )
        pts = in718_age.preview_curve(start_temp_c=25.0, dt_s=60.0)
        # 25→720 a 150 °C/h (16 680 s) + 8 h + 720→620 a 50 °C/h (7 200 s) + 8 h.
        self.assertAlmostEqual(pts[-1][0], 81480.0, places=3)
        self.assertAlmostEqual(pts[-1][1], 620.0, places=3)

        # Titânio só é seguro em vácuo/atmosfera inerte: aviso explícito nos perfis.
        for profile in by_material["Ti-6Al-4V"]:
            self.assertIn("inerte", profile.description.lower())
            self.assertIn("vácuo", profile.description.lower())

    def test_naval_materials_profiles_and_densities_are_available(self):
        from pathlib import Path

        from forno_app.core.geometry import known_material_density_kg_m3
        from forno_app.core.profile import Profile

        expected_density = {
            "AA 5083": 2660.0,
            "C70600": 8940.0,
            "C71500": 8940.0,
            "C46400": 8410.0,
            "C95800": 7640.0,
            "Duplex 2205": 7800.0,
            "Superduplex 2507": 7800.0,
            "Duplex_2205": 7800.0,
            "316L": 8000.0,
            "HY-80": 7870.0,
            "HY-100": 7870.0,
            "Monel 400": 8800.0,
            "Monel_400": 8800.0,
            "Monel K-500": 8440.0,
        }
        for material, density in expected_density.items():
            with self.subTest(material=material):
                self.assertEqual(known_material_density_kg_m3(material), density)

        expected_counts = {
            "AA 5083": 1,
            "C46400": 1,
            "C70600": 2,
            "C71500": 2,
            "C95800": 1,
            "Duplex 2205": 1,
            "Superduplex 2507": 1,
            "316L": 1,
            "HY-80": 2,
            "HY-100": 2,
            "Monel 400": 2,
            "Monel K-500": 2,
        }
        by_material: dict[str, list[Profile]] = {key: [] for key in expected_counts}
        profiles_dir = Path(__file__).resolve().parents[1] / "profiles"
        for path in sorted(profiles_dir.glob("*.json")):
            profile = Profile.from_json(path.read_text(encoding="utf-8"))
            if profile.material in by_material:
                by_material[profile.material].append(profile)
        for material, minimum in expected_counts.items():
            with self.subTest(material=material):
                self.assertGreaterEqual(len(by_material[material]), minimum)

        # AA 5083: recozimento pleno a 345 °C; aviso para não degradar H116/H321.
        aa5083 = by_material["AA 5083"][0]
        self.assertEqual([seg.target_c for seg in aa5083.segments], [345.0])
        self.assertIn("H116", aa5083.description)
        self.assertIn("corrosão", aa5083.description.lower())

        # Cuproníqueis: recozimento a 775 °C e alívio de tensões a 350 °C.
        for material in ("C70600", "C71500"):
            profiles = by_material[material]
            anneal = next(p for p in profiles if "Recozimento" in p.name)
            stress = next(p for p in profiles if "Alívio" in p.name)
            self.assertEqual([seg.target_c for seg in anneal.segments], [775.0])
            self.assertEqual([seg.target_c for seg in stress.segments], [350.0])
            self.assertIn("enxofre", anneal.description.lower())
            self.assertEqual(anneal.segments[0].cooling_end_c, 40.0)

        # Latão naval: alívio de tensões a 450 °C contra corrosão sob tensão.
        c46400 = by_material["C46400"][0]
        self.assertEqual([seg.target_c for seg in c46400.segments], [450.0])
        self.assertIn("corrosão sob tensão", c46400.description.lower())

        # Bronze alumínio-níquel C95800: recozimento de estabilização 675 °C/6 h.
        c95800 = by_material["C95800"][0]
        self.assertEqual([seg.target_c for seg in c95800.segments], [675.0])
        self.assertEqual(c95800.segments[0].soak_min, 360.0)
        self.assertIn("água do mar", c95800.description.lower())
        self.assertIn("beta", c95800.description.lower())

        # Inox duplex/superduplex e 316L: solubilização com retirada e água.
        for material, target in (("Duplex 2205", 1050.0), ("Superduplex 2507", 1080.0), ("316L", 1060.0)):
            profile = by_material[material][0]
            with self.subTest(material=material):
                self.assertEqual([seg.target_c for seg in profile.segments], [target])
                self.assertEqual(profile.segments[0].soak_min, 60.0)
                self.assertEqual(profile.segments[0].cooling_end_c, 30.0)
                self.assertIn("água", profile.description.lower())
                self.assertIn("retirar", profile.description.lower())
        self.assertIn("sigma", by_material["Duplex 2205"][0].description.lower())
        self.assertIn("sigma", by_material["Superduplex 2507"][0].description.lower())
        self.assertIn("sensitização", by_material["316L"][0].description.lower())

        # Aços navais HY-80/HY-100: têmpera em água + revenido obrigatório.
        for material, temper, temper_min in (("HY-80", 650.0, 643.0), ("HY-100", 615.0, 607.0)):
            profiles = by_material[material]
            quench = next(p for p in profiles if "Têmpera" in p.name)
            revenido = next(p for p in profiles if "Revenido" in p.name)
            with self.subTest(material=material):
                self.assertEqual([seg.target_c for seg in quench.segments], [650.0, 900.0])
                self.assertEqual([seg.target_c for seg in revenido.segments], [temper])
                self.assertGreaterEqual(revenido.segments[0].target_c, temper_min)
                self.assertIn("água", quench.description.lower())
                self.assertIn("obrigatório", revenido.description.lower())

        # Monel 400: recozimento a 900 °C e alívio de tensões a 600 °C.
        monel400 = by_material["Monel 400"]
        self.assertEqual(
            sorted(seg.target_c for p in monel400 for seg in p.segments), [600.0, 900.0]
        )

        # Monel K-500: solubilização 1000 °C/30 min em água e envelhecimento
        # 595 °C/16 h com descida controlada a 12 °C/h até 480 °C.
        k500 = by_material["Monel K-500"]
        sol = next(p for p in k500 if "Solubilização" in p.name)
        age = next(p for p in k500 if "Envelhecimento" in p.name)
        self.assertEqual([seg.target_c for seg in sol.segments], [1000.0])
        self.assertEqual(sol.segments[0].soak_min, 30.0)
        self.assertEqual(sol.segments[0].cooling_end_c, 30.0)
        self.assertEqual([seg.target_c for seg in age.segments], [595.0])
        self.assertEqual(age.segments[0].soak_duration_effective_s, 960.0 * 60.0)
        self.assertTrue(age.segments[0].controlled_cooling)
        self.assertEqual(age.segments[0].cooling_rate_c_h, 12.0)
        self.assertEqual(age.segments[0].cooling_end_c, 480.0)

    def test_all_shipped_profiles_validate_and_have_unique_names(self):
        from pathlib import Path

        profiles_dir = Path(__file__).resolve().parents[1] / "profiles"
        paths = sorted(profiles_dir.glob("*.json"))
        self.assertGreaterEqual(len(paths), 5)
        names = set()
        for path in paths:
            with self.subTest(profile=path.name):
                profile = Profile.from_json(path.read_text(encoding="utf-8"))
                self.assertEqual(profile.validate(), [])
                profile.validated()
                self.assertNotIn(profile.name, names, f"nome duplicado: {profile.name}")
                names.add(profile.name)


class MaterialApplicationTests(unittest.TestCase):
    def test_grouping_by_application(self) -> None:
        from forno_app.core.geometry import (
            group_materials_by_application,
            material_application_key,
            material_application_label,
        )

        expected_key = {
            "SAE 1020": "industrial",
            "SAE_4140": "industrial",
            "AISI_D2": "tool",
            "AISI H13": "tool",
            "AISI_M2": "tool",
            "Maraging_300": "special_steel",
            "FC250": "cast_iron",
            "FCD450": "cast_iron",
            "AZ31B": "magnesium",
            "AZ91D": "magnesium",
            "Zamak_3": "zinc",
            "AA_2024": "aero_aluminum",
            "AA 6061": "aero_aluminum",
            "17-4PH": "aero_steel",
            "17-4 PH": "aero_steel",
            "15-5PH": "aero_steel",
            "300M": "aero_steel",
            "Maraging_300": "special_steel",
            "FC250": "cast_iron",
            "FCD450": "cast_iron",
            "AZ31B": "magnesium",
            "AZ91D": "magnesium",
            "Zamak_3": "zinc",
            "A286": "aero_superalloy",
            "Inconel 718": "aero_superalloy",
            "Ti-6Al-4V": "aero_titanium",
            "AA 5083": "naval",
            "AA_5083": "naval",
            "C70600": "naval",
            "C71500": "naval",
            "C46400": "naval",
            "C95800": "naval",
            "Duplex 2205": "naval",
            "Superduplex 2507": "naval",
            "316L": "naval",
            "HY-80": "naval",
            "HY-100": "naval",
            "Monel 400": "naval",
            "Monel K-500": "naval",
            "Liga_Exotica": "custom",
        }
        for name, key in expected_key.items():
            with self.subTest(material=name):
                self.assertEqual(material_application_key(name), key)
        self.assertEqual(material_application_label("SAE 1020"), "Aços carbono e liga")
        self.assertEqual(material_application_label("AISI D2"), "Aços ferramenta")
        self.assertEqual(material_application_label("AA 7075"), "Aeronáutica (alumínio)")
        self.assertEqual(material_application_label("300M"), "Aeronáutica (aços PH e 300M)")
        self.assertEqual(material_application_label("Inconel 718"), "Aeronáutica (superligas)")
        self.assertEqual(material_application_label("Ti-6Al-4V"), "Aeronáutica (titânio)")
        self.assertEqual(material_application_label("C70600"), "Naval (ligas marítimas)")
        self.assertEqual(material_application_label("Monel K-500"), "Naval (ligas marítimas)")
        self.assertEqual(material_application_label("AA 6063"), "Alumínio — extrusão e uso geral")
        self.assertEqual(material_application_label("C17200"), "Cobre-berílio (Cu-Be) — molas/contatos")
        self.assertEqual(material_application_label("AISI_M2"), "Aços ferramenta")
        self.assertEqual(material_application_label("Maraging_300"), "Aços especiais (maraging)")
        self.assertEqual(material_application_label("FC250"), "Ferros fundidos")
        self.assertEqual(material_application_label("FCD450"), "Ferros fundidos")
        self.assertEqual(material_application_label("AZ31B"), "Magnésio e ligas")
        self.assertEqual(material_application_label("AZ91D"), "Magnésio e ligas")
        self.assertEqual(material_application_label("Zamak_3"), "Zinco e ligas")
        self.assertEqual(material_application_label("Liga_Exotica"), "Outras ligas / personalizadas")

        groups = group_materials_by_application([
            "Ti-6Al-4V", "SAE_4140", "Inconel_718", "AISI_D2", "AA_6061",
            "17-4PH", "Monel_400", "C70600", "Liga_Exotica", "SAE_1020", "A286", "",
        ])
        self.assertEqual(
            [(key, label, names) for key, label, names in groups],
            [
                ("industrial", "Aços carbono e liga", ["SAE_1020", "SAE_4140"]),
                ("tool", "Aços ferramenta", ["AISI_D2"]),
                ("aero_aluminum", "Aeronáutica (alumínio)", ["AA_6061"]),
                ("aero_steel", "Aeronáutica (aços PH e 300M)", ["17-4PH"]),
                ("aero_superalloy", "Aeronáutica (superligas)", ["A286", "Inconel_718"]),
                ("aero_titanium", "Aeronáutica (titânio)", ["Ti-6Al-4V"]),
                ("naval", "Naval (ligas marítimas)", ["C70600", "Monel_400"]),
                ("custom", "Outras ligas / personalizadas", ["Liga_Exotica"]),
            ],
        )
        self.assertEqual(group_materials_by_application([]), [])

        new_groups = group_materials_by_application(
            ["FC250", "FCD450", "AZ31B", "AZ91D", "Zamak_3", "Maraging_300", "AISI_M2"]
        )
        self.assertEqual(
            [(key, label, names) for key, label, names in new_groups],
            [
                ("tool", "Aços ferramenta", ["AISI_M2"]),
                ("special_steel", "Aços especiais (maraging)", ["Maraging_300"]),
                ("cast_iron", "Ferros fundidos", ["FC250", "FCD450"]),
                ("magnesium", "Magnésio e ligas", ["AZ31B", "AZ91D"]),
                ("zinc", "Zinco e ligas", ["Zamak_3"]),
            ],
        )

    def test_grouping_by_material_family_and_glass_density(self) -> None:
        from forno_app.core.geometry import (
            group_materials_by_family,
            group_materials_by_family_and_application,
            known_material_density_kg_m3,
            material_application_label,
            material_family_key,
            material_family_label,
        )

        expected_key = {
            "SAE 1020": "ferrous",
            "AISI_D2": "ferrous",
            "Maraging_300": "ferrous",
            "FC250": "ferrous",
            "A286": "ferrous",
            "Duplex_2205": "ferrous",
            "Superduplex_2507": "ferrous",
            "316L": "ferrous",
            "HY-100": "ferrous",
            "17-4PH": "ferrous",
            "AA_2024": "nonferrous",
            "AA 6063": "nonferrous",
            "Ti-6Al-4V": "nonferrous",
            "C17200": "nonferrous",
            "C70600": "nonferrous",
            "Monel K-500": "nonferrous",
            "Inconel 718": "nonferrous",
            "AZ31B": "nonferrous",
            "Zamak_3": "nonferrous",
            "Vidro_SodaLime": "nonmetal",
            "Vidro soda-lima (float)": "nonmetal",
            "Vidro_Borosilicato_3_3": "nonmetal",
            "Vidro borossilicato 3.3": "nonmetal",
            "Duran": "nonmetal",
            "Liga_Exotica": "nonmetal",
        }
        for name, key in expected_key.items():
            with self.subTest(material=name):
                self.assertEqual(material_family_key(name), key)
        self.assertEqual(material_family_label("SAE 1020"), "Ferrosos")
        self.assertEqual(material_family_label("Inconel 718"), "Não ferrosos")
        self.assertEqual(material_family_label("Vidro_SodaLime"), "Outros / não metais")
        self.assertEqual(material_family_label("Liga_Exotica"), "Outros / não metais")

        self.assertEqual(known_material_density_kg_m3("Vidro_SodaLime"), 2500.0)
        self.assertEqual(known_material_density_kg_m3("Vidro soda-lima (float)"), 2500.0)
        self.assertEqual(known_material_density_kg_m3("Vidro_Borosilicato_3_3"), 2230.0)
        self.assertEqual(known_material_density_kg_m3("Duran"), 2230.0)

        self.assertEqual(group_materials_by_family([]), [])
        self.assertEqual(
            group_materials_by_family(
                ["Vidro_SodaLime", "AA_2024", "SAE_4140", "A286", "Liga_Exotica", ""]
            ),
            [
                ("ferrous", "Ferrosos", ["A286", "SAE_4140"]),
                ("nonferrous", "Não ferrosos", ["AA_2024"]),
                ("nonmetal", "Outros / não metais", ["Liga_Exotica", "Vidro_SodaLime"]),
            ],
        )

        grouped = group_materials_by_family_and_application(
            ["Vidro_Borosilicato_3_3", "Vidro_SodaLime", "AA_6061", "SAE_4140", "Liga_Exotica"]
        )
        self.assertEqual(
            [
                (
                    family_key,
                    family_label,
                    [(app_key, app_label, names) for app_key, app_label, names in app_groups],
                )
                for family_key, family_label, app_groups in grouped
            ],
            [
                (
                    "ferrous",
                    "Ferrosos",
                    [("industrial", "Aços carbono e liga", ["SAE_4140"])],
                ),
                (
                    "nonferrous",
                    "Não ferrosos",
                    [("aero_aluminum", "Aeronáutica (alumínio)", ["AA_6061"])],
                ),
                (
                    "nonmetal",
                    "Outros / não metais",
                    [
                        ("vidros", "Vidros — alívio de tensões", [
                            "Vidro_Borosilicato_3_3", "Vidro_SodaLime"
                        ]),
                        ("custom", "Outras ligas / personalizadas", ["Liga_Exotica"]),
                    ],
                ),
            ],
        )
        self.assertEqual(
            material_application_label("Vidro_SodaLime"),
            "Vidros — alívio de tensões",
        )

    def test_gap_filling_materials_profiles_and_densities_are_available(self) -> None:
        from pathlib import Path

        from forno_app.core.geometry import known_material_density_kg_m3

        expected_density = {
            "FC250": 7200.0,
            "FCD450": 7100.0,
            "Maraging_300": 8000.0,
            "AZ91D": 1810.0,
            "AZ31B": 1770.0,
            "Zamak_3": 6600.0,
            "AISI_M2": 8160.0,
        }
        for material, density in expected_density.items():
            with self.subTest(material=material):
                self.assertEqual(known_material_density_kg_m3(material), density)

        expected_counts = {material: 2 for material in expected_density}
        expected_counts["Zamak_3"] = 1
        by_material: dict[str, list[Profile]] = {key: [] for key in expected_counts}
        profiles_dir = Path(__file__).resolve().parents[1] / "profiles"
        for path in sorted(profiles_dir.glob("*.json")):
            profile = Profile.from_json(path.read_text(encoding="utf-8"))
            if profile.material in by_material:
                by_material[profile.material].append(profile)
        for material, count in expected_counts.items():
            with self.subTest(material=material):
                self.assertEqual(len(by_material[material]), count)
        self.assertEqual(
            sorted(seg.target_c for p in by_material["FC250"] for seg in p.segments),
            [600.0, 740.0],
        )
        self.assertEqual(
            sorted(seg.target_c for p in by_material["FCD450"] for seg in p.segments),
            [540.0, 710.0],
        )
        self.assertEqual(
            sorted(seg.target_c for p in by_material["AZ31B"] for seg in p.segments),
            [150.0, 345.0],
        )
        self.assertEqual(
            sorted(seg.target_c for p in by_material["AZ91D"] for seg in p.segments),
            [168.0, 413.0],
        )
        self.assertEqual(
            sorted(seg.target_c for p in by_material["Maraging_300"] for seg in p.segments),
            [480.0, 815.0],
        )
        self.assertEqual(
            sorted(seg.target_c for p in by_material["AISI_M2"] for seg in p.segments),
            [450.0, 550.0, 850.0, 1050.0, 1190.0],
        )

    def test_cited_aluminium_without_profile_geometry_metadata(self) -> None:
        from forno_app.core.catalog import default_catalog
        from forno_app.core.geometry import (
            known_material_density_kg_m3,
            material_application_key,
        )

        catalog = default_catalog()
        cited = [
            material
            for material in catalog.materials
            if material.source_id == "aluminio-normas-oficiais"
            and not catalog.entries_for(material_id=material.id)
        ]
        self.assertEqual(len(cited), 65)
        for material in cited:
            with self.subTest(material=material.id):
                self.assertEqual(
                    known_material_density_kg_m3(material.canonical_name),
                    material.nominal_density_kg_m3,
                )
                self.assertEqual(
                    material_application_key(material.canonical_name),
                    material.application_group,
                )
        self.assertEqual(material_application_key("AA 356.0"), "aluminio_fundido")
        self.assertEqual(known_material_density_kg_m3("7050"), 2810.0)
        self.assertEqual(known_material_density_kg_m3("Alclad 7475"), 2800.0)

    def test_all_shipped_profile_materials_are_classified(self) -> None:
        from pathlib import Path

        from forno_app.core.geometry import material_application_key

        expected_group = {
            "SAE 1020": "industrial",
            "SAE 1045": "industrial",
            "SAE 4140": "industrial",
            "SAE 4340": "industrial",
            "SAE 5160": "industrial",
            "SAE 52100": "industrial",
            "SAE 8620": "industrial",
            "SAE 8640": "industrial",
            "16MnCr5": "industrial",
            "AA 6063": "aluminio_geral",
            "C17200": "cobre_berilio",
            "AISI D2": "tool",
            "AISI H13": "tool",
            "AISI_M2": "tool",
            "AISI O1": "tool",
            "Maraging_300": "special_steel",
            "FC250": "cast_iron",
            "FCD450": "cast_iron",
            "AZ31B": "magnesium",
            "AZ91D": "magnesium",
            "Zamak_3": "zinc",
            "AA 2024": "aero_aluminum",
            "AA 6061": "aero_aluminum",
            "AA 7075": "aero_aluminum",
            "15-5PH": "aero_steel",
            "17-4PH": "aero_steel",
            "300M": "aero_steel",
            "A286": "aero_superalloy",
            "Inconel 718": "aero_superalloy",
            "Ti-6Al-4V": "aero_titanium",
            "AA 5083": "naval",
            "C70600": "naval",
            "C71500": "naval",
            "C46400": "naval",
            "C95800": "naval",
            "Duplex 2205": "naval",
            "Superduplex 2507": "naval",
            "316L": "naval",
            "HY-80": "naval",
            "HY-100": "naval",
            "Monel 400": "naval",
            "Monel K-500": "naval",
        }
        seen: set[str] = set()
        profiles_dir = Path(__file__).resolve().parents[1] / "profiles"
        for path in sorted(profiles_dir.glob("*.json")):
            with self.subTest(profile=path.name):
                profile = Profile.from_json(path.read_text(encoding="utf-8"))
                seen.add(profile.material)
                self.assertIn(profile.material, expected_group)
                self.assertEqual(
                    material_application_key(profile.material),
                    expected_group[profile.material],
                )
        self.assertEqual(seen, set(expected_group))


if __name__ == "__main__":
    unittest.main()
