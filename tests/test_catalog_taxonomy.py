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
    CatalogError,
    default_catalog,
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
        self.assertEqual(catalog.catalog_version, "2026.12-open.1")
        self.assertEqual(catalog.material_count, 30)
        self.assertEqual(catalog.entry_count, 61)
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
            for key in (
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
        self.assertEqual(len(tree.nodes), 6)
        self.assertNotIn("austempera", {node.id for node in tree.nodes})
        self.assertEqual(tree.total_leaves, 61)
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
        self.assertEqual(cement.total_leaves, 2)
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
        self.assertEqual(tree.total_leaves, 61)
        flagged = tree.find_leaf(profile_file="sae4140_tempera_oleo_eixo_escalonado.json")
        self.assertIsNotNone(flagged)
        assert flagged is not None
        self.assertEqual(flagged.compatibility.severity, SEVERITY_INCOMPATIBLE)
        self.assertIn("t_max_hardware", flagged.compatibility.flags)

    def test_guided_options_cascade_and_compatibility(self) -> None:
        opts = guided_options(self.catalog)
        self.assertEqual(len(opts.purposes), 8)
        process_ids = {p.id for p in opts.processes}
        self.assertNotIn("austempera", process_ids)  # sem perfis no dataset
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
        self.assertEqual(tree.total_leaves, 62)
        self.assertEqual(len(tree.nodes), 7)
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
        self.assertEqual(meta["catalog_version"], "2026.12-open.1")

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
            self.assertEqual(meta["catalog_version"], "2026.12-open.1")
            self.assertEqual(meta["cycles"][0]["profile"]["profile_id"], "sae4140_tempera_oleo")
            # Cabeçalho fixo de 8 colunas do CSV não muda.
            self.assertEqual(
                logger.path.read_text(encoding="utf-8").splitlines()[0],
                "timestamp_iso,elapsed_s,state,seg_idx,sp_c,pv_c,duty_pct,fault_code",
            )


if __name__ == "__main__":
    unittest.main()
