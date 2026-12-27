"""Testes do catálogo aberto, taxonomia, metadados de perfil e sessão."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from forno_app.core.catalog import (
    CATALOG_SCHEMA_VERSION,
    DEFAULT_CATALOG_PATH,
    DEFAULT_PROFILES_DIR,
    MATERIAL_FAMILIES,
    CatalogError,
    default_catalog,
    materials_by_family,
    load_catalog,
    normalize_key,
    validate_catalog_data,
    validate_catalog_dataset,
)
from forno_app.core.engine import ControlEngine, catalog_reference_for_profile
from forno_app.core.profile import Profile, Segment
from forno_app.core.taxonomy import (
    SEVERITY_INCOMPATIBLE,
    SEVERITY_OK,
    SEVERITY_WARNING,
    UNCLASSIFIED_PROCESS_ID,
    PieceState,
    build_taxonomy_tree,
    check_compatibility,
    guided_options,
)
from forno_app.storage.csv_logger import CsvLogger
from forno_app.storage.profile_store import ProfileStore


def _load_repo_profiles() -> dict[str, Profile]:
    store = ProfileStore(DEFAULT_PROFILES_DIR)
    return {path.name: store.load(path) for path in store.list_files()}


class CatalogDatasetTests(unittest.TestCase):
    def test_dataset_integrity_schema_and_coverage(self) -> None:
        self.assertEqual(validate_catalog_dataset(), [])
        catalog = default_catalog()
        self.assertEqual(catalog.schema_version, CATALOG_SCHEMA_VERSION)
        self.assertEqual(catalog.catalog_version, "2026.12-open.9")
        self.assertEqual(catalog.material_count, 109)
        self.assertEqual(catalog.entry_count, 88)
        self.assertTrue(catalog.title)
        self.assertIn("MIT", catalog.license)
        self.assertTrue(catalog.data_source_ref)
        self.assertGreaterEqual(len(catalog.sources), 1)
        for source in catalog.sources:
            self.assertTrue(source.source_id)
            self.assertTrue(source.source_name)
            self.assertTrue(source.standard_ref)
            self.assertTrue(source.license)

        disk_profiles = {p.name for p in DEFAULT_PROFILES_DIR.glob("*.json")}
        catalog_profiles = {entry.profile_file for entry in catalog.entries}
        self.assertEqual(catalog_profiles, disk_profiles)
        self.assertEqual(len(catalog_profiles), len(catalog.entries))

        schema_path = DEFAULT_CATALOG_PATH.with_name("schema.json")
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertIn("$schema", schema)
        self.assertEqual(schema["properties"]["schema_version"]["const"], 1)
        for key in ("sources", "processes", "purposes", "materials", "entries"):
            self.assertIn(key, schema["properties"])
        material_schema = schema["properties"]["materials"]["items"]
        self.assertIn("material_family", material_schema["properties"])
        self.assertIn("material_family", material_schema["required"])
        self.assertEqual(
            material_schema["properties"]["material_family"]["enum"],
            list(MATERIAL_FAMILIES),
        )
        by_family = materials_by_family(catalog)
        self.assertEqual(
            {key: len(items) for key, items in by_family.items()},
            {"ferrous": 25, "nonferrous": 82, "nonmetal": 2},
        )

        for material in catalog.materials:
            self.assertTrue(material.source_name)
            self.assertTrue(material.standard_ref)
            self.assertTrue(material.license)
            self.assertTrue(material.notes)
            self.assertGreater(material.nominal_density_kg_m3, 0.0)
            self.assertLess(material.temp_min_c, material.temp_max_c)
            self.assertTrue(material.is_indicative)
            self.assertTrue(material.requires_user_validation)
            self.assertTrue(material.safety_warnings)
            self.assertIn(material.material_family, MATERIAL_FAMILIES)
            self.assertTrue(material.material_family_label_pt)
            for key in (
                "material_family",
                "source_name",
                "standard_ref",
                "license",
                "nominal_density_kg_m3",
                "typical_temp_range_c",
                "notes",
                "is_indicative",
                "requires_user_validation",
            ):
                self.assertIn(key, material)
        for entry in catalog.entries:
            self.assertTrue(entry.source_id)
            self.assertTrue(entry.notes)
            self.assertTrue(entry.is_indicative)
            self.assertTrue(entry.requires_user_validation)
            self.assertTrue(entry.taxonomy_path)
            self.assertTrue(entry.data_source_ref.startswith(catalog.data_source_ref))
            material = catalog.material(entry.material_id)
            self.assertIsNotNone(material)
            self.assertIsNotNone(catalog.process(entry.process_id))
            self.assertIsNotNone(catalog.purpose(entry.purpose_id))

    def test_new_metals_profiles_purposes_and_processes(self) -> None:
        catalog = default_catalog()
        self.assertEqual(len(catalog.materials), 109)
        self.assertEqual(len(catalog.entries), 88)
        self.assertEqual(len(catalog.processes), 15)
        self.assertEqual(len(catalog.purposes), 10)
        self.assertIsNotNone(catalog.source("livros-normas-metalurgia"))
        purpose_ids = {p.id for p in catalog.purposes}
        self.assertIn("molas_contatos", purpose_ids)
        self.assertIn("juntas_soldadas", purpose_ids)

        for material_id, group in (
            ("SAE_8620", "industrial"),
            ("SAE_8640", "industrial"),
            ("16MnCr5", "industrial"),
            ("AISI_M2", "tool"),
            ("Maraging_300", "special_steel"),
            ("FC250", "cast_iron"),
            ("FCD450", "cast_iron"),
            ("AZ31B", "magnesium"),
            ("AZ91D", "magnesium"),
            ("Zamak_3", "zinc"),
            ("C17200", "cobre_berilio"),
        ):
            material = catalog.material(material_id)
            self.assertIsNotNone(material, material_id)
            assert material is not None
            self.assertEqual(material.application_group, group)
            self.assertEqual(material.source_id, "livros-normas-metalurgia")
            self.assertTrue(material.is_indicative)
            self.assertTrue(material.requires_user_validation)
            self.assertTrue(material.safety_warnings)

        aa6063 = catalog.material("AA_6063")
        assert aa6063 is not None
        self.assertEqual(aa6063.application_group, "aluminio_geral")
        self.assertEqual(aa6063.source_id, "aluminio-normas-oficiais")
        self.assertTrue(aa6063.is_indicative)
        self.assertTrue(aa6063.requires_user_validation)
        self.assertTrue(aa6063.safety_warnings)
        self.assertIn("NBR 12315", aa6063.standard_ref)
        for material_id in ("AA_2024", "AA_6061", "AA_6063", "AA_7075"):
            material_tt = catalog.material(material_id)
            assert material_tt is not None
            self.assertTrue(
                any("0,5%" in w and "insuficiente" in w for w in material_tt.safety_warnings),
                material_id,
            )
        source_aa = catalog.source("aluminio-normas-oficiais")
        self.assertIsNotNone(source_aa)
        assert source_aa is not None
        self.assertIn("NBR 12315", source_aa.standard_ref)
        for material_id in ("AA_2024", "AA_5083", "AA_6061", "AA_6063", "AA_7075"):
            material_aa = catalog.material(material_id)
            assert material_aa is not None
            self.assertIn("NBR 12315", material_aa.standard_ref)

        # SAE 1020 atualizado como aço de cementação (~0,20 % C), com aviso explícito.
        sae1020 = catalog.material("SAE_1020")
        assert sae1020 is not None
        self.assertIn("cementação", sae1020.notes.lower())
        self.assertTrue(any("cementação" in w.lower() for w in sae1020.safety_warnings))
        # Cu-Be traz aviso de toxicidade do berílio.
        cube = catalog.material("C17200")
        assert cube is not None
        self.assertTrue(
            any("berílio" in w.lower() and "tóxic" in w.lower() for w in cube.safety_warnings)
        )

        # Processos declarados sem perfis: purpose_ids vazio e fora do seletor.
        for process_id in (
            "austempera",
            "carbonitretacao",
            "boretacao",
            "martempera",
            "homogeneizacao",
            "inducao_chama",
            "criogenia",
        ):
            process = catalog.process(process_id)
            self.assertIsNotNone(process, process_id)
            assert process is not None
            self.assertEqual(process.purpose_ids, ())
            self.assertEqual(catalog.entries_for(process_id=process_id), [])
        self.assertEqual(len(catalog.entries_for(process_id="nitretacao")), 1)
        self.assertEqual(len(catalog.entries_for(process_id="alivio_tensoes_solda")), 1)
        opts = guided_options(catalog)
        process_ids = {p.id for p in opts.processes}
        self.assertNotIn("austempera", process_ids)
        for process_id in ("homogeneizacao", "inducao_chama", "criogenia"):
            self.assertNotIn(process_id, process_ids)
        self.assertIn("nitretacao", process_ids)
        self.assertIn("alivio_tensoes_solda", process_ids)

    def test_material_families_and_glasses_without_profiles(self) -> None:
        catalog = default_catalog()
        expected_family = {
            "SAE_1020": "ferrous",
            "AISI_D2": "ferrous",
            "Maraging_300": "ferrous",
            "FC250": "ferrous",
            "A286": "ferrous",
            "Duplex_2205": "ferrous",
            "Superduplex_2507": "ferrous",
            "316L": "ferrous",
            "HY-80": "ferrous",
            "HY-100": "ferrous",
            "AA_2024": "nonferrous",
            "AA_6063": "nonferrous",
            "C17200": "nonferrous",
            "C70600": "nonferrous",
            "C71500": "nonferrous",
            "C46400": "nonferrous",
            "C95800": "nonferrous",
            "Monel_400": "nonferrous",
            "Monel_K-500": "nonferrous",
            "Inconel_718": "nonferrous",
            "Ti-6Al-4V": "nonferrous",
            "AZ31B": "nonferrous",
            "Zamak_3": "nonferrous",
            "Vidro_SodaLime": "nonmetal",
            "Vidro_Borosilicato_3_3": "nonmetal",
        }
        for material_id, family in expected_family.items():
            with self.subTest(material=material_id):
                material = catalog.material(material_id)
                self.assertIsNotNone(material, material_id)
                assert material is not None
                self.assertEqual(material.material_family, family)
                self.assertEqual(catalog.material_family_for(material_id), family)

        source = catalog.source("livros-normas-vidros-ceramicas")
        self.assertIsNotNone(source)
        assert source is not None
        self.assertIn("ASM Engineered Materials Handbook", source.source_name)
        self.assertIn("ASTM C336", source.standard_ref)
        self.assertIn("ASTM C598", source.standard_ref)
        self.assertIn("ISO 7884-7", source.standard_ref)
        self.assertIn("ISO 3585", source.standard_ref)

        for material_id, density in (
            ("Vidro_SodaLime", 2500.0),
            ("Vidro_Borosilicato_3_3", 2230.0),
        ):
            with self.subTest(material=material_id):
                material = catalog.material(material_id)
                self.assertIsNotNone(material, material_id)
                assert material is not None
                self.assertEqual(material.material_family, "nonmetal")
                self.assertEqual(material.material_family_label_pt, "Outros / não metais")
                self.assertEqual(material.application_group, "vidros")
                self.assertEqual(material.source_id, "livros-normas-vidros-ceramicas")
                self.assertEqual(material.nominal_density_kg_m3, density)
                self.assertTrue(material.is_indicative)
                self.assertTrue(material.requires_user_validation)
                self.assertTrue(material.safety_warnings)
                self.assertIn("sem perfil", material.notes.lower())
                self.assertTrue(any("sem perfil" in w.lower() for w in material.safety_warnings))
                self.assertEqual(catalog.entries_for(material_id=material_id), [])

        # Vidros não entram no seletor guiado (sem perfis) nem no mapeamento de perfis.
        opts = guided_options(catalog)
        self.assertEqual(
            {m.id for m in opts.materials} & {"Vidro_SodaLime", "Vidro_Borosilicato_3_3"},
            set(),
        )

        # Validador rejeita família desconhecida e ausência do campo.
        raw = json.loads(DEFAULT_CATALOG_PATH.read_text(encoding="utf-8"))
        bad = copy.deepcopy(raw)
        bad["materials"][0]["material_family"] = "ceramica"
        bad["materials"][1].pop("material_family", None)
        joined = "\n".join(validate_catalog_data(bad, profiles_dir=DEFAULT_PROFILES_DIR))
        self.assertIn("material_family inválida", joined)
        self.assertIn("campo obrigatório ausente 'material_family'", joined)

    def test_cited_aluminium_alloys_without_profiles(self) -> None:
        catalog = default_catalog()
        expected = {
            "AA_1060", "AA_1100", "AA_1350",
            "AA_2014", "AA_2017", "AA_2117", "AA_2124", "AA_2219", "AA_2036",
            "AA_2011", "AA_2025", "AA_2018", "AA_2038", "AA_2218", "AA_2008",
            "AA_2618", "AA_2090", "AA_2091",
            "AA_3003", "AA_3004", "AA_3105",
            "AA_5005", "AA_5050", "AA_5052", "AA_5056", "AA_5086", "AA_5154",
            "AA_5182", "AA_5254", "AA_5454", "AA_5456", "AA_5457", "AA_5652",
            "AA_6005", "AA_6009", "AA_6010", "AA_6053", "AA_6066", "AA_6013",
            "AA_6070", "AA_6111", "AA_6151", "AA_6262", "AA_6463", "AA_6951",
            "AA_7005", "AA_7001", "AA_7049", "AA_7050", "AA_7079", "AA_7178",
            "AA_7475", "AA_7175",
            "AA_201_0", "AA_204_0", "AA_206_0", "AA_222_0", "AA_295_0",
            "AA_296_0", "AA_328_0", "AA_333_0", "AA_336_0", "AA_355_0",
            "AA_356_0", "AA_Alclad_7475",
        }
        self.assertEqual(len(expected), 65)
        no_profile_ids = {
            material.id
            for material in catalog.materials
            if material.material_family != "nonmetal"
            and not catalog.entries_for(material_id=material.id)
        }
        self.assertEqual(no_profile_ids, expected)
        self.assertEqual(
            {m.id for m in catalog.materials if m.material_family == "nonmetal"},
            {"Vidro_SodaLime", "Vidro_Borosilicato_3_3"},
        )
        for material_id in expected:
            with self.subTest(material=material_id):
                material = catalog.material(material_id)
                self.assertIsNotNone(material, material_id)
                assert material is not None
                self.assertEqual(material.source_id, "aluminio-normas-oficiais")
                self.assertTrue(material.is_indicative)
                self.assertTrue(material.requires_user_validation)
                self.assertTrue(material.safety_warnings)
                self.assertIn("sem perfil", material.notes.lower())
                self.assertTrue(
                    any("sem perfil" in warning.lower() for warning in material.safety_warnings),
                    material_id,
                )
                self.assertEqual(catalog.entries_for(material_id=material_id), [])

        aa7050 = catalog.material("AA_7050")
        assert aa7050 is not None
        self.assertIn("não foi incorporado", aa7050.notes.lower())
        self.assertNotIn("465", aa7050.notes)
        self.assertNotIn("485", aa7050.notes)
        alclad = catalog.material("AA_Alclad_7475")
        assert alclad is not None
        self.assertIn("não é liga autônoma", alclad.notes.lower())
        # As ligas novas continuam fora do seletor guiado (sem perfis).
        opts = guided_options(catalog)
        self.assertNotIn(
            "AA_7050",
            {material.id for material in opts.materials},
        )

    def test_bibliography_cites_only_books_and_standards(self) -> None:
        catalog = default_catalog()
        self.assertIsNone(catalog.source("fontes-metalurgia-aberta"))
        books = catalog.source("livros-normas-metalurgia")
        self.assertIsNotNone(books)
        assert books is not None
        self.assertIn("ASM Handbook", books.source_name)
        self.assertIn("Heat Treater's Guide", books.source_name)
        self.assertIn("Chiaverini", books.source_name)
        self.assertIn("ASM Handbook", books.standard_ref)
        for material in catalog.materials:
            if material.source_id == "livros-normas-metalurgia":
                self.assertIn("Heat Treater's Guide", material.source_name)
                self.assertIn("ASM Handbook", material.standard_ref)
        forbidden = (
            "apostila",
            "e-tec",
            "senai",
            "telecurso",
            "ufpr",
            "mmat",
            "artigo",
            "monografia",
            "disserta",
            "paper",
            "doi",
            "nasa",
            "prc-2002",
            "manual alemão",
        )
        texts: list[str] = []
        for source in catalog.sources:
            texts.extend((source.source_id, source.source_name, source.standard_ref, source.license))
        for material in catalog.materials:
            texts.extend((material.source_name, material.standard_ref, material.notes))
        for process in catalog.processes:
            texts.extend((process.name, process.notes))
        for entry in catalog.entries:
            texts.append(entry.notes)
        for text in texts:
            low = text.lower()
            for term in forbidden:
                self.assertNotIn(term, low, f"termo proibido {term!r} em: {text}")

    def test_new_metals_profiles_load_and_expose_process_metadata(self) -> None:
        catalog = default_catalog()
        store = ProfileStore(DEFAULT_PROFILES_DIR)
        new_files = [
            "sae8620_cementacao_caixa.json",
            "sae8620_tempera_oleo.json",
            "sae8620_revenido_180.json",
            "sae8640_tempera_oleo.json",
            "sae8640_revenido_550.json",
            "sae4140_nitretacao_gas.json",
            "sae1020_alivio_tensoes_solda.json",
            "aa6063_envelhecimento_t6.json",
            "c17200_solubilizacao.json",
            "c17200_envelhecimento.json",
            "din_16mncr5_cementacao_caixa.json",
            "din_16mncr5_tempera_oleo.json",
            "din_16mncr5_revenido_180.json",
        ]
        profiles = {}
        for filename in new_files:
            entry = catalog.entry_for_profile_file(filename)
            self.assertIsNotNone(entry, filename)
            assert entry is not None
            expected_source = (
                "aluminio-normas-oficiais"
                if filename == "aa6063_envelhecimento_t6.json"
                else "livros-normas-metalurgia"
            )
            self.assertEqual(entry.source_id, expected_source)
            profile = store.load(DEFAULT_PROFILES_DIR / filename)
            self.assertEqual(profile.validate(), [])
            self.assertIsNotNone(profile.cooling_medium, filename)
            self.assertIsNotNone(profile.atmosphere, filename)
            self.assertEqual(
                Profile.from_json(profile.to_json()).to_dict(),
                profile.to_dict(),
            )
            profiles[filename] = profile

        self.assertEqual(
            (profiles["sae8620_cementacao_caixa.json"].cooling_medium,
             profiles["sae8620_cementacao_caixa.json"].atmosphere),
            ("oleo", "caixa"),
        )
        self.assertEqual(
            (profiles["sae8620_tempera_oleo.json"].cooling_medium,
             profiles["sae8620_tempera_oleo.json"].soak_rule_min_per_mm),
            ("oleo", 3.0),
        )
        self.assertEqual(
            (profiles["sae4140_nitretacao_gas.json"].cooling_medium,
             profiles["sae4140_nitretacao_gas.json"].atmosphere),
            ("forno", "gas"),
        )
        self.assertAlmostEqual(
            profiles["sae1020_alivio_tensoes_solda.json"].soak_rule_min_per_mm,
            2.362,
        )
        self.assertEqual(profiles["sae1020_alivio_tensoes_solda.json"].segments[0].target_c, 595.0)
        self.assertEqual(profiles["c17200_envelhecimento.json"].segments[0].target_c, 315.0)

    def test_gap_filling_profiles_load_and_cite_books(self) -> None:
        catalog = default_catalog()
        store = ProfileStore(DEFAULT_PROFILES_DIR)
        expected = {
            "fc250_alivio_tensoes.json": ("FC250", "alivio_tensoes", "estabilidade_dimensional", 600.0),
            "fc250_recozimento.json": ("FC250", "recozimento", "usinabilidade", 740.0),
            "fcd450_alivio_tensoes.json": ("FCD450", "alivio_tensoes", "estabilidade_dimensional", 540.0),
            "fcd450_recozimento.json": ("FCD450", "recozimento", "usinabilidade", 710.0),
            "az31b_alivio_tensoes.json": ("AZ31B", "alivio_tensoes", "estabilidade_dimensional", 150.0),
            "az31b_recozimento.json": ("AZ31B", "recozimento", "usinabilidade", 345.0),
            "az91d_solubilizacao.json": ("AZ91D", "envelhecimento_solubilizacao", "estrutural_leve", 413.0),
            "az91d_envelhecimento_t6.json": ("AZ91D", "envelhecimento_solubilizacao", "estrutural_leve", 168.0),
            "zamak3_estabilizacao.json": ("Zamak_3", "alivio_tensoes", "estabilidade_dimensional", 100.0),
            "maraging300_solubilizacao.json": ("Maraging_300", "envelhecimento_solubilizacao", "tenacidade_choque", 815.0),
            "maraging300_envelhecimento.json": ("Maraging_300", "envelhecimento_solubilizacao", "tenacidade_choque", 480.0),
            "m2_tempera.json": ("AISI_M2", "tempera_revenimento", "desgaste_eixos", 1190.0),
            "m2_revenido.json": ("AISI_M2", "tempera_revenimento", "desgaste_eixos", 550.0),
        }
        for filename, (material_id, process_id, purpose_id, target) in expected.items():
            with self.subTest(profile=filename):
                entry = catalog.entry_for_profile_file(filename)
                self.assertIsNotNone(entry, filename)
                assert entry is not None
                self.assertEqual(entry.material_id, material_id)
                self.assertEqual(entry.process_id, process_id)
                self.assertEqual(entry.purpose_id, purpose_id)
                self.assertEqual(entry.source_id, "livros-normas-metalurgia")
                material = catalog.material(material_id)
                self.assertIsNotNone(material, material_id)
                assert material is not None
                self.assertEqual(material.source_id, "livros-normas-metalurgia")
                self.assertTrue(material.is_indicative)
                self.assertTrue(material.requires_user_validation)
                self.assertTrue(material.safety_warnings)
                profile = store.load(DEFAULT_PROFILES_DIR / filename)
                self.assertEqual(profile.validate(), [])
                self.assertEqual(profile.material, material_id)
                self.assertAlmostEqual(profile.max_target_c, target, places=6)
                self.assertIsNotNone(profile.cooling_medium, filename)
                self.assertIsNotNone(profile.atmosphere, filename)
                self.assertEqual(Profile.from_json(profile.to_json()).to_dict(), profile.to_dict())

        # Cobertura de segurança específica dos novos grupos.
        m2 = store.load(DEFAULT_PROFILES_DIR / "m2_tempera.json")
        self.assertEqual(m2.max_temp_c, 1200.0)
        self.assertEqual((m2.cooling_medium, m2.atmosphere), ("oleo", "protetora"))
        self.assertIn("1200", m2.description)
        for name in ("az31b_alivio_tensoes.json", "az31b_recozimento.json", "az91d_solubilizacao.json"):
            profile = store.load(DEFAULT_PROFILES_DIR / name)
            self.assertEqual(profile.atmosphere, "protetora")
            self.assertIn("inflam", profile.description.lower())
        zamak = store.load(DEFAULT_PROFILES_DIR / "zamak3_estabilizacao.json")
        self.assertIn("não recebem solubilização", zamak.description.lower())

    def test_aliases_preserve_current_profile_material_ids(self) -> None:
        catalog = default_catalog()
        expected = {
            "AA_2024": "AA_2024",
            "AA 2024": "AA_2024",
            "AA2024": "AA_2024",
            "SAE_1020": "SAE_1020",
            "SAE 1020": "SAE_1020",
            "SAE_4140": "SAE_4140",
            "SAE 4140": "SAE_4140",
            "SAE4140": "SAE_4140",
            "AISI_D2": "AISI_D2",
            "AISI D2": "AISI_D2",
            "AISI_H13": "AISI_H13",
            "AISI H13": "AISI_H13",
            "AISI_O1": "AISI_O1",
            "AISI O1": "AISI_O1",
            "Ti-6Al-4V": "Ti-6Al-4V",
            "Ti6Al4V": "Ti-6Al-4V",
        }
        for raw, wanted in expected.items():
            material = catalog.resolve_material(raw)
            self.assertIsNotNone(material, raw)
            self.assertEqual(material.id, wanted, raw)
        for profile in _load_repo_profiles().values():
            material = catalog.resolve_material(profile.material)
            self.assertIsNotNone(material, profile.material)
        self.assertIsNone(catalog.resolve_material("Liga_Exotica_Inexistente"))

    def test_validator_rejects_missing_provenance_and_bad_values(self) -> None:
        raw = json.loads(DEFAULT_CATALOG_PATH.read_text(encoding="utf-8"))
        bad = copy.deepcopy(raw)
        del bad["materials"][0]["license"]
        del bad["materials"][0]["standard_ref"]
        bad["materials"][0]["nominal_density_kg_m3"] = 0
        bad["materials"][0]["typical_temp_range_c"] = [900, 20]
        bad["materials"][0]["is_indicative"] = True
        bad["materials"][0]["requires_user_validation"] = False
        errors = validate_catalog_data(bad, profiles_dir=DEFAULT_PROFILES_DIR)
        joined = "\n".join(errors)
        self.assertIn("license", joined)
        self.assertIn("standard_ref", joined)
        self.assertIn("nominal_density_kg_m3", joined)
        self.assertIn("typical_temp_range_c", joined)
        self.assertIn("requires_user_validation", joined)

        bad2 = copy.deepcopy(raw)
        bad2["entries"][0]["material_id"] = "NAO_EXISTE"
        bad2["entries"][1]["purpose_id"] = "finalidade_inexistente"
        bad2["entries"][2]["profile_file"] = "../fora.json"
        errors2 = validate_catalog_data(bad2, profiles_dir=DEFAULT_PROFILES_DIR)
        joined2 = "\n".join(errors2)
        self.assertIn("material_id desconhecido", joined2)
        self.assertIn("purpose_id desconhecido", joined2)
        self.assertIn("profile_file", joined2)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "catalogo_invalido.json"
            path.write_text("{não é json", encoding="utf-8")
            with self.assertRaises(CatalogError):
                load_catalog(path)

    def test_missing_profile_in_dataset_is_reported(self) -> None:
        raw = json.loads(DEFAULT_CATALOG_PATH.read_text(encoding="utf-8"))
        raw["entries"] = [e for e in raw["entries"] if e["profile_file"] != "sae4140_revenido_550.json"]
        errors = validate_catalog_data(raw, profiles_dir=DEFAULT_PROFILES_DIR, require_all_profiles=True)
        self.assertTrue(any("sae4140_revenido_550.json" in e for e in errors), errors)


class TaxonomyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = default_catalog()
        cls.profiles = _load_repo_profiles()

    def test_three_level_tree_and_search(self) -> None:
        tree = build_taxonomy_tree(self.catalog, self.profiles)
        self.assertEqual(tree.catalog_version, self.catalog.catalog_version)
        # O processo sem finalidades/perfis no dataset (austêmpera) não entra
        # na árvore de 3 níveis.
        self.assertEqual(len(tree.nodes), 8)
        self.assertNotIn("austempera", {node.id for node in tree.nodes})
        self.assertEqual(tree.total_leaves, 88)
        for process in tree.nodes:
            self.assertTrue(process.name)
            self.assertTrue(process.purposes)
            for purpose in process.purposes:
                self.assertTrue(purpose.name)
                for leaf in purpose.leaves:
                    self.assertTrue(leaf.profile_file.endswith(".json"))
                    self.assertTrue(leaf.profile_name)
                    self.assertTrue(leaf.taxonomy_path.startswith(process.name))
                    self.assertTrue(leaf.provenance_badge)
                    self.assertTrue(leaf.data_source_ref)
                    self.assertIsNotNone(leaf.profile)

        leaf = tree.find_leaf(profile_file="sae4140_tempera_oleo_eixo_escalonado.json")
        self.assertIsNotNone(leaf)
        self.assertEqual(leaf.profile_id, "sae4140_tempera_oleo_eixo_escalonado")
        self.assertIn("Têmpera e revenimento", leaf.taxonomy_path)
        self.assertIn("SAE 4140", leaf.taxonomy_path)

        inconel = build_taxonomy_tree(self.catalog, self.profiles, query="inconel")
        self.assertEqual(inconel.total_leaves, 2)
        self.assertTrue(all("Inconel" in leaf.material_name for leaf in inconel.all_leaves()))
        cement = build_taxonomy_tree(self.catalog, self.profiles, query="cementacao")
        self.assertEqual(cement.total_leaves, 5)
        accented = build_taxonomy_tree(self.catalog, self.profiles, query="têmpera")
        self.assertGreater(accented.total_leaves, 20)
        for leaf in accented.all_leaves():
            haystack = " ".join(
                (leaf.profile_name, leaf.taxonomy_path, leaf.label)
            ).lower()
            self.assertIn("têmpera", haystack)
        nothing = build_taxonomy_tree(self.catalog, self.profiles, query="zzzz_nao_existe")
        self.assertEqual(nothing.total_leaves, 0)

    def test_cross_filters_signal_without_blocking_tree(self) -> None:
        leaf = build_taxonomy_tree(self.catalog, self.profiles).find_leaf(
            profile_file="sae4140_tempera_oleo_eixo_escalonado.json"
        )
        assert leaf is not None
        profile = leaf.profile
        material = leaf.material
        assert profile is not None and material is not None

        ok = check_compatibility(
            profile,
            material,
            PieceState(massa_kg=4.624, secao_critica_mm=5.0, t_max_c=1250.0, material_liga="SAE_4140"),
        )
        self.assertIn(ok.severity, (SEVERITY_OK, SEVERITY_WARNING))
        self.assertNotIn("t_max_hardware", ok.flags)

        hardware = check_compatibility(
            profile,
            material,
            PieceState(massa_kg=4.624, secao_critica_mm=5.0, t_max_c=500.0, material_liga="SAE_4140"),
        )
        self.assertEqual(hardware.severity, SEVERITY_INCOMPATIBLE)
        self.assertIn("t_max_hardware", hardware.flags)
        self.assertTrue(hardware.messages)

        section = check_compatibility(
            profile,
            material,
            PieceState(massa_kg=4.624, secao_critica_mm=25.0, t_max_c=1250.0, material_liga="SAE_4140"),
        )
        self.assertIn("secao_exige_oleo", section.flags)
        self.assertEqual(section.severity, SEVERITY_WARNING)

        other_material = check_compatibility(
            profile,
            material,
            PieceState(massa_kg=4.624, secao_critica_mm=5.0, t_max_c=1250.0, material_liga="AA_2024"),
        )
        self.assertIn("liga_diferente", other_material.flags)

        far_mass = check_compatibility(
            profile,
            material,
            PieceState(massa_kg=100.0, secao_critica_mm=5.0, t_max_c=1250.0, material_liga="SAE_4140"),
        )
        self.assertIn("massa_distante_referencia", far_mass.flags)

        # Faixa de ganhos com limite superior finito: massa acima fica fora.
        banded = Profile.from_dict(
            {
                **profile.to_dict(),
                "gain_profiles": [
                    {
                        "name": "Faixa curta",
                        "min_mass_kg": 0.0,
                        "max_mass_kg": 2.0,
                        "kp": 1.0,
                        "ki": 0.0,
                        "kd": 0.0,
                    }
                ],
            }
        )
        outside_band = check_compatibility(
            banded,
            material,
            PieceState(massa_kg=100.0, secao_critica_mm=5.0, t_max_c=1250.0, material_liga="SAE_4140"),
        )
        self.assertIn("massa_fora_faixas_ganhos", outside_band.flags)
        self.assertIn("massa_distante_referencia", outside_band.flags)

        # A árvore continua mostrando o perfil incompatível (sinaliza, não bloqueia).
        tree = build_taxonomy_tree(
            self.catalog,
            self.profiles,
            piece=PieceState(massa_kg=4.624, secao_critica_mm=25.0, t_max_c=500.0, material_liga="AA_2024"),
        )
        self.assertEqual(tree.total_leaves, 88)
        flagged = tree.find_leaf(profile_file="sae4140_tempera_oleo_eixo_escalonado.json")
        self.assertIsNotNone(flagged)
        assert flagged is not None
        self.assertEqual(flagged.compatibility.severity, SEVERITY_INCOMPATIBLE)
        self.assertIn("t_max_hardware", flagged.compatibility.flags)

    def test_compatibility_uses_max_target_and_flags_temper_embrittlement(self) -> None:
        catalog = default_catalog()
        aa2024 = catalog.material("AA_2024")
        aa7075 = catalog.material("AA_7075")
        sae4140 = catalog.material("SAE_4140")
        assert aa2024 is not None and aa7075 is not None and sae4140 is not None
        profiles = _load_repo_profiles()
        sol_2024 = profiles["aa2024_solubilizacao.json"]
        sol_7075 = profiles["aa7075_solubilizacao.json"]

        # max_temp_c é teto específico da liga (505 °C para 2024; 480 °C para 7075)
        # e o alvo real (493/470 °C) é o comparado com a faixa típica da liga.
        self.assertEqual(sol_2024.max_temp_c, 505.0)
        self.assertEqual(sol_2024.max_target_c, 493.0)
        self.assertEqual(sol_2024.max_target_c, max(s.target_c for s in sol_2024.segments))
        self.assertNotIn(
            "fora_faixa_tipica_liga",
            check_compatibility(sol_2024, aa2024, None).flags,
        )
        self.assertEqual(sol_7075.max_temp_c, 480.0)
        self.assertEqual(sol_7075.max_target_c, 470.0)
        self.assertNotIn(
            "fora_faixa_tipica_liga",
            check_compatibility(sol_7075, aa7075, None).flags,
        )
        out_7075 = Profile(
            name="7075 acima da faixa",
            material="AA 7075",
            max_temp_c=480.0,
            segments=[Segment(name="s", target_c=485.0, ramp_rate_c_h=150.0, soak_min=30.0)],
        )
        self.assertIn(
            "fora_faixa_tipica_liga",
            check_compatibility(out_7075, aa7075, None).flags,
        )

        in_band = Profile(
            name="Faixa",
            material="AA 2024",
            max_temp_c=1200.0,
            segments=[Segment(name="s", target_c=450.0, ramp_rate_c_h=150.0, soak_min=30.0)],
        )
        out_band = Profile(
            name="Fora",
            material="AA 2024",
            max_temp_c=1200.0,
            segments=[Segment(name="s", target_c=550.0, ramp_rate_c_h=150.0, soak_min=30.0)],
        )
        self.assertNotIn(
            "fora_faixa_tipica_liga",
            check_compatibility(in_band, aa2024, None).flags,
        )
        self.assertIn(
            "fora_faixa_tipica_liga",
            check_compatibility(out_band, aa2024, None).flags,
        )
        self.assertEqual(Profile(name="vazio", material="", max_temp_c=500.0, segments=[]).max_target_c, 0.0)

        temper_300 = Profile(
            name="Revenido 300",
            material="SAE 4140",
            max_temp_c=500.0,
            segments=[Segment(name="Rev", target_c=300.0, ramp_rate_c_h=150.0, soak_min=60.0)],
        )
        flagged = check_compatibility(
            temper_300, sae4140, None, process_id="tempera_revenimento"
        )
        self.assertIn("revenido_fragilizacao", flagged.flags)
        self.assertEqual(flagged.severity, SEVERITY_WARNING)
        self.assertNotIn(
            "revenido_fragilizacao",
            check_compatibility(temper_300, sae4140, None, process_id="alivio_tensoes").flags,
        )
        self.assertNotIn(
            "revenido_fragilizacao",
            check_compatibility(temper_300, sae4140, None).flags,
        )
        for target, expected in ((250.0, True), (350.0, True), (200.0, False), (360.0, False), (180.0, False)):
            profile = Profile(
                name=f"Alvo {target:g}",
                material="SAE 4140",
                max_temp_c=500.0,
                segments=[Segment(name="s", target_c=target, ramp_rate_c_h=150.0, soak_min=30.0)],
            )
            flags = check_compatibility(
                profile, sae4140, None, process_id="tempera_revenimento"
            ).flags
            self.assertEqual("revenido_fragilizacao" in flags, expected, target)

    def test_guided_options_cascade_and_compatibility(self) -> None:
        opts = guided_options(self.catalog)
        self.assertEqual(len(opts.purposes), 10)
        process_ids = {p.id for p in opts.processes}
        self.assertNotIn("austempera", process_ids)  # sem perfis no dataset
        for process_id in ("homogeneizacao", "inducao_chama", "criogenia"):
            self.assertNotIn(process_id, process_ids)
        self.assertIn("tempera_revenimento", process_ids)

        opts = guided_options(self.catalog, purpose_id="desgaste_eixos")
        self.assertIn("tempera_revenimento", {p.id for p in opts.processes})
        self.assertIn("cementacao_caixa", {p.id for p in opts.processes})
        self.assertNotIn("normalizacao", {p.id for p in opts.processes})

        opts = guided_options(
            self.catalog,
            purpose_id="desgaste_eixos",
            process_id="tempera_revenimento",
        )
        self.assertGreaterEqual(len(opts.materials), 1)
        self.assertTrue(all(m.id for m in opts.materials))
        self.assertTrue(all(e.process_id == "tempera_revenimento" for e in opts.entries))
        self.assertTrue(all(e.purpose_id == "desgaste_eixos" for e in opts.entries))

        material_ids = [m.id for m in opts.materials]
        self.assertIn("SAE_4140", material_ids)
        narrowed = guided_options(
            self.catalog,
            purpose_id="desgaste_eixos",
            process_id="tempera_revenimento",
            material_id="SAE_4140",
        )
        self.assertEqual([m.id for m in narrowed.materials], ["SAE_4140"])
        self.assertEqual(len(narrowed.entries), 3)
        self.assertTrue(all(e.material_id == "SAE_4140" for e in narrowed.entries))

        # Processo incompatível com a finalidade é descartado (fallback limpo).
        fallback = guided_options(
            self.catalog,
            purpose_id="desgaste_eixos",
            process_id="normalizacao",
        )
        self.assertIsNone(fallback.entries and None)
        self.assertTrue(all(e.purpose_id == "desgaste_eixos" for e in fallback.entries))
        self.assertTrue(all(e.process_id != "normalizacao" for e in fallback.entries))

    def test_unclassified_custom_profile_kept_in_tree(self) -> None:
        custom = Profile(
            name="Perfil personalizado de teste",
            material="Liga_Exotica",
            max_temp_c=600.0,
            segments=[Segment(name="Teste", target_c=200.0, ramp_rate_c_h=300.0, soak_min=5.0)],
        )
        profiles = dict(self.profiles)
        profiles["perfil_personalizado_teste.json"] = custom
        tree = build_taxonomy_tree(self.catalog, profiles)
        self.assertEqual(tree.total_leaves, 89)
        self.assertEqual(len(tree.nodes), 9)
        unclassified = next(n for n in tree.nodes if n.id == UNCLASSIFIED_PROCESS_ID)
        self.assertGreaterEqual(unclassified.leaf_count, 1)
        leaf = tree.find_leaf(profile_file="perfil_personalizado_teste.json")
        self.assertIsNotNone(leaf)
        assert leaf is not None
        self.assertFalse(leaf.is_catalog_entry)
        self.assertEqual(leaf.profile_name, custom.name)
        self.assertEqual(leaf.process_id, UNCLASSIFIED_PROCESS_ID)


class ProfileMetadataAndSessionTests(unittest.TestCase):
    def test_legacy_profile_json_reads_cleanly_and_roundtrips_without_new_keys(self) -> None:
        raw = json.loads((DEFAULT_PROFILES_DIR / "aa2024_envelhecimento_t6.json").read_text(encoding="utf-8"))
        self.assertNotIn("taxonomy_path", raw)
        self.assertNotIn("catalog_version", raw)
        self.assertNotIn("data_source_ref", raw)
        profile = Profile.from_dict(raw)
        self.assertIsNone(profile.taxonomy_path)
        self.assertIsNone(profile.catalog_version)
        self.assertIsNone(profile.data_source_ref)
        self.assertEqual(profile.validate(), [])
        dumped = profile.to_dict()
        for key in ("taxonomy_path", "catalog_version", "data_source_ref"):
            self.assertNotIn(key, dumped)
        self.assertEqual(Profile.from_dict(dumped).to_dict(), dumped)

    def test_optional_catalog_metadata_roundtrip_and_validation(self) -> None:
        raw = json.loads((DEFAULT_PROFILES_DIR / "sae4140_tempera_oleo.json").read_text(encoding="utf-8"))
        raw.update(
            {
                "taxonomy_path": "Têmpera e revenimento > Resistência ao desgaste / eixos > SAE_4140",
                "catalog_version": "2026.12-open.1",
                "data_source_ref": "data/alloys_open/catalog.json#tempera_revenimento/desgaste_eixos/sae4140_tempera_oleo",
            }
        )
        profile = Profile.from_dict(raw)
        self.assertEqual(profile.validate(), [])
        dumped = profile.to_dict()
        for key in ("taxonomy_path", "catalog_version", "data_source_ref"):
            self.assertEqual(dumped[key], raw[key])
        restored = Profile.from_json(profile.to_json())
        self.assertEqual(restored.to_dict(), dumped)

        for field in ("taxonomy_path", "catalog_version", "data_source_ref"):
            kwargs = {field: 123}
            bad = Profile(name="Metadado inválido", max_temp_c=500.0, segments=[Segment(name="s", target_c=100.0, ramp_rate_c_h=100.0)], **kwargs)
            self.assertTrue(any(field in error for error in bad.validate()), (field, bad.validate()))
            bad_raw = dict(raw)
            bad_raw[field] = {"nao": "string"}
            with self.assertRaises(ValueError):
                Profile.from_dict(bad_raw)

    def test_process_metadata_roundtrip_validation_and_legacy_compat(self) -> None:
        base = json.loads(
            (DEFAULT_PROFILES_DIR / "sae4140_tempera_oleo.json").read_text(encoding="utf-8")
        )
        for key in ("cooling_medium", "atmosphere", "soak_rule_min_per_mm"):
            self.assertNotIn(key, base)
        legacy = Profile.from_dict(base)
        self.assertIsNone(legacy.cooling_medium)
        self.assertIsNone(legacy.atmosphere)
        self.assertIsNone(legacy.soak_rule_min_per_mm)
        for key in ("cooling_medium", "atmosphere", "soak_rule_min_per_mm"):
            self.assertNotIn(key, legacy.to_dict())
        self.assertEqual(Profile.from_json(legacy.to_json()).to_dict(), legacy.to_dict())

        meta = {
            **base,
            "cooling_medium": " Oleo ",
            "atmosphere": "AR",
            "soak_rule_min_per_mm": "2.5",
        }
        profile = Profile.from_dict(meta)
        self.assertEqual(profile.validate(), [])
        self.assertEqual(profile.cooling_medium, "oleo")
        self.assertEqual(profile.atmosphere, "ar")
        self.assertEqual(profile.soak_rule_min_per_mm, 2.5)
        dumped = profile.to_dict()
        self.assertEqual(dumped["cooling_medium"], "oleo")
        self.assertEqual(dumped["atmosphere"], "ar")
        self.assertEqual(dumped["soak_rule_min_per_mm"], 2.5)
        restored = Profile.from_json(profile.to_json())
        self.assertEqual(restored.to_dict(), dumped)

        for extra in (
            {"cooling_medium": "plasma"},
            {"atmosphere": "argon"},
            {"cooling_medium": 123},
            {"atmosphere": {"a": 1}},
            {"soak_rule_min_per_mm": 0.0},
            {"soak_rule_min_per_mm": -1.0},
            {"soak_rule_min_per_mm": 20.01},
            {"soak_rule_min_per_mm": float("nan")},
        ):
            with self.assertRaises(ValueError, msg=str(extra)):
                Profile.from_dict({**base, **extra})

        # Limites aceitos nas bordas do metadado.
        for valid_rule in (0.001, 20.0):
            self.assertEqual(
                Profile.from_dict({**base, "soak_rule_min_per_mm": valid_rule}).validate(),
                [],
            )
        for valid_medium in ("ar", "oleo", "agua", "forno", "gas"):
            self.assertEqual(
                Profile.from_dict({**base, "cooling_medium": valid_medium}).validate(),
                [],
            )
        for valid_atm in ("ar", "caixa", "gas", "vacuo", "protetora"):
            self.assertEqual(
                Profile.from_dict({**base, "atmosphere": valid_atm}).validate(),
                [],
            )

    def test_engine_session_metadata_reports_profile_id_and_source_ref(self) -> None:
        self.assertEqual(catalog_reference_for_profile(None)["profile_id"], None)
        profile = Profile.from_json(
            (DEFAULT_PROFILES_DIR / "sae4140_tempera_oleo.json").read_text(encoding="utf-8")
        )
        engine = ControlEngine()
        engine.start(profile, 25.0)
        meta = engine.cycle_metadata()
        self.assertEqual(meta["profile_id"], "sae4140_tempera_oleo")
        self.assertEqual(
            meta["source_ref"],
            "data/alloys_open/catalog.json#tempera_revenimento/desgaste_eixos/sae4140_tempera_oleo",
        )
        self.assertEqual(meta["profile"]["profile_id"], "sae4140_tempera_oleo")
        self.assertEqual(meta["profile"]["source_ref"], meta["source_ref"])
        self.assertIn("taxonomy_path", meta["profile"])
        self.assertEqual(meta["catalog_version"], "2026.12-open.9")

        custom = Profile(
            name="Perfil custom rastreável",
            material="SAE 4140",
            max_temp_c=500.0,
            segments=[Segment(name="s", target_c=150.0, ramp_rate_c_h=300.0, soak_min=2.0)],
            taxonomy_path="Processo custom > Finalidade custom > Liga custom",
            catalog_version="2026.12-open.1",
            data_source_ref="data/alloys_open/catalog.json#entrada_custom",
        )
        engine_custom = ControlEngine()
        engine_custom.start(custom, 25.0)
        meta_custom = engine_custom.cycle_metadata()
        self.assertEqual(meta_custom["source_ref"], "data/alloys_open/catalog.json#entrada_custom")
        self.assertEqual(meta_custom["profile_id"], "entrada_custom")
        self.assertEqual(meta_custom["profile"]["taxonomy_path"], custom.taxonomy_path)

        legacy = Profile(
            name="Perfil legado sem catálogo XYZ",
            material="SAE 4140",
            max_temp_c=500.0,
            segments=[Segment(name="s", target_c=150.0, ramp_rate_c_h=300.0, soak_min=2.0)],
        )
        engine_legacy = ControlEngine()
        engine_legacy.start(legacy, 25.0)
        meta_legacy = engine_legacy.cycle_metadata()
        self.assertEqual(meta_legacy["profile_id"], legacy.name)
        self.assertIsNone(meta_legacy["source_ref"])

    def test_csv_sidecar_header_carries_traceability_keys(self) -> None:
        profile = Profile.from_json(
            (DEFAULT_PROFILES_DIR / "sae4140_tempera_oleo.json").read_text(encoding="utf-8")
        )
        engine = ControlEngine()
        engine.start(profile, 25.0)
        with tempfile.TemporaryDirectory() as tmp:
            logger = CsvLogger(tmp, filename="forno_sessao.csv")
            path = logger.write_metadata(engine.cycle_metadata())
            logger.close()
            meta = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(meta["schema_version"], 1)
            self.assertEqual(meta["profile_id"], "sae4140_tempera_oleo")
            self.assertTrue(meta["source_ref"].startswith("data/alloys_open/catalog.json#"))
            self.assertEqual(meta["catalog_version"], "2026.12-open.9")
            self.assertEqual(meta["cycles"][0]["profile"]["profile_id"], "sae4140_tempera_oleo")
            # Cabeçalho fixo de 8 colunas do CSV não muda.
            self.assertEqual(
                logger.path.read_text(encoding="utf-8").splitlines()[0],
                "timestamp_iso,elapsed_s,state,seg_idx,sp_c,pv_c,duty_pct,fault_code",
            )


if __name__ == "__main__":
    unittest.main()
