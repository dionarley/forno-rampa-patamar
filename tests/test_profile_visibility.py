"""Testes de favoritos/visibilidade de perfis e do editor ciente do catálogo."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QPushButton

    _HAS_QT = True
except Exception:  # pragma: no cover - ambiente sem PySide6/display
    QApplication = None  # type: ignore[assignment]
    QPushButton = None  # type: ignore[assignment]
    _HAS_QT = False

from forno_app.core.catalog import DEFAULT_CATALOG_PATH, default_catalog
from forno_app.core.profile import Profile
from forno_app.storage.profile_list import (
    ProfileListPreferences,
    material_list_key,
    profile_list_key,
)


def _wait(app, condition, timeout: float = 10.0, step: float = 0.02) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(step)
    app.processEvents()
    return bool(condition())


class ProfileListPreferencesTests(unittest.TestCase):
    def test_missing_corrupt_and_unsupported_files_reset_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile_list.json"
            self.assertEqual(ProfileListPreferences.load(path).hidden, set())
            self.assertEqual(ProfileListPreferences.load(path).favorites, set())

            for raw in (
                "{nao e json",
                "[]",
                '"texto"',
                json.dumps({"schema_version": 999, "hidden": ["a.json"]}),
                json.dumps({"schema_version": 1, "hidden": "a.json"}),
            ):
                path.write_text(raw, encoding="utf-8")
                loaded = ProfileListPreferences.load(path)
                self.assertEqual(loaded.hidden, set(), raw)
                self.assertEqual(loaded.favorites, set(), raw)

            # UTF-8 inválido também volta ao padrão em vez de explodir.
            path.write_bytes(b"\xff\xfe\x00geral")
            loaded = ProfileListPreferences.load(path)
            self.assertEqual(loaded.hidden, set())
            self.assertEqual(loaded.favorites, set())

    def test_roundtrip_invariants_and_unknown_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "profile_list.json"
            prefs = ProfileListPreferences()
            prefs.set_favorite("fav.json", True)
            prefs.set_visible("oculto.json", False)
            prefs.set_favorite("oculto.json", True)  # favorito implica visível
            self.assertTrue(prefs.is_visible("oculto.json"))
            self.assertTrue(prefs.is_favorite("oculto.json"))
            prefs.set_visible("oculto.json", False)  # ocultar remove favorito
            self.assertTrue(prefs.is_hidden("oculto.json"))
            self.assertFalse(prefs.is_favorite("oculto.json"))
            # Chave desconhecida não é descartada nem mexe em arquivos.
            prefs.hidden.add("nao_existe.json")
            prefs.save(path)

            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], 1)
            self.assertEqual(payload["hidden"], ["nao_existe.json", "oculto.json"])
            self.assertEqual(payload["favorites"], ["fav.json"])
            self.assertFalse(path.with_suffix(".json.tmp").exists())

            loaded = ProfileListPreferences.load(path)
            self.assertEqual(loaded.hidden, prefs.hidden)
            self.assertEqual(loaded.favorites, prefs.favorites)
            self.assertTrue(loaded.is_visible("fav.json"))
            self.assertTrue(loaded.is_favorite("fav.json"))

            # Normalização na leitura: favorito em hidden é descartado.
            path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "hidden": ["a.json", "a.json", "", 123],
                        "favorites": ["b.json", "a.json"],
                    }
                ),
                encoding="utf-8",
            )
            loaded = ProfileListPreferences.load(path)
            self.assertEqual(loaded.hidden, {"a.json"})
            self.assertEqual(loaded.favorites, {"b.json"})

    def test_key_uses_filename_or_restored_name(self) -> None:
        self.assertEqual(profile_list_key("dir/meu_perfil.json", "Nome"), "meu_perfil.json")
        self.assertEqual(profile_list_key("", "  Perfil X  "), "restored:Perfil X")
        self.assertEqual(material_list_key(" AA_7050 "), "material:AA_7050")
        self.assertEqual(material_list_key(""), "")

    def test_default_hidden_material_visible_overrides_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile_list.json"
            key = material_list_key("AA_7050")
            prefs = ProfileListPreferences()
            # Material sem perfil é oculto por padrão.
            self.assertFalse(prefs.is_visible(key, default_hidden=True))
            self.assertTrue(prefs.is_visible("perfil.json"))
            prefs.set_visible(key, True, default_hidden=True)
            self.assertTrue(prefs.is_visible(key, default_hidden=True))
            self.assertIn(key, prefs.visible_overrides)
            self.assertNotIn(key, prefs.hidden)
            prefs.save(path)

            loaded = ProfileListPreferences.load(path)
            self.assertEqual(loaded.visible_overrides, {key})
            self.assertTrue(loaded.is_visible(key, default_hidden=True))
            # Favoritar também exibe; ocultar remove favorito e override.
            loaded.set_favorite(key, True, default_hidden=True)
            self.assertTrue(loaded.is_visible(key, default_hidden=True))
            self.assertEqual(loaded.visible_overrides, {key})
            loaded.set_visible(key, False, default_hidden=True)
            self.assertFalse(loaded.is_visible(key, default_hidden=True))
            self.assertFalse(loaded.is_favorite(key))
            self.assertEqual(loaded.visible_overrides, set())
            self.assertEqual(loaded.hidden, set())

            loaded.reset_defaults()
            self.assertEqual(loaded.visible_overrides, set())
            self.assertEqual(loaded.favorites, set())
            self.assertFalse(loaded.is_visible(key, default_hidden=True))


@unittest.skipUnless(_HAS_QT, "PySide6 não disponível neste ambiente")
class ProfileVisibilityUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtCore import QSettings

        cls._settings_dir = tempfile.TemporaryDirectory()
        cls._old_xdg_data_home = os.environ.get("XDG_DATA_HOME")
        os.environ["XDG_DATA_HOME"] = cls._settings_dir.name
        QSettings.setPath(
            QSettings.Format.NativeFormat,
            QSettings.Scope.UserScope,
            cls._settings_dir.name,
        )
        cls.app = QApplication.instance() or QApplication([])
        from forno_app.ui.main_window import MainWindow, data_dir

        cls.MainWindow = MainWindow
        cls.data_dir = staticmethod(data_dir)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._old_xdg_data_home is None:
            os.environ.pop("XDG_DATA_HOME", None)
        else:
            os.environ["XDG_DATA_HOME"] = cls._old_xdg_data_home
        cls._settings_dir.cleanup()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.prefs_path = self.data_dir() / "profile_list.json"
        if self.prefs_path.exists():
            self.prefs_path.unlink()
        self.catalog = default_catalog()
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

    def _combo_data_count(self, combo) -> int:
        return sum(1 for i in range(combo.count()) if combo.itemData(i) is not None)

    def _combo_index_for_file(self, filename: str) -> int:
        for i in range(self.window.profile_combo.count()):
            data = self.window.profile_combo.itemData(i)
            if isinstance(data, Path) and data.name == filename:
                return i
        return -1

    def test_manager_dialog_groups_filters_batches_and_has_no_delete(self) -> None:
        w = self.window
        dlg = w._create_profile_manager_dialog()
        # 88 perfis + 67 materiais do catálogo sem perfil.
        self.assertEqual(len(dlg._entries), 155)
        self.assertEqual(len(dlg.shown_keys()), 155)
        self.assertEqual(
            {e.family for e in dlg._entries},
            {"Ferrosos", "Não ferrosos", "Outros / não metais"},
        )
        # Perfis começam visíveis; materiais sem perfil ficam em Ocultos.
        self.assertEqual(dlg.preferences().hidden, set())
        self.assertEqual(dlg.preferences().favorites, set())
        self.assertEqual(dlg.preferences().visible_overrides, set())
        hidden_idx = dlg.filter_combo.findData("hidden")
        dlg.filter_combo.setCurrentIndex(hidden_idx)
        self.app.processEvents()
        hidden_shown = dlg.shown_keys()
        self.assertEqual(len(hidden_shown), 67)
        self.assertTrue(all(k.startswith("material:") for k in hidden_shown))
        self.assertIn("67 oculto(s)", dlg.summary_label.text())
        dlg.filter_combo.setCurrentIndex(dlg.filter_combo.findData("all"))
        self.app.processEvents()
        # Não existe botão de exclusão/remoção na janela de gerenciamento.
        labels = [b.text().lower() for b in dlg.findChildren(QPushButton)]
        self.assertTrue(labels)
        self.assertFalse(any("excluir" in t or "apagar" in t or "remover" in t for t in labels))

        key = "sae4140_tempera_oleo.json"
        item = dlg.item_for_key(key)
        self.assertIsNotNone(item)
        assert item is not None
        # Favoritar implica visível; ocultar remove o favorito.
        dlg.set_favorite(key, True)
        self.assertTrue(dlg.preferences().is_favorite(key))
        self.assertTrue(dlg.preferences().is_visible(key))
        dlg.set_visible(key, False)
        self.assertTrue(dlg.preferences().is_hidden(key))
        self.assertFalse(dlg.preferences().is_favorite(key))
        dlg.set_favorite(key, True)
        self.assertTrue(dlg.preferences().is_visible(key))
        self.assertTrue(dlg.preferences().is_favorite(key))

        # Mesmas invariantes ao interagir pelas caixas de seleção da árvore.
        from PySide6.QtCore import Qt

        item.setCheckState(0, Qt.CheckState.Unchecked)
        self.app.processEvents()
        self.assertTrue(dlg.preferences().is_hidden(key))
        self.assertFalse(dlg.preferences().is_favorite(key))
        self.assertEqual(item.checkState(3), Qt.CheckState.Unchecked)
        item.setCheckState(3, Qt.CheckState.Checked)
        self.app.processEvents()
        self.assertTrue(dlg.preferences().is_visible(key))
        self.assertTrue(dlg.preferences().is_favorite(key))
        self.assertEqual(item.checkState(0), Qt.CheckState.Checked)

        # Busca + filtro de favoritos restringem os itens exibidos.
        dlg.search_edit.setText("SAE 4140")
        self.app.processEvents()
        shown = dlg.shown_keys()
        self.assertGreater(len(shown), 0)
        self.assertLess(len(shown), 155)
        self.assertTrue(all("sae4140" in k for k in shown))
        fav_idx = dlg.filter_combo.findData("favorite")
        self.assertGreaterEqual(fav_idx, 0)
        dlg.filter_combo.setCurrentIndex(fav_idx)
        self.app.processEvents()
        self.assertEqual(dlg.shown_keys(), [key])

        # Lote atua apenas sobre o filtro atual.
        dlg.unmark_all_btn.click()
        self.app.processEvents()
        prefs = dlg.preferences()
        self.assertIn(key, prefs.hidden)
        self.assertEqual(len(prefs.hidden), 1)
        self.assertEqual(len(prefs.favorites), 0)

        dlg.filter_combo.setCurrentIndex(dlg.filter_combo.findData("all"))
        dlg.search_edit.setText("")
        self.app.processEvents()
        dlg.mark_all_btn.click()
        self.app.processEvents()
        self.assertEqual(dlg.preferences().hidden, set())
        # Marcar todos exibiu os 67 materiais sem perfil via override.
        self.assertEqual(len(dlg.preferences().visible_overrides), 67)

        dlg.set_visible("aa6061_envelhecimento_t6.json", False)
        dlg.set_favorite(key, True)
        dlg.reset_btn.click()
        self.app.processEvents()
        self.assertEqual(dlg.preferences().hidden, set())
        self.assertEqual(dlg.preferences().favorites, set())
        self.assertEqual(dlg.preferences().visible_overrides, set())

        # A cópia do diálogo não altera a janela principal antes de Aplicar.
        dlg.set_visible(key, False)
        self.assertEqual(w.profile_list_prefs.hidden, set())
        self.assertFalse(self.prefs_path.exists())

    def test_materials_without_profile_are_hidden_by_default_and_can_be_shown(self) -> None:
        w = self.window
        catalog = self.catalog
        no_profile = [
            m for m in catalog.materials if not catalog.entries_for(material_id=m.id)
        ]
        self.assertEqual(len(no_profile), 67)
        combo_items = {
            w.geom_material_combo.itemText(i) for i in range(w.geom_material_combo.count())
        }
        buttons = {b.text() for b in w._material_buttons}
        for material in no_profile:
            self.assertNotIn(material.id, combo_items)
            self.assertNotIn(material.id, buttons)
            self.assertFalse(w._material_entry_is_visible(material.id))
        # Materiais com perfil continuam disponíveis no combo/atalhos.
        self.assertIn("AA_6061", combo_items)
        self.assertIn("AA_6061", buttons)
        self.assertEqual(len(w._material_buttons), 42)

        dlg = w._create_profile_manager_dialog()
        hidden_idx = dlg.filter_combo.findData("hidden")
        dlg.filter_combo.setCurrentIndex(hidden_idx)
        self.app.processEvents()
        self.assertEqual(
            set(dlg.shown_keys()),
            {w._material_list_key(m.id) for m in no_profile},
        )
        self.assertIn("67 oculto(s)", dlg.summary_label.text())
        key = w._material_list_key("AA_7050")
        item = dlg.item_for_key(key)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.text(1), "AA 7050")
        self.assertIn("sem perfil", item.toolTip(0).lower())

        # Exibir pelo diálogo tira do filtro Ocultos e persiste no JSON.
        dlg.set_visible(key, True)
        self.assertNotIn(key, dlg.shown_keys())
        dlg.filter_combo.setCurrentIndex(dlg.filter_combo.findData("all"))
        self.app.processEvents()
        self.assertIn(key, dlg.shown_keys())
        w._apply_profile_manager_dialog(dlg)
        self.app.processEvents()
        self.assertTrue(w._material_entry_is_visible("AA_7050"))
        combo_items = {
            w.geom_material_combo.itemText(i) for i in range(w.geom_material_combo.count())
        }
        buttons = {b.text(): b for b in w._material_buttons}
        self.assertIn("AA_7050", combo_items)
        self.assertIn("AA_7050", buttons)
        self.assertIn("Sem perfil cadastrado", buttons["AA_7050"].toolTip())
        self.assertEqual(len(w._material_buttons), 43)
        payload = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["visible_overrides"], [key])
        self.assertEqual(payload["hidden"], [])

        # Ocultar de novo remove do combo/atalhos e do override.
        dlg2 = w._create_profile_manager_dialog()
        dlg2.set_visible(key, False)
        w._apply_profile_manager_dialog(dlg2)
        self.app.processEvents()
        self.assertFalse(w._material_entry_is_visible("AA_7050"))
        buttons = {b.text() for b in w._material_buttons}
        self.assertNotIn("AA_7050", buttons)
        self.assertEqual(len(w._material_buttons), 42)
        payload = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["visible_overrides"], [])

    def test_visibility_and_favorites_in_main_combo_and_persistence(self) -> None:
        w = self.window
        key_hidden = "sae4140_tempera_oleo_eixo_escalonado.json"
        key_fav = "aa6061_envelhecimento_t6.json"
        self.assertEqual(self._combo_data_count(w.profile_combo), 88)

        # Seleciona o perfil que será ocultado para verificar o fallback.
        hidden_idx = self._combo_index_for_file(key_hidden)
        self.assertGreaterEqual(hidden_idx, 0)
        w.profile_combo.setCurrentIndex(hidden_idx)
        self.app.processEvents()
        hidden_name = w.current_profile().name
        self.assertIn("eixo", hidden_name)

        files_before = {p.name: p.read_bytes() for p in Path(w.profiles_dir).glob("*.json")}

        dlg = w._create_profile_manager_dialog()
        dlg.set_favorite(key_fav, True)
        dlg.set_visible(key_hidden, False)
        w._apply_profile_manager_dialog(dlg)
        self.app.processEvents()

        # Preferências persistidas fora do repositório e arquivos intactos.
        self.assertTrue(self.prefs_path.is_file())
        payload = json.loads(self.prefs_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["hidden"], [key_hidden])
        self.assertEqual(payload["favorites"], [key_fav])
        files_after = {p.name: p.read_bytes() for p in Path(w.profiles_dir).glob("*.json")}
        self.assertEqual(files_after, files_before)

        # Recarregar preferências do disco mantém o estado.
        loaded = ProfileListPreferences.load(self.prefs_path)
        self.assertTrue(loaded.is_hidden(key_hidden))
        self.assertTrue(loaded.is_favorite(key_fav))

        # Combo principal: oculto fora, favorito na seção "★ Favoritos" no topo.
        self.assertEqual(self._combo_data_count(w.profile_combo), 87)
        self.assertEqual(self._combo_index_for_file(key_hidden), -1)
        texts = [w.profile_combo.itemText(i) for i in range(w.profile_combo.count())]
        self.assertNotIn(hidden_name, "\n".join(texts))
        fav_header = next(
            (i for i, t in enumerate(texts) if "★ Favoritos" in t),
            -1,
        )
        self.assertEqual(fav_header, 0)
        fav_idx = self._combo_index_for_file(key_fav)
        self.assertGreater(fav_idx, fav_header)
        regular_header = next(
            (i for i, t in enumerate(texts) if "Demais perfis" in t),
            -1,
        )
        self.assertGreater(regular_header, fav_idx)
        model = w.profile_combo.model()
        header_item = model.item(fav_header)
        self.assertIsNotNone(header_item)
        self.assertFalse(header_item.isEnabled())

        # Perfil atual oculto não permanece selecionado: cai no primeiro visível.
        current = w.current_profile()
        self.assertIsNotNone(current)
        self.assertNotEqual(current.name, hidden_name)
        self.assertIn("AA 6061", current.name)

        # Aviso de perfis ocultos com contagem.
        self.assertFalse(w.profile_hidden_label.isHidden())
        self.assertIn("1 perfil", w.profile_hidden_label.text())
        self.assertIn("Gerenciar perfis", w.profile_hidden_label.text())
        self.assertIn("87 de 88", w.profile_visibility_label.text())
        self.assertIn("1 oculto", w.profile_visibility_label.text())
        # Seletor guiado ainda vê o perfil favorito normalmente.
        self.assertIn("★ Favoritos", "\n".join(texts))

    def test_guided_and_tree_prune_hidden_profiles(self) -> None:
        w = self.window
        g = w.guided_profile_selector
        tree = w.catalog_tree
        hidden_key = "sae4140_nitretacao_gas.json"
        self.assertEqual(len(tree._leaf_items), 88)
        self.assertEqual(len(tree.tree.topLevelItemCount() and [
            tree.tree.topLevelItem(i) for i in range(tree.tree.topLevelItemCount())
        ]), 8)
        self.assertGreaterEqual(g.purpose_combo.findData("endurecimento_superficial"), 0)

        dlg = w._create_profile_manager_dialog()
        dlg.set_visible(hidden_key, False)
        w._apply_profile_manager_dialog(dlg)
        self.app.processEvents()

        # Seleção guiada: etapa sem nenhum perfil visível some e contagens caem.
        self.assertEqual(g.purpose_combo.findData("endurecimento_superficial"), -1)
        self.assertEqual(g.purpose_combo.count(), 9)
        purposes = [g.purpose_combo.itemData(i) for i in range(g.purpose_combo.count())]
        self.assertNotIn("endurecimento_superficial", purposes)
        self.assertEqual(self._combo_data_count(w.profile_combo), 87)

        # Árvore: perfil oculto não existe, ramo vazio é podado, contagem/status.
        self.assertEqual(len(tree._leaf_items), 87)
        self.assertEqual(tree.visible_leaf_count(), 87)
        self.assertNotIn(hidden_key, tree._leaf_items)
        self.assertEqual(tree.tree.topLevelItemCount(), 7)
        self.assertIn("87 perfil(is)", tree.status_label.text())
        self.assertIn("1 oculto", tree.status_label.text())
        # Busca não encontra perfil oculto.
        tree.search_edit.setText("Nitretação")
        self.app.processEvents()
        self.assertEqual(tree.visible_leaf_count(), 0)
        self.assertIn("Nenhum perfil", tree.status_label.text())
        tree.search_edit.setText("")
        self.app.processEvents()
        self.assertEqual(tree.visible_leaf_count(), 87)

        # Perfil oculto não pode ser ativado por sinais antigos da árvore/atalhos.
        self.assertFalse(w._activate_catalog_profile(hidden_key, "SAE 4140 — Nitretação a gás"))
        self.assertIn("oculto", w.statusBar().currentMessage().lower())

    def test_all_hidden_empty_state_with_manage_buttons_and_restore(self) -> None:
        w = self.window
        dlg = w._create_profile_manager_dialog()
        dlg.unmark_all_btn.click()
        self.app.processEvents()
        self.assertEqual(len(dlg.preferences().hidden), 88)
        w._apply_profile_manager_dialog(dlg)
        self.app.processEvents()

        # Combo: aviso explícito, sem perfil atual.
        combo_texts = [w.profile_combo.itemText(i) for i in range(w.profile_combo.count())]
        self.assertTrue(any("Nenhum perfil visível" in t for t in combo_texts))
        self.assertIsNone(w.current_profile())
        self.assertEqual(self._combo_data_count(w.profile_combo), 0)
        self.assertIn("0 de 88", w.profile_visibility_label.text())

        # Seletor guiado vazio e botão Gerenciar perfis… visível.
        g = w.guided_profile_selector
        self.assertEqual(g.purpose_combo.count(), 0)
        self.assertEqual(g.material_combo.count(), 0)
        self.assertEqual(g.profile_combo.count(), 0)
        self.assertFalse(g.apply_btn.isEnabled())
        self.assertFalse(g.manage_btn.isHidden())
        self.assertIn("Gerenciar perfis", g.manage_btn.text())
        self.assertIn("Nenhum perfil visível", g.info_label.text())

        # Árvore vazia + botão Gerenciar perfis… + mensagem.
        tree = w.catalog_tree
        self.assertEqual(len(tree._leaf_items), 0)
        self.assertEqual(tree.visible_leaf_count(), 0)
        self.assertEqual(tree.tree.topLevelItemCount(), 0)
        self.assertFalse(tree.manage_btn.isHidden())
        self.assertIn("Gerenciar perfis", tree.manage_btn.text())
        self.assertIn("Nenhum perfil visível", tree.status_label.text())
        # Nada foi apagado.
        self.assertEqual(len(list(Path(w.profiles_dir).glob("*.json"))), 88)

        # Restaurar padrão traz os 88 perfis de volta aos três lugares.
        dlg2 = w._create_profile_manager_dialog()
        dlg2.reset_btn.click()
        w._apply_profile_manager_dialog(dlg2)
        self.app.processEvents()
        self.assertEqual(self._combo_data_count(w.profile_combo), 88)
        self.assertEqual(g.purpose_combo.count(), 10)
        self.assertEqual(len(tree._leaf_items), 88)
        self.assertTrue(g.manage_btn.isHidden())
        self.assertTrue(tree.manage_btn.isHidden())
        self.assertIsNotNone(w.current_profile())

    def test_manager_unavailable_during_active_cycle(self) -> None:
        w = self.window
        w._current_state = "RAMP"
        w._refresh_controls()
        self.app.processEvents()
        self.assertFalse(w.profile_manage_btn.isEnabled())
        self.assertFalse(w.profile_manage_overview_btn.isEnabled())
        self.assertFalse(w.profile_new_material_btn.isEnabled())
        self.assertFalse(w.guided_profile_selector.manage_btn.isEnabled())
        self.assertFalse(w.catalog_tree.manage_btn.isEnabled())
        calls: list[bool] = []
        original = w._create_profile_manager_dialog
        w._create_profile_manager_dialog = lambda: calls.append(True)  # type: ignore[method-assign]
        try:
            w._open_profile_manager()
        finally:
            w._create_profile_manager_dialog = original  # type: ignore[method-assign]
        self.assertEqual(calls, [])
        self.assertIn("ocioso", w.statusBar().currentMessage().lower())

        w._current_state = "IDLE"
        w._refresh_controls()
        self.app.processEvents()
        self.assertTrue(w.profile_manage_btn.isEnabled())
        self.assertTrue(w.profile_manage_overview_btn.isEnabled())
        self.assertTrue(w.profile_new_material_btn.isEnabled())
        self.assertTrue(w.guided_profile_selector.manage_btn.isEnabled())
        self.assertTrue(w.catalog_tree.manage_btn.isEnabled())

    def test_editor_material_catalog_metadata_blank_new_and_glass(self) -> None:
        w = self.window
        e = w.editor
        catalog = self.catalog

        # 109 materiais selecionáveis agrupados por família/aplicação.
        selectable = [
            e.material_combo.itemData(i)
            for i in range(e.material_combo.count())
            if e.material_combo.itemData(i) is not None
        ]
        self.assertEqual(len(selectable), 109)
        self.assertEqual(set(selectable), {m.id for m in catalog.materials})
        texts = [e.material_combo.itemText(i) for i in range(e.material_combo.count())]
        self.assertIn("— Ferrosos —", texts)
        self.assertIn("— Não ferrosos —", texts)
        self.assertIn("— Outros / não metais —", texts)
        self.assertTrue(any(t.strip() == "Aços carbono e liga" and t.startswith("   ") for t in texts))
        self.assertTrue(any(t.strip() == "Aeronáutica (alumínio)" and t.startswith("   ") for t in texts))

        # Material padrão com perfil existente: metadados, proveniência e carregar.
        self.assertEqual(e.material_edit.text(), "SAE 4140")
        meta = e.material_meta_label.text()
        self.assertIn("Família: Ferrosos", meta)
        self.assertIn("Densidade nominal: 7850 kg/m³", meta)
        self.assertIn("Proveniência:", meta)
        self.assertIn("Faixa típica: 20–1200 °C", meta)
        self.assertIn("indicativo", meta)
        self.assertTrue(e.material_warnings_label.text().startswith("⚠"))
        target_existing = "sae4140_tempera_oleo.json"
        idx = e.existing_profile_combo.findData(target_existing)
        self.assertGreaterEqual(idx, 0)
        self.assertTrue(e.load_existing_btn.isEnabled())
        self.assertFalse(e.create_new_btn.isHidden())
        e.existing_profile_combo.setCurrentIndex(idx)
        e.load_existing_btn.click()
        self.app.processEvents()
        self.assertEqual(e.name_edit.text(), "SAE 4140 — Têmpera (óleo)")
        self.assertGreater(e.table.rowCount(), 0)

        # Material sem perfil: identidade + metadados, sem valores inventados.
        used_ids = {entry.material_id for entry in catalog.entries}
        alloy_without_profile = next(
            m
            for m in catalog.materials
            if m.material_family != "nonmetal" and m.id not in used_ids
        )
        idx = e.material_combo.findData(alloy_without_profile.id)
        self.assertGreaterEqual(idx, 0)
        e.material_combo.setCurrentIndex(idx)
        self.app.processEvents()
        self.assertEqual(e.material_edit.text(), alloy_without_profile.canonical_name)
        meta = e.material_meta_label.text()
        self.assertIn(alloy_without_profile.material_family_label_pt, meta)
        self.assertIn(f"{alloy_without_profile.nominal_density_kg_m3:g} kg/m³", meta)
        self.assertIn(
            f"{alloy_without_profile.temp_min_c:g}–{alloy_without_profile.temp_max_c:g} °C",
            meta,
        )
        self.assertIn("indicativo", meta)
        self.assertIn("Fonte:", meta)
        self.assertFalse(e.load_existing_btn.isEnabled())
        self.assertIn("sem perfil existente", e.existing_profile_combo.currentText())

        e.create_new_btn.click()
        self.app.processEvents()
        self.assertEqual(e.table.rowCount(), 0)
        self.assertEqual(e.name_edit.text(), "")
        self.assertEqual(e.material_edit.text(), alloy_without_profile.canonical_name)
        self.assertEqual(e.max_temp_spin.value(), e.max_temp_spin.minimum())
        self.assertEqual(e.max_temp_spin.text(), "—")
        self.assertTrue(e._update_validation_label())
        # Linha adicionada em perfil novo nasce sem temperaturas/taxas/patamares.
        e._on_add()
        self.app.processEvents()
        self.assertEqual(e.table.rowCount(), 1)
        for col in (1, 2, 3):
            self.assertEqual(e.table.item(0, col).text(), "")

        # Salvar em branco/inválido apenas avisa; não grava arquivo.
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp_store:
            from forno_app.storage.profile_store import ProfileStore

            store = ProfileStore(tmp_store)
            e.store = store
            with mock.patch(
                "forno_app.ui.profile_editor.QMessageBox.warning",
                return_value=None,
            ) as warn:
                e._on_save()
            self.assertTrue(warn.called)
            self.assertEqual(list(Path(tmp_store).glob("*.json")), [])
            self.assertIsNone(e.last_saved_path)

        # Vidro/não metálico: sem perfil no catálogo e aviso explícito.
        glass = next(m for m in catalog.materials if m.material_family == "nonmetal")
        idx = e.material_combo.findData(glass.id)
        self.assertGreaterEqual(idx, 0)
        e.material_combo.setCurrentIndex(idx)
        self.app.processEvents()
        self.assertEqual(e.material_edit.text(), glass.canonical_name)
        self.assertFalse(e.load_existing_btn.isEnabled())
        warnings = e.material_warnings_label.text()
        self.assertIn("não metálico/vidro", warnings.lower())
        self.assertIn("não são sugeridos", warnings.lower())
        self.assertIn(glass.material_family_label_pt, e.material_meta_label.text())
        e.create_new_btn.click()
        self.app.processEvents()
        self.assertEqual(e.table.rowCount(), 0)
        self.assertEqual(e.material_edit.text(), glass.canonical_name)
        self.assertEqual(e.max_temp_spin.text(), "—")
        self.assertEqual(e.name_edit.text(), "")

    def test_editor_save_new_profile_visible_without_favorite_and_catalog_intact(self) -> None:
        from forno_app.storage.profile_store import ProfileStore

        w = self.window
        e = w.editor
        catalog_before = DEFAULT_CATALOG_PATH.read_bytes()
        repo_profiles_before = {
            p.name: p.read_bytes() for p in Path(w.profiles_dir).glob("*.json")
        }

        tmp_profiles = Path(self.tmp.name) / "profiles"
        store = ProfileStore(tmp_profiles)
        w.profile_store = store
        e.store = store

        template = Profile.from_json(
            (Path(w.profiles_dir) / "sae4140_tempera_oleo.json").read_text(encoding="utf-8")
        )
        data = template.to_dict()
        data["name"] = "Perfil local visivel"
        new_profile = Profile.from_dict(data)
        expected_filename = "perfil_local_visivel.json"
        key = profile_list_key(expected_filename)
        # Simula resíduo de ocultação/favorito para provar que o salvamento normaliza.
        w.profile_list_prefs.hidden.add(key)
        w.profile_list_prefs.favorites.add(key)

        e.load_profile(new_profile)
        e._on_save()
        self.app.processEvents()

        self.assertTrue((tmp_profiles / expected_filename).is_file())
        self.assertTrue(w.profile_list_prefs.is_visible(key))
        self.assertFalse(w.profile_list_prefs.is_favorite(key))
        self.assertNotIn(key, w.profile_list_prefs.hidden)
        self.assertNotIn(key, w.profile_list_prefs.favorites)
        if self.prefs_path.exists():
            payload = json.loads(self.prefs_path.read_text(encoding="utf-8"))
            self.assertNotIn(key, payload.get("hidden", []))
            self.assertNotIn(key, payload.get("favorites", []))
        current = w.current_profile()
        self.assertIsNotNone(current)
        self.assertEqual(current.name, "Perfil local visivel")
        self.assertIn("Perfil local visivel", w.profile_combo.currentText())
        self.assertEqual(self._combo_data_count(w.profile_combo), 1)

        # Catálogo aberto e arquivos versionados do repositório permanecem intactos.
        self.assertEqual(DEFAULT_CATALOG_PATH.read_bytes(), catalog_before)
        self.assertEqual(
            {p.name: p.read_bytes() for p in Path(w.profiles_dir).glob("*.json")},
            repo_profiles_before,
        )


if __name__ == "__main__":
    unittest.main()
