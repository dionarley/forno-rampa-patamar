"""Testes de UI do catálogo aberto: seletor guiado, árvore, badge e metadados.

Roda offscreen quando PySide6 está disponível (mesmo padrão de
``tests/test_ui_smoke.py``). Usa o backend simulado e QSettings temporário.
"""

from __future__ import annotations

import csv
import glob
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication

    _HAS_QT = True
except Exception:  # pragma: no cover - ambiente sem PySide6/display
    QApplication = None  # type: ignore[assignment]
    _HAS_QT = False

from forno_app.core.catalog import DEFAULT_PROFILES_DIR
from forno_app.core.profile import Profile
from forno_app.core.taxonomy import SEVERITY_INCOMPATIBLE, PieceState


def _wait(app, condition, timeout: float = 10.0, step: float = 0.02) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(step)
    app.processEvents()
    return bool(condition())


@unittest.skipUnless(_HAS_QT, "PySide6 não disponível neste ambiente")
class CatalogUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtCore import QSettings

        cls._settings_dir = tempfile.TemporaryDirectory()
        # Isola preferências (QSettings e ~/.local/share via XDG_DATA_HOME).
        cls._old_xdg_data_home = os.environ.get("XDG_DATA_HOME")
        os.environ["XDG_DATA_HOME"] = cls._settings_dir.name
        QSettings.setPath(
            QSettings.Format.NativeFormat,
            QSettings.Scope.UserScope,
            cls._settings_dir.name,
        )
        cls.app = QApplication.instance() or QApplication([])
        from forno_app.ui.main_window import MainWindow

        cls.MainWindow = MainWindow

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._old_xdg_data_home is None:
            os.environ.pop("XDG_DATA_HOME", None)
        else:
            os.environ["XDG_DATA_HOME"] = cls._old_xdg_data_home
        cls._settings_dir.cleanup()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.window = self.MainWindow()
        self.window._confirm = lambda *a, **k: True
        self.window.show()
        self.app.processEvents()
        self.window._apply_log_dir(str(Path(self.tmp.name) / "logs"))
        self.assertTrue(
            _wait(
                self.app,
                lambda: self.window.log_path_label.text().startswith(self.tmp.name),
                5.0,
            )
        )

    def tearDown(self) -> None:
        self.window._confirm = lambda *a, **k: True
        self.window.close()
        self.app.processEvents()
        self.window.worker.wait(4000)
        self.tmp.cleanup()

    def _pick_guided(
        self,
        purpose_id: str,
        process_id: str,
        material_id: str,
        profile_file: str,
    ) -> None:
        g = self.window.guided_profile_selector
        # Cada etapa depende da anterior: escolhe na ordem Finalidade → Processo → Liga.
        for combo, wanted in (
            (g.purpose_combo, purpose_id),
            (g.process_combo, process_id),
            (g.material_combo, material_id),
        ):
            idx = combo.findData(wanted)
            self.assertGreaterEqual(idx, 0, wanted)
            combo.setCurrentIndex(idx)
            self.app.processEvents()
        self.assertTrue(g.select_profile_file(profile_file), profile_file)
        self.app.processEvents()

    def test_guided_selector_steps_apply_profile_and_scaling(self) -> None:
        w = self.window
        g = w.guided_profile_selector

        # Quatro etapas presente e populadas, sem processo vazio do dataset.
        self.assertEqual(g.purpose_combo.count(), 10)
        self.assertIn("desgaste_eixos", [g.purpose_combo.itemData(i) for i in range(g.purpose_combo.count())])
        self.assertNotEqual(g.process_combo.currentData(), "austempera")
        self.assertEqual(g.step_labels["profile"].text(), "4. Perfil recomendado:")
        self.assertEqual(g.apply_btn.text(), "Aplicar ao perfil e escalonamento")
        self.assertTrue(g.apply_btn.isEnabled())

        idx_purpose = g.purpose_combo.findData("desgaste_eixos")
        self.assertGreaterEqual(idx_purpose, 0)
        g.purpose_combo.setCurrentIndex(idx_purpose)
        self.app.processEvents()
        processes = [g.process_combo.itemData(i) for i in range(g.process_combo.count())]
        self.assertIn("tempera_revenimento", processes)
        self.assertNotIn("austempera", processes)
        self.assertNotIn("normalizacao", processes)

        idx_process = g.process_combo.findData("tempera_revenimento")
        self.assertGreaterEqual(idx_process, 0)
        g.process_combo.setCurrentIndex(idx_process)
        self.app.processEvents()
        materials = [g.material_combo.itemData(i) for i in range(g.material_combo.count())]
        self.assertIn("SAE_4140", materials)
        material_texts = [g.material_combo.itemText(i) for i in range(g.material_combo.count())]
        self.assertIn("— Ferrosos —", material_texts)

        idx_material = g.material_combo.findData("SAE_4140")
        self.assertGreaterEqual(idx_material, 0)
        g.material_combo.setCurrentIndex(idx_material)
        self.app.processEvents()
        profiles = [g.profile_combo.itemData(i)["profile_file"] for i in range(g.profile_combo.count())]
        self.assertEqual(len(profiles), 3)
        self.assertIn("sae4140_tempera_oleo_eixo_escalonado.json", profiles)

        target = "sae4140_tempera_oleo_eixo_escalonado.json"
        self.assertTrue(g.select_profile_file(target))
        self.app.processEvents()
        self.assertTrue(g.apply_btn.isEnabled())
        self.assertIn("Peça atual", g.info_label.text())
        self.assertIn("Origem:", g.provenance_label.text())
        self.assertIn("indicativo", g.provenance_label.text())

        g.apply_btn.click()
        self.app.processEvents()
        selected = w.current_profile()
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected.name, "SAE 4140 — Têmpera (óleo) — eixo Ø50×300 escalonado")
        self.assertEqual(w._current_material(), "SAE_4140")
        self.assertAlmostEqual(w.geom_density_spin.value(), 7850.0, places=1)
        self.assertTrue(w.geom_scale_check.isChecked())
        self.assertIn(selected.name, w.profile_combo.currentText())
        self.assertEqual(g.selected_profile_file(), target)
        self.assertEqual(w.catalog_tree._leaf_data_for_item(w.catalog_tree.tree.currentItem())["profile_file"], target)

    def test_catalog_tree_search_double_click_editor_apply_and_material_shortcut(self) -> None:
        w = self.window
        tree = w.catalog_tree
        g = w.guided_profile_selector

        # Árvore de três níveis: 8 processos com finalidade/perfis + 88 folhas.
        self.assertEqual(tree.tree.topLevelItemCount(), 8)
        self.assertEqual(len(tree._leaf_items), 88)
        self.assertEqual(tree.visible_leaf_count(), 88)
        self.assertEqual(tree.tree.columnCount(), 2)
        self.assertIn("88 perfil(is)", tree.status_label.text())
        self.assertIn("2026.12-open.8", tree.status_label.text())
        first_process = tree.tree.topLevelItem(0)
        self.assertGreaterEqual(first_process.childCount(), 1)
        self.assertGreaterEqual(first_process.child(0).childCount(), 1)

        # Busca textual sem alterar o perfil selecionado.
        current_before = w.current_profile().name
        tree.search_edit.setText("inconel")
        self.app.processEvents()
        self.assertEqual(tree.visible_leaf_count(), 2)
        self.assertIn("2 de 88", tree.status_label.text())
        visible_roots = [
            tree.tree.topLevelItem(i).text(0)
            for i in range(tree.tree.topLevelItemCount())
            if not tree.tree.topLevelItem(i).isHidden()
        ]
        self.assertEqual(len(visible_roots), 1)
        self.assertIn("Envelhecimento", visible_roots[0])
        self.assertEqual(w.current_profile().name, current_before)

        tree.search_edit.setText("zzzz_nao_existe")
        self.app.processEvents()
        self.assertEqual(tree.visible_leaf_count(), 0)
        self.assertIn("Nenhum perfil", tree.status_label.text())
        tree.search_edit.setText("")
        self.app.processEvents()
        self.assertEqual(tree.visible_leaf_count(), 88)

        # Duplo clique carrega o perfil (sem forçar escalonamento) e sincroniza o wizard.
        target_file = "aa6061_envelhecimento_t6.json"
        item = tree._leaf_items[target_file]
        tree._on_item_double_clicked(item, 0)
        self.app.processEvents()
        selected = w.current_profile()
        self.assertEqual(selected.name, "AA 6061 — Envelhecimento T6")
        self.assertEqual(w._current_material(), "AA_6061")
        self.assertEqual(g.selected_profile_file(), target_file)
        self.assertEqual(g.material_combo.currentData(), "AA_6061")
        self.assertEqual(g.purpose_combo.currentData(), "estrutural_leve")
        self.assertEqual(tree._leaf_data_for_item(tree.tree.currentItem())["profile_file"], target_file)

        # Abrir no editor pelo sinal da árvore reutiliza o fluxo do botão Editar.
        tree.openInEditorRequested.emit(target_file, "AA 6061 — Envelhecimento T6")
        self.app.processEvents()
        self.assertEqual(w._current_view(), "editor")
        self.assertEqual(w.editor.name_edit.text(), "AA 6061 — Envelhecimento T6")
        w.overview_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_view(), "overview")

        # Atalho de liga da árvore reutiliza o mesmo modelo dos botões de liga.
        tree.materialActivated.emit("SAE_1020")
        self.app.processEvents()
        self.assertEqual(w._current_material(), "SAE_1020")
        self.assertAlmostEqual(w.geom_density_spin.value(), 7850.0, places=1)
        leaf = tree._leaf_info["sae4140_tempera_oleo_eixo_escalonado.json"]
        self.assertIn("liga_diferente", leaf.compatibility.flags)
        self.assertIn("Peça", tree.tree.headerItem().text(1))

        # "Aplicar perfil + escalonamento" da árvore ativa o escalonamento.
        if w.geom_scale_check.isChecked():
            w.geom_scale_check.setChecked(False)
            self.app.processEvents()
        target_apply = "sae4140_tempera_oleo.json"
        tree.applyRequested.emit(target_apply, "SAE 4140 — Têmpera (óleo)")
        self.app.processEvents()
        self.assertEqual(w.current_profile().name, "SAE 4140 — Têmpera (óleo)")
        self.assertTrue(w.geom_scale_check.isChecked())
        self.assertEqual(w._current_material(), "SAE_4140")

    def test_overview_provenance_badge_and_safety_warnings(self) -> None:
        w = self.window
        badge = w.overview_provenance_badge.text()
        self.assertIn("2026.12-open.8", badge)
        self.assertIn("MIT", badge)
        self.assertIn("AA 2024", badge)
        self.assertIn("indicativo", badge)
        self.assertTrue(w.overview_provenance_badge.toolTip().strip())
        self.assertIn("Fonte:", w.overview_provenance_badge.toolTip())
        self.assertIn("Registro:", w.overview_provenance_badge.toolTip())
        self.assertIn("Família: Não ferrosos", w.overview_provenance_badge.toolTip())
        self.assertIn("Família:", w.overview_material_label.text())
        self.assertIn("Não ferrosos", w.overview_material_label.text())
        self.assertTrue(w.overview_safety_label.isVisible())
        safety = w.overview_safety_label.text()
        self.assertIn("Segurança / validação", safety)
        self.assertIn("validação", safety)
        self.assertIn("0,5%", safety)
        self.assertIn("insuficiente", safety)

        # Trocar para perfil do catálogo atualiza o badge/densidade e avisos.
        self._pick_guided(
            "desgaste_eixos",
            "tempera_revenimento",
            "SAE_4140",
            "sae4140_tempera_oleo_eixo_escalonado.json",
        )
        w.guided_profile_selector.apply_btn.click()
        self.app.processEvents()
        badge2 = w.overview_provenance_badge.text()
        self.assertIn("SAE 4140", badge2)
        self.assertIn("SAE_4140", badge2)
        self.assertIn("MIT", badge2)
        self.assertIn("indicativo", badge2)
        self.assertIn("SAE 4140", w.overview_material_label.text())
        safety2 = w.overview_safety_label.text()
        self.assertIn("⚠", safety2)
        self.assertTrue(w.overview_safety_label.isVisible())

        # Compatibilidade da peça/hardware é sinalizada na árvore sem esconder perfis.
        tree = w.catalog_tree
        tree.update_compatibility(w._catalog_profile_map(), PieceState(t_max_c=500.0))
        self.app.processEvents()
        leaf = tree._leaf_info["sae4140_tempera_oleo_eixo_escalonado.json"]
        self.assertEqual(leaf.compatibility.severity, SEVERITY_INCOMPATIBLE)
        self.assertIn("t_max_hardware", leaf.compatibility.flags)
        self.assertEqual(tree.visible_leaf_count(), 88)
        self.assertFalse(tree._leaf_items["sae4140_tempera_oleo_eixo_escalonado.json"].isHidden())
        info = w.guided_profile_selector.info_label.text()
        self.assertIn("Peça atual", info)

    def test_process_metadata_shown_in_guided_selector_and_tree(self) -> None:
        w = self.window
        g = w.guided_profile_selector
        for combo, wanted in (
            (g.purpose_combo, "endurecimento_superficial"),
            (g.process_combo, "nitretacao"),
            (g.material_combo, "SAE_4140"),
        ):
            idx = combo.findData(wanted)
            self.assertGreaterEqual(idx, 0, wanted)
            combo.setCurrentIndex(idx)
            self.app.processEvents()
        self.assertTrue(g.select_profile_file("sae4140_nitretacao_gas.json"))
        self.app.processEvents()
        tip = g.provenance_label.toolTip()
        self.assertIn("Processo:", tip)
        self.assertIn("meio de resfriamento: forno", tip)
        self.assertIn("atmosfera: gas", tip)

        tree = w.catalog_tree
        self.assertTrue(tree.select_profile_file("sae4140_nitretacao_gas.json"))
        self.app.processEvents()
        detail = tree.detail_label.text()
        self.assertIn("Processo:", detail)
        self.assertIn("meio de resfriamento: forno", detail)
        self.assertIn("atmosfera: gas", detail)
        leaf_tip = tree._leaf_items["sae4140_nitretacao_gas.json"].toolTip(0)
        self.assertIn("Processo:", leaf_tip)
        self.assertIn("atmosfera: gas", leaf_tip)

        # Regra de patamar em min/mm também aparece no detalhe da árvore.
        self.assertTrue(tree.select_profile_file("sae8620_tempera_oleo.json"))
        self.app.processEvents()
        detail = tree.detail_label.text()
        self.assertIn("meio de resfriamento: oleo", detail)
        self.assertIn("regra de patamar: 3 min/mm", detail)

        # Finalidade nova com perfis Cu-Be aparece no seletor guiado e sinaliza segurança.
        idx_p = g.purpose_combo.findData("molas_contatos")
        self.assertGreaterEqual(idx_p, 0)
        g.purpose_combo.setCurrentIndex(idx_p)
        self.app.processEvents()
        processes = [g.process_combo.itemData(i) for i in range(g.process_combo.count())]
        self.assertIn("envelhecimento_solubilizacao", processes)
        idx_pr = g.process_combo.findData("envelhecimento_solubilizacao")
        self.assertGreaterEqual(idx_pr, 0)
        g.process_combo.setCurrentIndex(idx_pr)
        self.app.processEvents()
        materials = [g.material_combo.itemData(i) for i in range(g.material_combo.count())]
        self.assertIn("C17200", materials)
        idx_m = g.material_combo.findData("C17200")
        g.material_combo.setCurrentIndex(idx_m)
        self.app.processEvents()
        self.assertTrue(g.select_profile_file("c17200_solubilizacao.json"))
        self.app.processEvents()
        self.assertIn("berílio", g.provenance_label.toolTip().lower())

    def test_profile_editor_preserves_optional_catalog_metadata(self) -> None:
        from forno_app.ui.profile_editor import ProfileEditorWidget

        raw = json.loads(
            (DEFAULT_PROFILES_DIR / "sae4140_tempera_oleo.json").read_text(encoding="utf-8")
        )
        metadata = {
            "taxonomy_path": "Têmpera e revenimento > Resistência ao desgaste / eixos > SAE 4140 (SAE_4140)",
            "catalog_version": "2026.12-open.8",
            "data_source_ref": "data/alloys_open/catalog.json#tempera_revenimento/desgaste_eixos/sae4140_tempera_oleo",
            "cooling_medium": "oleo",
            "atmosphere": "ar",
            "soak_rule_min_per_mm": 2.362,
        }
        legacy = Profile.from_dict(raw)
        editor = ProfileEditorWidget()

        editor.load_profile(legacy)
        built = editor.build_profile()
        self.assertIsNone(built.taxonomy_path)
        self.assertIsNone(built.catalog_version)
        self.assertIsNone(built.data_source_ref)
        self.assertIsNone(built.cooling_medium)
        self.assertIsNone(built.atmosphere)
        self.assertIsNone(built.soak_rule_min_per_mm)
        self.assertNotIn("taxonomy_path", built.to_dict())
        for key in ("cooling_medium", "atmosphere", "soak_rule_min_per_mm"):
            self.assertNotIn(key, built.to_dict())

        with_meta = Profile.from_dict({**raw, **metadata})
        editor.load_profile(with_meta)
        built_meta = editor.build_profile()
        self.assertEqual(built_meta.taxonomy_path, metadata["taxonomy_path"])
        self.assertEqual(built_meta.catalog_version, metadata["catalog_version"])
        self.assertEqual(built_meta.data_source_ref, metadata["data_source_ref"])
        self.assertEqual(built_meta.cooling_medium, metadata["cooling_medium"])
        self.assertEqual(built_meta.atmosphere, metadata["atmosphere"])
        self.assertAlmostEqual(built_meta.soak_rule_min_per_mm, metadata["soak_rule_min_per_mm"])
        self.assertEqual(built_meta.to_dict()["data_source_ref"], metadata["data_source_ref"])
        self.assertEqual(built_meta.to_dict()["cooling_medium"], "oleo")
        self.assertEqual(built_meta.to_dict()["atmosphere"], "ar")
        self.assertAlmostEqual(built_meta.to_dict()["soak_rule_min_per_mm"], 2.362)

    def test_ui_cycle_sidecar_records_catalog_profile_reference(self) -> None:
        w = self.window
        w.connect_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._connected, 5.0), w.conn_status_label.text())
        self._pick_guided(
            "desgaste_eixos",
            "tempera_revenimento",
            "SAE_4140",
            "sae4140_tempera_oleo.json",
        )
        g = w.guided_profile_selector
        g.apply_btn.click()
        self.app.processEvents()
        self.assertEqual(w.current_profile().name, "SAE 4140 — Têmpera (óleo)")
        w.worker.set_time_scale(1.0)

        w.start_btn.click()
        self.assertTrue(
            _wait(self.app, lambda: w._current_state in ("RAMP", "SOAK"), 5.0),
            w._current_state,
        )
        logs = sorted(glob.glob(str(Path(self.tmp.name) / "logs" / "forno_*.csv")))
        self.assertEqual(len(logs), 1)
        meta_path = Path(logs[0]).with_suffix(".meta.json")
        self.assertTrue(
            _wait(
                self.app,
                lambda: meta_path.is_file()
                and meta_path.stat().st_size > 0
                and len(json.loads(meta_path.read_text(encoding="utf-8")).get("cycles", [])) >= 1,
                5.0,
            )
        )
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        expected_ref = (
            "data/alloys_open/catalog.json#"
            "tempera_revenimento/desgaste_eixos/sae4140_tempera_oleo"
        )
        self.assertEqual(meta["profile_id"], "sae4140_tempera_oleo")
        self.assertEqual(meta["source_ref"], expected_ref)
        self.assertEqual(meta["catalog_version"], "2026.12-open.8")
        cycle = meta["cycles"][0]
        self.assertEqual(cycle["profile_id"], "sae4140_tempera_oleo")
        self.assertEqual(cycle["source_ref"], expected_ref)
        self.assertEqual(cycle["profile"]["profile_id"], "sae4140_tempera_oleo")
        self.assertEqual(cycle["profile"]["source_ref"], expected_ref)
        self.assertIn("taxonomy_path", cycle["profile"])
        self.assertIn("effective_config", cycle)
        self.assertIn("scaling", cycle)

        # CSV continua com exatamente 8 colunas fixas.
        with open(logs[0], newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(
            rows[0],
            ["timestamp_iso", "elapsed_s", "state", "seg_idx", "sp_c", "pv_c", "duty_pct", "fault_code"],
        )

        w.finish_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._current_state == "DONE", 5.0), w._current_state)
        meta_done = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(meta_done["cycles"][0]["outcome"], "completed_manual")
        self.assertEqual(meta_done["profile_id"], "sae4140_tempera_oleo")
        self.assertEqual(meta_done["source_ref"], expected_ref)


if __name__ == "__main__":
    unittest.main()
