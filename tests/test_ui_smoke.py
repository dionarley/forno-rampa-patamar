"""Teste de fumaça da UI (PySide6) em modo offscreen.

Roda somente se PySide6 puder ser importado (ex.: `uv run pytest` ou
`.venv/bin/python -m unittest`). Usa o backend simulado com tempo acelerado
para percorrer um perfil curto completo, uma falha de termopar e o override
manual sem hardware nem display.
"""

from __future__ import annotations

import csv
import glob
import math
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication

    _HAS_QT = True
except Exception:  # pragma: no cover - depende do ambiente (libGL, display...)
    QApplication = None  # type: ignore[assignment]
    _HAS_QT = False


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
class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtCore import QSettings

        # Não grava as preferências de layout no config do usuário.
        cls._settings_dir = tempfile.TemporaryDirectory()
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, cls._settings_dir.name)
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
        self.assertTrue(_wait(self.app, lambda: self.window.log_path_label.text().startswith(self.tmp.name), 5.0))

    def tearDown(self) -> None:
        self.window._confirm = lambda *a, **k: True
        self.window.close()
        self.app.processEvents()
        self.window.worker.wait(4000)
        self.tmp.cleanup()

    def test_layout_responsive_and_icon(self) -> None:
        w = self.window
        # A janela deve caber em tiles estreitos (ex.: Umbriel em mosaico).
        self.assertLessEqual(w.minimumSizeHint().width(), 900)
        w.resize(760, 520)
        self.app.processEvents()
        self.assertEqual((w.width(), w.height()), (760, 520))
        self.assertFalse(w.windowIcon().isNull())

    def _short_profile(self):  # type: ignore[no-untyped-def]
        from forno_app.core.profile import Profile, Segment

        return Profile(
            name="Teste curto UI",
            max_temp_c=120.0,
            segments=[
                Segment(
                    name="Curto",
                    target_c=30.0,
                    ramp_rate_c_h=3600.0,
                    soak_min=0.1,
                    controlled_cooling=True,
                    cooling_rate_c_h=6000.0,
                    cooling_end_c=26.0,
                )
            ],
        )

    def test_connect_run_done_fault_reset_and_manual_override(self) -> None:
        w = self.window
        w.connect_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._connected, 5.0), w.conn_status_label.text())

        w.profile_combo.addItem("Teste curto UI", self._short_profile())
        w.profile_combo.setCurrentIndex(w.profile_combo.count() - 1)
        w.start_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._current_state in ("RAMP", "SOAK"), 5.0), w._current_state)
        self.assertTrue(_wait(self.app, lambda: w._current_state == "DONE", 25.0), w._current_state)
        self.assertGreater(len(w.plot._pv), 1)
        self.assertEqual(w._last_sample.duty_pct, 0.0)

        logs = sorted(glob.glob(str(Path(self.tmp.name) / "logs" / "forno_*.csv")))
        self.assertEqual(len(logs), 1)
        # O CsvLogger faz flush a cada ~1 s; aguarda a linha DONE chegar ao disco.
        self.assertTrue(
            _wait(self.app, lambda: ",DONE," in Path(logs[0]).read_text(encoding="utf-8"), 3.0),
            "linha DONE não foi gravada no CSV",
        )
        with open(logs[0], newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(
            rows[0],
            ["timestamp_iso", "elapsed_s", "state", "seg_idx", "sp_c", "pv_c", "duty_pct", "fault_code"],
        )
        self.assertGreater(len(rows), 2)
        self.assertIn("DONE", {row[2] for row in rows[1:]})

        # Metadados laterais do ciclo (mantendo as 8 colunas do CSV).
        meta_path = Path(logs[0]).with_suffix(".meta.json")
        self.assertTrue(
            _wait(self.app, lambda: meta_path.is_file() and meta_path.stat().st_size > 0, 3.0),
            "arquivo lateral de metadados não foi gravado",
        )
        import json

        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(meta["csv_file"], Path(logs[0]).name)
        self.assertGreaterEqual(len(meta["cycles"]), 1)
        self.assertIn("effective_config", meta["cycles"][0])
        self.assertIn("scaling", meta["cycles"][0])

        # Novo perfil + falha de termopar aberto injetada no simulador.
        w.start_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._current_state in ("RAMP", "SOAK"), 5.0), w._current_state)
        w.worker._backend.furnace.sensor_fault = "open"
        self.assertTrue(_wait(self.app, lambda: w._current_state == "FAULT", 5.0), w._current_state)
        self.app.processEvents()
        self.assertEqual(w._last_sample.fault_code, "SENSOR_OPEN")
        self.assertEqual(w._last_sample.duty_pct, 0.0)
        self.assertTrue(w.fault_banner.isVisible())
        self.assertTrue(w.reset_btn.isEnabled())
        self.assertFalse(w.start_btn.isEnabled())

        w.worker._backend.furnace.sensor_fault = None
        w.reset_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._current_state == "IDLE", 5.0), w._current_state)
        self.assertFalse(w.fault_banner.isVisible())

        # Override manual somente em IDLE.
        w.manual_check.setChecked(True)
        self.assertTrue(_wait(self.app, lambda: w.manual_check.isChecked(), 2.0))
        w.manual_spin.setValue(40.0)
        self.assertTrue(
            _wait(self.app, lambda: w._last_sample is not None and abs(w._last_sample.duty_pct - 40.0) < 0.01, 5.0)
        )
        w.manual_check.setChecked(False)
        self.assertTrue(_wait(self.app, lambda: w._last_sample is not None and w._last_sample.duty_pct == 0.0, 5.0))

    def test_geometry_panel_preview_and_scaled_editor_roundtrip(self) -> None:
        from forno_app.core.profile import Profile

        w = self.window
        path = Path(__file__).resolve().parents[1] / "profiles" / "sae4140_tempera_oleo_eixo_escalonado.json"
        profile = Profile.from_json(path.read_text(encoding="utf-8"))

        # Editor preserva workpiece/scaling_policy/gain_profiles e campos por segmento.
        w.editor.load_profile(profile)
        self.assertEqual(w.editor._update_validation_label(), [])
        rebuilt = w.editor.build_profile(validate=True)
        self.assertEqual(rebuilt.to_dict(), profile.to_dict())
        self.assertTrue(rebuilt.scaling_policy.enabled)
        self.assertEqual(len(rebuilt.gain_profiles), len(profile.gain_profiles))

        # Seleciona o perfil escalonado no combo e confere o painel de geometria/prévia.
        index = -1
        for i in range(w.profile_combo.count()):
            if "escalonado" in w.profile_combo.itemText(i).lower():
                index = i
                break
        self.assertGreaterEqual(index, 0)
        w.profile_combo.setCurrentIndex(index)
        self.app.processEvents()
        self.assertTrue(w.geom_scale_check.isChecked())
        info = w.geom_info_label.text()
        self.assertIn("4.624", info)
        self.assertIn("0.984", info)
        preview = w.geom_preview_label.text()
        self.assertIn("AJUSTADO", preview)
        self.assertIn("→", preview)  # diff valor_base → valor_ajustado
        self.assertIn("Tempo total estimado", preview)
        self.assertIn("Eixo médio", preview)
        self.assertIn("óleo aquecido", preview)

        configured, result = w._configured_profile_and_preview(profile)
        self.assertEqual(result.adjusted_segments, [0, 1])
        self.assertEqual(configured.segments[0].ramp_rate_c_h, 150.0)  # base intacto; engine escala
        self.assertTrue(configured.scaling_policy.enabled)

        # Desligar o escalonamento na UI volta aos valores-base e remove os ajustes.
        w.geom_scale_check.setChecked(False)
        self.app.processEvents()
        self.assertIn("Escalonamento desligado", w.geom_preview_label.text())
        _, result_off = w._configured_profile_and_preview(profile)
        self.assertEqual(result_off.adjusted_segments, [])
        w.geom_scale_check.setChecked(True)
        self.app.processEvents()

    def test_cad_import_panel_async_2d_and_override_indicator(self) -> None:
        import json

        from forno_app.io.cad_loader import file_sha256

        w = self.window
        tmp = Path(self.tmp.name)

        # --- STL fechado (cubo 10×20×30 mm) via worker assíncrono ---------------
        import trimesh

        stl_path = tmp / "cubo.stl"
        trimesh.creation.box(extents=(10.0, 20.0, 30.0)).export(str(stl_path))
        w._start_cad_load(stl_path, unit="mm", new_import=True)
        self.assertTrue(w._cad_loading)
        self.assertFalse(w.geom_cad_import_btn.isEnabled())
        self.assertTrue(
            _wait(self.app, lambda: (not w._cad_loading) and w._cad_spec_template is not None, 8.0),
            w.geom_cad_summary_label.text(),
        )
        self.assertEqual(w.geom_type_combo.currentData(), "custom")
        self.assertFalse(w.geom_volume_spin.isEnabled())   # volume vem do CAD
        self.assertFalse(w.geom_cad_ext_spin.isEnabled())  # 3D não usa extrusão
        self.assertFalse(w.geom_cad_body_combo.isVisible())  # não é STEP multi-corpo
        origin = w.geom_cad_origin_label.text()
        self.assertIn("calculado via CAD", origin)
        self.assertIn("STL", origin)
        summary = w.geom_cad_summary_label.text()
        for token in ("bbox", "volume", "área superficial", "S/V", "massa", "seção crítica"):
            self.assertIn(token, summary)
        self.assertIn(file_sha256(stl_path)[:12], w.geom_cad_file_label.text())
        preview = w.geom_cad_preview.preview()
        self.assertIsNotNone(preview)
        self.assertGreaterEqual(len(preview.loops), 1)

        spec = w._panel_workpiece()
        self.assertEqual(spec.source_type, "stl")
        self.assertAlmostEqual(spec.volume_cm3, 6.0, places=4)
        self.assertAlmostEqual(spec.massa_efetiva_kg, 0.0471, places=4)
        self.assertAlmostEqual(spec.bbox_mm[2], 30.0, places=4)

        # Override manual da seção alterna o indicador visual.
        w.geom_thick_spin.setValue(8.0)
        self.app.processEvents()
        self.assertIn("override manual", w.geom_cad_origin_label.text())
        self.assertAlmostEqual(w._panel_workpiece().secao_critica_mm, 8.0)
        w.geom_thick_spin.setValue(0.0)
        self.app.processEvents()
        self.assertIn("calculado via CAD", w.geom_cad_origin_label.text())
        self.assertAlmostEqual(
            w._panel_workpiece().secao_critica_mm, 2.0 * 6000.0 / 2200.0, places=4
        )

        # --- DXF 2D em anel: aguarda extrusão, habilita campo 2D ----------------
        import ezdxf

        dxf_path = tmp / "anel.dxf"
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        msp.add_circle((0.0, 0.0), 20.0)
        msp.add_circle((0.0, 0.0), 10.0)
        doc.saveas(str(dxf_path))
        w._start_cad_load(dxf_path, unit="mm", new_import=True)
        self.assertTrue(
            _wait(
                self.app,
                lambda: (not w._cad_loading) and w._cad_pending_inspection is not None,
                8.0,
            ),
            w.geom_cad_summary_label.text(),
        )
        self.assertTrue(w.geom_cad_ext_spin.isEnabled())
        self.assertIn("aguardando extrusão", w.geom_cad_origin_label.text().lower())
        self.assertEqual(len(w.geom_cad_preview.preview().loops), 2)
        self.assertIn("área líquida", w.geom_cad_summary_label.text())

        # Informar extrusão calcula volume/área/massa/seção a partir da inspeção 2D.
        w.geom_cad_ext_spin.setValue(5.0)
        self.app.processEvents()
        self.assertIsNone(w._cad_pending_inspection)
        spec2d = w._panel_workpiece()
        self.assertEqual(spec2d.source_type, "dxf")
        self.assertEqual(spec2d.extrusao_mm, 5.0)
        self.assertAlmostEqual(spec2d.volume_mm3, math.pi * 300.0 * 5.0, delta=25.0)
        self.assertEqual(spec2d.bbox_mm, (40.0, 40.0, 5.0))
        self.assertIn("calculado via CAD (DXF)", w.geom_cad_origin_label.text())
        self.assertIn("S/V", w.geom_cad_summary_label.text())
        self.assertIn("seção crítica", w.geom_cad_summary_label.text())

        # Voltar a extrusão a 0 retorna ao estado pendente (sem volume inventado).
        w.geom_cad_ext_spin.setValue(0.0)
        self.app.processEvents()
        self.assertIsNotNone(w._cad_pending_inspection)
        self.assertIn("aguardando extrusão", w.geom_cad_origin_label.text().lower())
        w.geom_cad_ext_spin.setValue(5.0)
        self.app.processEvents()
        self.assertIsNone(w._cad_pending_inspection)

        # Trocar unidade (in) relê o DXF em segundo plano e recalcula a peça.
        prev_volume = w._panel_workpiece().volume_mm3
        w.geom_cad_unit_combo.setCurrentIndex(w.geom_cad_unit_combo.findData("in"))
        self.assertTrue(
            _wait(
                self.app,
                lambda: (not w._cad_loading)
                and w._cad_inspection is not None
                and w._cad_inspection.unit == "in",
                8.0,
            )
        )
        spec_in = w._panel_workpiece()
        self.assertEqual(spec_in.unidade_entrada, "in")
        self.assertAlmostEqual(spec_in.volume_mm3 / prev_volume, 25.4 ** 2, places=3)
        self.assertIn("unidade in", w.geom_cad_file_label.text())

        # O perfil configurado carrega o workpiece CAD com metadados persistíveis.
        w.geom_scale_check.setChecked(True)
        self.app.processEvents()
        configured, _ = w._configured_profile_and_preview(w.current_profile())
        self.assertEqual(configured.workpiece.source_type, "dxf")
        payload = json.loads(json.dumps(configured.workpiece.to_dict()))
        self.assertEqual(payload["hash_sha256"], file_sha256(dxf_path))
        self.assertEqual(payload["unidade_entrada"], "in")
        self.assertEqual(payload["extrusao_mm"], 5.0)

    def test_profile_editor_loads_and_validates_saved_profile(self) -> None:
        from forno_app.core.profile import Profile

        w = self.window
        path = sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.json"))[0]
        profile = Profile.from_json(path.read_text(encoding="utf-8"))
        w.editor.load_profile(profile)
        self.assertEqual(w.editor._update_validation_label(), [])
        self.assertEqual(w.editor.table.rowCount(), len(profile.segments))
        rebuilt = w.editor.build_profile(validate=True)
        self.assertEqual(rebuilt.to_dict(), profile.to_dict())
        # Troca de unidade °C/h -> °C/min converte as taxas.
        w.editor.unit_combo.setCurrentIndex(1)
        rebuilt_min = w.editor.build_profile(validate=True)
        for a, b in zip(profile.segments, rebuilt_min.segments):
            # A tabela exibe °C/min com 3 casas; erro de arredondamento < 0,05 °C/h.
            self.assertAlmostEqual(b.ramp_rate_c_h, a.ramp_rate_c_h, delta=0.05)


if __name__ == "__main__":
    unittest.main()
