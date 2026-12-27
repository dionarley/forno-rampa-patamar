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
        prefs_path = self.data_dir() / "profile_list.json"
        if prefs_path.exists():
            prefs_path.unlink()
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

    def test_hardware_selector_profiles_test_comm_and_limitations(self) -> None:
        w = self.window
        # Padrão: simulação com forno virtual selecionado.
        self.assertEqual(w.hardware_family_combo.currentData(), "simulation")
        self.assertEqual(w.hardware_profile_combo.currentData(), "simulated_furnace")
        self.assertTrue(w.test_comm_btn.isEnabled())
        self.assertTrue(w.port_edit.isEnabled() is False)
        self.assertTrue(w.host_edit.isEnabled() is False)
        self.assertIn("Modelo térmico offline", w.hardware_info_label.text())

        # Testar comunicação lê PV/ID/versão sem conectar o ciclo.
        w.test_comm_btn.click()
        self.app.processEvents()
        status = w.conn_status_label.text()
        self.assertIn("OK", status)
        self.assertIn("PV", status)
        self.assertIn("simulated-furnace", status)
        self.assertIn("sim-1.0", status)
        self.assertFalse(w._connected)

        # Família MCU: modelo, porta, baud/paridade e limitações do perfil.
        idx = w.hardware_family_combo.findData("mcu")
        self.assertGreaterEqual(idx, 0)
        w.hardware_family_combo.setCurrentIndex(idx)
        self.app.processEvents()
        self.assertEqual(w.hardware_profile_combo.currentData(), "esp32")
        self.assertEqual(w.port_edit.text(), "/dev/ttyACM0")
        self.assertEqual(w.baud_combo.currentData(), 115200)
        self.assertTrue(w.port_edit.isEnabled())
        self.assertTrue(w.baud_combo.isEnabled())
        self.assertTrue(w.parity_combo.isEnabled())
        self.assertFalse(w.host_edit.isEnabled())
        self.assertFalse(w.time_scale_combo.isEnabled())
        info = w.hardware_info_label.text()
        self.assertIn("4", info)
        self.assertIn("watchdog local 2 s", info)
        self.assertIn("MAX31855", info)

        i_avr = w.hardware_profile_combo.findData("avr_atmega328p")
        self.assertGreaterEqual(i_avr, 0)
        w.hardware_profile_combo.setCurrentIndex(i_avr)
        self.app.processEvents()
        self.assertEqual(w.baud_combo.currentData(), 9600)
        self.assertEqual(w.parity_combo.currentData(), "N")
        avr_info = w.hardware_info_label.text()
        self.assertIn("96", avr_info)
        self.assertIn("1", avr_info)  # 1 canal
        self.assertIn("RAM", avr_info)

        # Família controladora PID: perfil genérico Modbus por padrão.
        idx = w.hardware_family_combo.findData("pid_controller")
        self.assertGreaterEqual(idx, 0)
        w.hardware_family_combo.setCurrentIndex(idx)
        self.app.processEvents()
        self.assertEqual(w.hardware_profile_combo.currentData(), "modbus_generic")
        self.assertEqual(w.hardware_role_combo.currentData(), "FULL_LOOP")
        pid_info = w.hardware_info_label.text()
        self.assertIn("EEPROM", pid_info)
        self.assertIn("FULL_LOOP", pid_info)
        self.assertTrue(w.port_edit.isEnabled())
        self.assertTrue(w.slave_spin.isEnabled())

        # Watlow (Modbus-TCP): campos de host/porta TCP habilitados.
        i_watlow = w.hardware_profile_combo.findData("watlow_ezzone_pm")
        self.assertGreaterEqual(i_watlow, 0)
        w.hardware_profile_combo.setCurrentIndex(i_watlow)
        self.app.processEvents()
        self.assertFalse(w.port_edit.isEnabled())
        self.assertTrue(w.host_edit.isEnabled())
        self.assertTrue(w.tcp_port_spin.isEnabled())
        self.assertEqual(w.host_edit.text(), "192.168.1.50")
        self.assertEqual(w.tcp_port_spin.value(), 502)
        watlow_info = w.hardware_info_label.text()
        self.assertIn("pv_aux", watlow_info)
        self.assertIn("dois loops", watlow_info)

        # Volta para simulação: padrão restaurado e teste de comunicação segue ok.
        idx = w.hardware_family_combo.findData("simulation")
        w.hardware_family_combo.setCurrentIndex(idx)
        self.app.processEvents()
        self.assertEqual(w.hardware_profile_combo.currentData(), "simulated_furnace")
        self.assertTrue(w.time_scale_combo.isEnabled())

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
                    # Tempo suficiente para a UI observar RAMP/SOAK entre ticks
                    # do worker mesmo com a simulação acelerada.
                    soak_min=0.5,
                    controlled_cooling=True,
                    cooling_rate_c_h=6000.0,
                    # Com tolerância de 2 °C o fim do resfriamento (≤ 30 °C) é
                    # alcançado de forma determinística sem depender da queda
                    # lenta até a temperatura ambiente.
                    cooling_end_c=28.0,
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
        self.assertTrue(
            _wait(self.app, lambda: w._current_state in ("RAMP", "SOAK", "COOL", "DONE"), 5.0),
            w._current_state,
        )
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
        # Escala menor garante uma janela ativa longa o bastante para injetar
        # a falha antes de o perfil curto terminar.
        w.worker.set_time_scale(20.0)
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

    def test_finish_and_abort_record_cycle_in_telemetry(self) -> None:
        from forno_app.core.profile import Profile, Segment

        w = self.window
        w.connect_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._connected, 5.0), w.conn_status_label.text())
        profile = Profile(
            name="Ciclo manual UI",
            max_temp_c=150.0,
            segments=[
                Segment(
                    name="Longo",
                    target_c=80.0,
                    ramp_rate_c_h=60.0,
                    soak_min=30.0,
                    controlled_cooling=False,
                    cooling_end_c=30.0,
                )
            ],
        )
        w.profile_combo.addItem("Ciclo manual UI", profile)
        w.profile_combo.setCurrentIndex(w.profile_combo.count() - 1)
        w.worker.set_time_scale(1.0)

        # Iniciar: botões de ciclo habilitados; Iniciar bloqueado enquanto ativo.
        w.start_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._current_state in ("RAMP", "SOAK"), 5.0), w._current_state)
        self.assertTrue(
            _wait(
                self.app,
                lambda: w._last_sample is not None
                and w._last_sample.state in ("RAMP", "SOAK")
                and w._last_sample.elapsed_s > 0.0,
                3.0,
            )
        )
        self.assertTrue(w.finish_btn.isEnabled())
        self.assertTrue(w.abort_btn.isEnabled())
        self.assertTrue(w.next_btn.isEnabled())
        self.assertFalse(w.start_btn.isEnabled())

        # Concluir ciclo -> DONE, aquecedor desligado, telemetria com desfecho.
        w.finish_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._current_state == "DONE", 5.0), w._current_state)
        self.assertFalse(w.finish_btn.isEnabled())
        self.assertFalse(w.abort_btn.isEnabled())
        self.assertTrue(w.start_btn.isEnabled())
        logs = sorted(glob.glob(str(Path(self.tmp.name) / "logs" / "forno_*.csv")))
        self.assertEqual(len(logs), 1)
        meta_path = Path(logs[0]).with_suffix(".meta.json")
        self.assertTrue(_wait(self.app, lambda: meta_path.is_file(), 3.0))
        import json

        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(len(meta["cycles"]), 1)
        cycle = meta["cycles"][0]
        self.assertEqual(cycle["outcome"], "completed_manual")
        self.assertEqual(cycle["final_state"], "DONE")
        self.assertIn("finished_at", cycle)
        self.assertGreater(cycle["final_elapsed_s"], 0.0)
        with open(logs[0], newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[-1][2], "DONE")
        self.assertAlmostEqual(float(rows[-1][6]), 0.0)
        self.assertEqual(rows[-1][7], "")

        # Novo ciclo + Abortar -> IDLE e registro como abortado.
        w.start_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._current_state in ("RAMP", "SOAK"), 5.0), w._current_state)
        self.assertTrue(
            _wait(
                self.app,
                lambda: len(json.loads(meta_path.read_text(encoding="utf-8"))["cycles"]) == 2,
                3.0,
            )
        )
        w.abort_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._current_state == "IDLE", 5.0), w._current_state)
        self.assertFalse(w.finish_btn.isEnabled())
        self.assertFalse(w.abort_btn.isEnabled())
        self.assertTrue(w.start_btn.isEnabled())
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(len(meta["cycles"]), 2)
        cycle2 = meta["cycles"][1]
        self.assertEqual(cycle2["outcome"], "aborted")
        self.assertEqual(cycle2["final_state"], "IDLE")
        self.assertIn("finished_at", cycle2)
        with open(logs[0], newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[-1][2], "IDLE")
        self.assertAlmostEqual(float(rows[-1][6]), 0.0)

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

    def test_scaling_overview_all_segments_preset_slider_and_editor_panel(self) -> None:
        from PySide6.QtWidgets import QComboBox

        from forno_app.core.geometry import WorkpieceSpec
        from forno_app.core.profile import Profile, Segment
        from forno_app.core.profile_scaler import ScalingPolicy
        from forno_app.ui.profile_editor import COL_SCALE

        w = self.window
        profile = Profile(
            name="Escalonamento UI",
            description="",
            material="SAE 4140",
            max_temp_c=1000.0,
            segments=[
                Segment(
                    name="Austenitização",
                    target_c=850.0,
                    ramp_rate_c_h=600.0,
                    soak_min=10.0,
                    scale_mode="fixed",
                    cooling_rate_c_h=120.0,
                    cooling_end_c=80.0,
                )
            ],
            scaling_policy=ScalingPolicy(enabled=False),
            workpiece=WorkpieceSpec(
                material_liga="SAE_4140",
                geometria="cilindro_solido",
                diametro_mm=50.0,
                comprimento_mm=300.0,
                densidade_kg_m3=7850.0,
            ),
        )
        w.geom_type_combo.setCurrentIndex(w.geom_type_combo.findData("cilindro_solido"))
        w.geom_diam_spin.setValue(100.0)
        w.geom_len_spin.setValue(300.0)
        w.geom_scale_check.setChecked(True)
        w._update_geometry_preview(profile)
        self.app.processEvents()
        self.assertIn("Escalonamento ativo", w.geom_scaling_summary_label.text())
        self.assertGreaterEqual(w.geom_diff_table.rowCount(), 1)
        self.assertIn("→", w.geom_diff_table.item(0, 2).text())
        self.assertTrue(hasattr(w, "geom_scaling_chart"))

        # Slider de dimensão atualiza a peça e a prévia.
        w.geom_size_slider.setValue(500)
        self.app.processEvents()
        self.assertEqual(w.geom_diam_spin.value(), 50.0)

        # Preset conservador preenche os parâmetros; editar volta a Personalizado.
        idx = w.geom_preset_combo.findData("conservador")
        w.geom_preset_combo.setCurrentIndex(idx)
        self.app.processEvents()
        self.assertEqual(w.geom_soak_per_mm_spin.value(), 2.0)
        # min/mm ativo tem prioridade: min/pol fica desabilitado (sem conflito).
        self.assertFalse(w.geom_soak_per_in_spin.isEnabled())
        w.geom_soak_per_mm_spin.setValue(0.0)
        self.app.processEvents()
        self.assertTrue(w.geom_soak_per_in_spin.isEnabled())
        w.geom_soak_base_spin.setValue(33.0)
        self.app.processEvents()
        self.assertEqual(w.geom_preset_combo.currentData(), "personalizado")

        # Editor: painel grava a política e o seletor por segmento volta ao Segment.
        w.editor.load_profile(profile)
        self.assertFalse(w.editor.scaling_enabled_check.isChecked())
        w.editor.scaling_enabled_check.setChecked(True)
        w.editor.scaling_preset_combo.setCurrentIndex(
            w.editor.scaling_preset_combo.findData("conservador")
        )
        self.app.processEvents()
        combo = w.editor.table.cellWidget(0, COL_SCALE)
        self.assertIsInstance(combo, QComboBox)
        combo.setCurrentIndex(combo.findData("geometry"))
        built = w.editor.build_profile(validate=True)
        self.assertTrue(built.scaling_policy.enabled)
        self.assertEqual(built.scaling_policy.soak_min_per_mm, 2.0)
        self.assertEqual(built.segments[0].scale_mode, "geometry")

    def test_task_template_apply_with_review_and_save_as(self) -> None:
        from unittest.mock import patch

        from PySide6.QtWidgets import QMessageBox

        from forno_app.core.task_record import TaskRecord
        from forno_app.core.task_template import TaskTemplate, load_task_template, save_task_template

        w = self.window
        template = TaskTemplate(
            name="Modelo teste UI",
            task=TaskRecord(
                task_id="LOTE-TPL", operator="Tpl Operador", reviewer="Tpl Revisor", supervisor="Tpl Sup"
            ),
            profile_file="sae4140_tempera_oleo_eixo_escalonado.json",
            workpiece={
                "material_liga": "SAE_4140",
                "geometria": "cilindro_solido",
                "diametro_mm": 80.0,
                "diametro_interno_mm": None,
                "comprimento_mm": 200.0,
                "largura_mm": None,
                "altura_mm": None,
                "volume_mm3": None,
                "espessura_secao_mm": None,
                "densidade_kg_m3": 7850.0,
                "massa_kg": None,
            },
            scaling={"preset": "conservador", "ramp_cap_base_c_h": 123.0},
        )
        target = w._task_templates_user_dir() / "modelo-teste-ui.json"
        save_task_template(template, target)
        w._refresh_task_template_combo(select_path=str(target))
        self.assertEqual(w.workflow_template_combo.currentData(), str(target))

        # Cancelar na revisão não altera nada.
        w.workflow_task_edit.setText("MUDOU")
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.No
        ):
            w._on_apply_task_template()
        self.app.processEvents()
        self.assertEqual(w.workflow_task_edit.text(), "MUDOU")

        # Confirmar aplica perfil + peça + preset/override + papéis.
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
        ):
            w._on_apply_task_template()
        self.app.processEvents()
        self.assertEqual(w.workflow_task_edit.text(), "LOTE-TPL")
        self.assertEqual(w.workflow_operator_edit.text(), "Tpl Operador")
        self.assertEqual(w.workflow_supervisor_edit.text(), "Tpl Sup")
        self.assertEqual(w.geom_diam_spin.value(), 80.0)
        self.assertEqual(w.geom_len_spin.value(), 200.0)
        self.assertEqual(w.geom_ramp_cap_spin.value(), 123.0)
        self.assertIn("escalonado", w.current_profile().name.lower())
        self.assertTrue(w._current_task_record().source.startswith("modelo:"))

        # Salvar como modelo captura o estado atual.
        with patch(
            "forno_app.ui.main_window.QInputDialog.getText",
            return_value=("Meu modelo teste", True),
        ):
            w._on_save_task_template()
        self.app.processEvents()
        saved = w._task_templates_user_dir() / "meu-modelo-teste.json"
        self.assertTrue(saved.is_file())
        self.assertEqual(load_task_template(saved).task.task_id, "LOTE-TPL")

    def test_task_traceability_fields_import_and_telemetry_toolbar(self) -> None:
        import json as _json
        from types import SimpleNamespace
        from unittest.mock import patch

        w = self.window
        w.workflow_task_edit.setText("LOTE-9")
        w.workflow_operator_edit.setText("Ada")
        w.workflow_use_operator_btn.click()
        self.app.processEvents()
        self.assertEqual(w.workflow_reviewer_edit.text(), "Ada")
        w._settings.sync()
        self.assertEqual(w._settings.value("workflow/task_id"), "LOTE-9")
        self.assertEqual(w._current_task_record().operator, "Ada")
        self.assertFalse(w.workflow_task_warning_label.isVisible() is True and "ID" in w.workflow_task_warning_label.text())

        w.workflow_supervisor_edit.setText("")
        task_path = Path(self.tmp.name) / "tarefa.json"
        task_path.write_text(
            _json.dumps({"task": {"task_id": "IMP-1", "supervisor": "Cida"}}),
            encoding="utf-8",
        )
        with patch(
            "forno_app.ui.main_window.QFileDialog.getOpenFileName",
            return_value=(str(task_path), ""),
        ):
            w._on_import_task_file()
        self.app.processEvents()
        # Importação preenche só os vazios: ID digitado prevalece, supervisor vem do arquivo.
        self.assertEqual(w.workflow_task_edit.text(), "LOTE-9")
        self.assertEqual(w.workflow_supervisor_edit.text(), "Cida")

        # Cartão Processo estruturado.
        w._render_profile_summary(w.current_profile())
        self.assertIn("Duração estimada (base)", w.profile_summary.text())
        self.assertIn("Meio / atmosfera", w.profile_summary.text())

        # Toolbar da telemetria: toggle de série + probe sob o cursor.
        w.plot.clear("teste", 900.0)
        for t_s, pv in ((0.0, 25.0), (60.0, 300.0), (120.0, 525.0)):
            w.plot.add_sample(
                SimpleNamespace(
                    elapsed_s=t_s,
                    pv_c=pv,
                    sp_c=pv,
                    duty_pct=50.0,
                    state="RAMP",
                    seg_idx=0,
                    guard_action="",
                    fault_code="",
                )
            )
        self.app.processEvents()
        w.telem_show_pv_check.setChecked(False)
        self.app.processEvents()
        self.assertFalse(w.plot.series_visible["pv"])
        probe = w.plot.probe_at_x(w.plot.width() / 2)
        self.assertIn("pv", probe)
        w._on_plot_probe(probe)
        self.assertIn("PV", w.telem_probe_label.text())
        self.assertIn("LOTE-9", w.telem_task_label.text())

    def test_telemetry_end_label_on_done_sample(self) -> None:
        from types import SimpleNamespace

        w = self.window
        w._on_sample(
            SimpleNamespace(
                timestamp_iso="2026-12-27T01:00:00-03:00",
                elapsed_s=3600.0,
                state="DONE",
                seg_idx=1,
                sp_c=200.0,
                pv_c=199.5,
                duty_pct=0.0,
                fault_code="",
                remaining_s=0.0,
                hold_reason="",
                soak_duration_s=0.0,
                soak_accum_s=0.0,
                soak_remaining_s=0.0,
                guard_action="",
                alarm_codes="",
            )
        )
        self.app.processEvents()
        self.assertIn("Telemetria encerrada (concluído)", w.telem_end_label.text())
        self.assertIn("última amostra", w.telem_end_label.text())
        self.assertEqual(w.telem_progress.value(), 1000)
        self.assertTrue(any(label.startswith("FIM") for _t, label in w.plot.markers))

    def test_workflow_stepper_gates_navigation_and_draft(self) -> None:
        w = self.window
        w._set_workflow_step(0, force=True)
        self.assertEqual(w.workflow_stepper.current_step, 0)
        self.assertIn("Continuar: Conferir", w.workflow_next_btn.text())

        # Peça inválida bloqueia o avanço a partir de Preparar.
        w.geom_diam_spin.setValue(0.0)
        self.app.processEvents()
        w.workflow_next_btn.click()
        self.app.processEvents()
        self.assertEqual(w.workflow_stepper.current_step, 0)

        w.geom_diam_spin.setValue(100.0)
        w.geom_len_spin.setValue(300.0)
        w.workflow_task_edit.setText("LOTE-123")
        self.app.processEvents()
        w._settings.sync()
        self.assertEqual(w._settings.value("workflow/task_id"), "LOTE-123")

        w.workflow_next_btn.click()
        self.app.processEvents()
        self.assertEqual(w.workflow_stepper.current_step, 1)
        self.assertEqual(w._settings.value("workflow/step"), 1)

        # Registrar sem ciclo concluído fica bloqueado.
        w.workflow_stepper.stepClicked.emit(3)
        self.app.processEvents()
        self.assertEqual(w.workflow_stepper.current_step, 1)

        # Ciclo concluído libera Executar → Registrar (com destaque ●).
        w._on_profile_completed("perfil-teste")
        self.app.processEvents()
        w.workflow_next_btn.click()
        self.app.processEvents()
        self.assertEqual(w.workflow_stepper.current_step, 2)
        self.assertTrue(w.workflow_next_btn.isEnabled())
        w.workflow_next_btn.click()
        self.app.processEvents()
        self.assertEqual(w.workflow_stepper.current_step, 3)
        self.assertTrue(w.section_documents.is_expanded())

        # Nova tarefa volta a Preparar e limpa o rascunho.
        w.workflow_next_btn.click()
        self.app.processEvents()
        self.assertEqual(w.workflow_stepper.current_step, 0)
        self.assertEqual(w.workflow_task_edit.text(), "")
        self.assertEqual(w._completed_profile_name, "")

    def test_cad_import_panel_async_2d_and_override_indicator(self) -> None:
        import json

        from forno_app.io.cad_loader import file_sha256

        w = self.window
        tmp = Path(self.tmp.name)
        # Fixa a liga para o cálculo de massa esperado (o perfil inicial é AA 2024).
        w.geom_material_combo.setCurrentText("SAE_4140")
        w._apply_known_material_density("SAE_4140")
        self.assertAlmostEqual(w.geom_density_spin.value(), 7850.0, places=3)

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

    def test_material_options_from_profiles_and_dynamic_shortcuts(self) -> None:
        from forno_app.core.profile import Profile, Segment
        from forno_app.storage.profile_store import ProfileStore

        w = self.window
        # Ligas dos perfis agrupadas por aplicação no combo (cabeçalhos
        # desabilitados/não selecionáveis) e nos atalhos.
        model = w.geom_material_combo.model()
        entries = [
            (
                w.geom_material_combo.itemText(i),
                bool(model.item(i).isEnabled()),
                bool(model.item(i).isSelectable()),
            )
            for i in range(w.geom_material_combo.count())
        ]
        from forno_app.core.catalog import (
            MATERIAL_FAMILY_LABELS_PT,
            MATERIAL_FAMILY_ORDER,
            default_catalog,
        )
        from forno_app.core.geometry import (
            MATERIAL_APPLICATION_LABELS_PT,
            MATERIAL_APPLICATION_ORDER,
        )

        catalog = default_catalog()
        profiled_ids = {entry.material_id for entry in catalog.entries}
        expected_sequence: list[str] = []
        for family in MATERIAL_FAMILY_ORDER:
            family_materials = [
                m
                for m in catalog.materials
                if m.material_family == family and m.id in profiled_ids
            ]
            if not family_materials:
                continue
            expected_sequence.append(f"— {MATERIAL_FAMILY_LABELS_PT[family]} —")
            for application in MATERIAL_APPLICATION_ORDER:
                ids = sorted(
                    m.id for m in family_materials if m.application_group == application
                )
                if not ids:
                    continue
                expected_sequence.append(f"— {MATERIAL_APPLICATION_LABELS_PT[application]} —")
                expected_sequence.extend(ids)
        # Por padrão só os materiais com perfil aparecem; os 67 sem perfil
        # ficam em Ocultos no Gerenciar perfis.
        self.assertEqual(
            sum(1 for t in expected_sequence if not t.startswith("—")), 42
        )
        self.assertEqual([text for text, _enabled, _selectable in entries], expected_sequence)
        headers = [text for text, enabled, selectable in entries if not (enabled and selectable)]
        materials = [text for text, enabled, selectable in entries if enabled and selectable]
        self.assertEqual([t for t in expected_sequence if t.startswith("—")], headers)
        expected_buttons = [t for t in expected_sequence if not t.startswith("—")]
        self.assertEqual(materials, expected_buttons)
        self.assertEqual(expected_buttons, [b.text() for b in w._material_buttons])
        family_labels = {"Ferrosos", "Não ferrosos", "Outros / não metais"}
        expected_family_headers = [t.strip("— ") for t in expected_sequence if t.startswith("—") and t.strip("— ") in family_labels]
        self.assertEqual(expected_family_headers, ["Ferrosos", "Não ferrosos"])
        expected_headers = [t.strip("— ") for t in expected_sequence if t.startswith("—") and t.strip("— ") not in family_labels]
        self.assertEqual(expected_headers, [lbl.text() for lbl in w._material_group_labels])
        self.assertEqual(expected_family_headers, [lbl.text() for lbl in w._material_family_labels])

        # O perfil selecionado no início (AA 2024) define liga e densidade no painel.
        initial_profile = w.current_profile()
        self.assertIsNotNone(initial_profile)
        self.assertIsNone(initial_profile.workpiece)
        self.assertEqual(w._current_material(), initial_profile.material.replace(" ", "_"))
        self.assertAlmostEqual(w.geom_density_spin.value(), 2780.0, places=3)

        # Atalho dinâmico seleciona a liga e ajusta a densidade nominal conhecida.
        w.geom_type_combo.setCurrentIndex(w.geom_type_combo.findData("cilindro_solido"))
        w.geom_diam_spin.setValue(25.0)
        w.geom_len_spin.setValue(100.0)
        btn = next(b for b in w._material_buttons if b.text() == "AA_6061")
        btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_material(), "AA_6061")
        self.assertTrue(btn.isChecked())
        self.assertFalse(any(b.isChecked() for b in w._material_buttons if b is not btn))
        self.assertAlmostEqual(w.geom_density_spin.value(), 2700.0, places=3)
        spec = w._panel_workpiece()
        self.assertEqual(spec.material_liga, "AA_6061")
        # Cilindro Ø25 × 100 mm em AA 6061 (2,7 g/cm³): V = 49,087 cm³ → 0,1325 kg.
        expected_mass = math.pi * (1.25 ** 2) * 10.0 * 2.7 / 1000.0
        self.assertAlmostEqual(spec.massa_efetiva_kg, expected_mass, places=5)

        # Atalho de liga aeronáutica (titânio) ajusta a densidade nominal 4430 kg/m³.
        ti_btn = next(b for b in w._material_buttons if b.text() == "Ti-6Al-4V")
        ti_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_material(), "Ti-6Al-4V")
        self.assertTrue(ti_btn.isChecked())
        self.assertAlmostEqual(w.geom_density_spin.value(), 4430.0, places=3)
        # Atalho de liga naval (Monel K-500) ajusta a densidade nominal 8440 kg/m³.
        monel_btn = next(b for b in w._material_buttons if b.text() == "Monel_K-500")
        monel_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_material(), "Monel_K-500")
        self.assertTrue(monel_btn.isChecked())
        self.assertAlmostEqual(w.geom_density_spin.value(), 8440.0, places=3)
        # Volta a AA 6061 para o teste de liga personalizada preservar 2700 kg/m³.
        btn.click()
        self.app.processEvents()

        # Combo editável também aceita liga personalizada sem sobrescrever densidade.
        w.geom_material_combo.setCurrentText("Liga_Exotica")
        self.app.processEvents()
        self.assertEqual(w._panel_workpiece().material_liga, "Liga_Exotica")
        self.assertAlmostEqual(w.geom_density_spin.value(), 2700.0, places=3)

        # Novo perfil salvo em pasta temporária -> nova opção/atalho aparece ao recarregar.
        store = ProfileStore(Path(self.tmp.name) / "profiles_dyn")
        new_profile = Profile(
            name="Inox 304 dinâmico",
            material="Inox 304",
            max_temp_c=900.0,
            segments=[
                Segment(name="Austenitização", target_c=850.0, ramp_rate_c_h=300.0, soak_min=30.0)
            ],
        )
        store.save(new_profile)
        w.profile_store = store
        w._load_profiles(select_name=new_profile.name)
        self.app.processEvents()
        self.assertGreaterEqual(w.geom_material_combo.findText("Inox_304"), 0)
        self.assertTrue(any(b.text() == "Inox_304" for b in w._material_buttons))
        self.assertEqual(w._current_material(), "Inox_304")
        all_items = [w.geom_material_combo.itemText(i) for i in range(w.geom_material_combo.count())]
        self.assertIn("— Outras ligas / personalizadas —", all_items)
        self.assertIn("Outras ligas / personalizadas", [lbl.text() for lbl in w._material_group_labels])
        # Os atalhos continuam funcionando depois do agrupamento.
        inox_btn = next(b for b in w._material_buttons if b.text() == "Inox_304")
        inox_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_material(), "Inox_304")
        self.assertTrue(inox_btn.isChecked())

    def test_material_family_headers_and_glass_without_profile(self) -> None:
        w = self.window
        combo = w.geom_material_combo
        # Vidros sem perfil começam em Ocultos; exibir pelo diálogo os traz ao combo.
        dlg = w._create_profile_manager_dialog()
        dlg.set_visible(w._material_list_key("Vidro_SodaLime"), True)
        dlg.set_visible(w._material_list_key("Vidro_Borosilicato_3_3"), True)
        w._apply_profile_manager_dialog(dlg)
        self.app.processEvents()
        items = [combo.itemText(i) for i in range(combo.count())]
        for header in ("— Ferrosos —", "— Não ferrosos —", "— Outros / não metais —"):
            idx = items.index(header)
            model = combo.model()
            self.assertFalse(bool(model.item(idx).isEnabled()))
            self.assertFalse(bool(model.item(idx).isSelectable()))
        self.assertIn("Vidro_SodaLime", items)
        self.assertIn("Vidro_Borosilicato_3_3", items)
        self.assertEqual(
            [lbl.text() for lbl in w._material_family_labels],
            ["Ferrosos", "Não ferrosos", "Outros / não metais"],
        )

        # Vidro sem perfil pode ser escolhido como material da peça e mostra
        # família, aplicação, densidade nominal indicativa e avisos de segurança.
        glass_btn = next(b for b in w._material_buttons if b.text() == "Vidro_SodaLime")
        glass_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_material(), "Vidro_SodaLime")
        self.assertTrue(glass_btn.isChecked())
        self.assertAlmostEqual(w.geom_density_spin.value(), 2500.0, places=3)
        self.assertEqual(w._panel_workpiece().material_liga, "Vidro_SodaLime")
        card = w.overview_material_label.text()
        self.assertIn("Vidros — alívio de tensões", card)
        self.assertIn("Família:", card)
        self.assertIn("Outros / não metais", card)
        self.assertIn("Densidade nominal:", card)
        self.assertIn("2500", card)
        self.assertIn("Nenhum perfil cadastrado", card)
        badge = w.overview_provenance_badge.text()
        self.assertIn("Vidro_SodaLime", badge)
        self.assertIn("2026.12-open.9", badge)
        self.assertIn("Família: Outros / não metais", w.overview_provenance_badge.toolTip())
        safety = w.overview_safety_label.text()
        self.assertIn("não metálico", safety.lower())
        self.assertIn("Sem perfil", w.overview_provenance_badge.toolTip())

        # Trocar para o outro vidro atualiza densidade e permanece sem perfil.
        boro_btn = next(b for b in w._material_buttons if b.text() == "Vidro_Borosilicato_3_3")
        boro_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_material(), "Vidro_Borosilicato_3_3")
        self.assertAlmostEqual(w.geom_density_spin.value(), 2230.0, places=3)
        self.assertIn("Vidro borossilicato 3.3", w.overview_material_label.text())
        self.assertIn("Outros / não metais", w.overview_material_label.text())

        # Voltar a uma liga metálica restaura a família ferrosa/não ferrosa.
        aa_btn = next(b for b in w._material_buttons if b.text() == "AA_6061")
        aa_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_material(), "AA_6061")
        self.assertIn("Não ferrosos", w.overview_material_label.text())
        self.assertAlmostEqual(w.geom_density_spin.value(), 2700.0, places=3)

    def test_materials_without_profile_are_selectable_and_create_blank_profile(self) -> None:
        from forno_app.core.catalog import default_catalog

        w = self.window
        catalog = default_catalog()
        no_profile = [
            m for m in catalog.materials if not catalog.entries_for(material_id=m.id)
        ]
        self.assertEqual(len(no_profile), 67)
        combo_items = {
            w.geom_material_combo.itemText(i) for i in range(w.geom_material_combo.count())
        }
        buttons = {b.text(): b for b in w._material_buttons}
        # Todos começam ocultos: aparecem em Ocultos no gerenciador, não no combo.
        for material in no_profile:
            self.assertNotIn(material.id, combo_items)
            self.assertNotIn(material.id, buttons)
        self.assertEqual(len(w._material_buttons), 42)

        dlg = w._create_profile_manager_dialog()
        hidden_idx = dlg.filter_combo.findData("hidden")
        dlg.filter_combo.setCurrentIndex(hidden_idx)
        self.app.processEvents()
        self.assertEqual(
            set(dlg.shown_keys()),
            {w._material_list_key(m.id) for m in no_profile},
        )
        # "Marcar todos" no filtro Ocultos exibe os 67 materiais sem perfil.
        dlg.mark_all_btn.click()
        self.app.processEvents()
        w._apply_profile_manager_dialog(dlg)
        self.app.processEvents()
        combo_items = {
            w.geom_material_combo.itemText(i) for i in range(w.geom_material_combo.count())
        }
        buttons = {b.text(): b for b in w._material_buttons}
        for material in no_profile:
            self.assertIn(material.id, combo_items)
            self.assertIn(material.id, buttons)
            self.assertIn("Sem perfil cadastrado", buttons[material.id].toolTip())

        alloy = catalog.material("AA_7050")
        assert alloy is not None
        btn = buttons["AA_7050"]
        btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_material(), "AA_7050")
        self.assertTrue(btn.isChecked())
        self.assertAlmostEqual(w.geom_density_spin.value(), 2810.0, places=3)
        self.assertEqual(w._panel_workpiece().material_liga, "AA_7050")
        card = w.overview_material_label.text()
        self.assertIn("AA 7050", card)
        self.assertIn("Aeronáutica (alumínio)", card)
        self.assertIn("Não ferrosos", card)
        self.assertIn("2810", card)
        self.assertIn("Nenhum perfil cadastrado", card)
        self.assertIn("AA_7050", w.overview_provenance_badge.text())
        self.assertIn("Sem perfil", w.overview_provenance_badge.toolTip())
        self.assertIn("sem perfil", w.overview_safety_label.toolTip().lower())

        # Criar novo perfil para o material abre o editor em branco com a
        # identidade da liga, sem temperaturas, taxas ou segmentos inventados.
        w.profile_new_material_btn.click()
        self.app.processEvents()
        e = w.editor
        self.assertEqual(e.material_edit.text(), "AA 7050")
        self.assertEqual(e.table.rowCount(), 0)
        self.assertEqual(e.name_edit.text(), "")
        self.assertEqual(e.max_temp_spin.text(), "—")
        self.assertIn("2810", e.material_meta_label.text())
        self.assertFalse(e.load_existing_btn.isEnabled())
        self.assertIn("sem perfil existente", e.existing_profile_combo.currentText())

    def test_profile_selection_radio_methods_filter_by_material_and_piece_size(self) -> None:
        w = self.window
        # Padrão: método "Todos" preserva o catálogo completo.
        self.assertTrue(w.profile_method_all_radio.isChecked())
        self.assertEqual(w._profile_selection_method(), "all")
        total = w.profile_combo.count()
        self.assertGreaterEqual(total, 25)
        self.assertTrue(w.profile_method_material_radio.isEnabled())
        self.assertTrue(w.profile_method_size_radio.isEnabled())

        # Método "Por material": filtra pela liga escolhida no painel Peça.
        w.geom_material_combo.setCurrentText("SAE_1020")
        self.app.processEvents()
        w.profile_method_material_radio.click()
        self.app.processEvents()
        self.assertEqual(w._profile_selection_method(), "material")
        texts = [w.profile_combo.itemText(i) for i in range(w.profile_combo.count())]
        self.assertEqual(len(texts), 5)
        self.assertTrue(all("SAE 1020" in t for t in texts), texts)
        self.assertTrue(any("ciclo longo" in t.lower() for t in texts), texts)
        self.assertIn("Seleção por material", w.profile_summary.text())
        self.assertIn("SAE_1020", w.profile_summary.text())
        self.assertFalse(w.geom_scale_check.isChecked())

        # Trocar a liga atualiza o filtro automaticamente.
        w.geom_material_combo.setCurrentText("SAE_4140")
        self.app.processEvents()
        texts_4140 = [w.profile_combo.itemText(i) for i in range(w.profile_combo.count())]
        self.assertEqual(len(texts_4140), 7)
        self.assertTrue(all("SAE 4140" in t for t in texts_4140), texts_4140)
        self.assertEqual(w.current_profile().material, "SAE 4140")

        # Liga aeronáutica de titânio tem perfis próprios (alívio e recozimento).
        w.geom_material_combo.setCurrentText("Ti-6Al-4V")
        self.app.processEvents()
        texts_ti = [w.profile_combo.itemText(i) for i in range(w.profile_combo.count())]
        self.assertEqual(len(texts_ti), 2)
        self.assertTrue(all("Ti-6Al-4V" in t for t in texts_ti), texts_ti)
        self.assertEqual(w.current_profile().material, "Ti-6Al-4V")

        # Liga sem perfis: combo mostra aviso e não seleciona perfil inválido.
        w.geom_material_combo.setCurrentText("Liga_Sem_Perfil")
        self.app.processEvents()
        self.assertEqual(w.profile_combo.count(), 1)
        self.assertIn("nenhum perfil", w.profile_combo.itemText(0).lower())
        self.assertIsNone(w.current_profile())

        # Método "Material + peça": filtra pela liga, ordena por adequação e
        # ativa o escalonamento pela geometria/massa da peça.
        w.geom_material_combo.setCurrentText("SAE_4140")
        self.app.processEvents()
        w.geom_diam_spin.setValue(50.0)
        w.geom_len_spin.setValue(300.0)
        self.app.processEvents()
        w.profile_method_size_radio.click()
        self.app.processEvents()
        self.assertEqual(w._profile_selection_method(), "material_size")
        labels = [w.profile_combo.itemText(i) for i in range(w.profile_combo.count())]
        self.assertEqual(len(labels), 7)
        self.assertTrue(all("SAE 4140" in t for t in labels), labels)
        self.assertIn("·", labels[0])
        self.assertTrue(w.geom_scale_check.isChecked())
        summary = w.profile_summary.text()
        self.assertIn("material + tamanho da peça", summary)
        self.assertIn("escalonamento ativo", summary)
        self.assertIn("SAE_4140", summary)
        self.assertIn("Ø50", summary)
        # Perfil com workpiece explícito correspondente deve ficar priorizado.
        self.assertIn("escalonado", labels[0])
        self.assertIn("ref.", labels[0])
        self.assertIsNotNone(w.current_profile())

        # Alterar dimensões da peça mantém o perfil e recalcula a prévia escalonada.
        w.geom_diam_spin.setValue(30.0)
        self.app.processEvents()
        self.assertIsNotNone(w.current_profile())
        self.assertIn("Ø30", w.profile_summary.text())
        self.assertAlmostEqual(w.geom_diam_spin.value(), 30.0)
        configured, _ = w._configured_profile_and_preview(w.current_profile())
        self.assertTrue(configured.scaling_policy.enabled)

        # Voltar para "Todos" restaura o catálogo completo e encerra o filtro.
        w.profile_method_all_radio.click()
        self.app.processEvents()
        self.assertEqual(w.profile_combo.count(), total)
        self.assertNotIn("material + tamanho da peça", w.profile_summary.text())

    def test_cad_remove_button_restores_manual_and_clears_pending(self) -> None:
        import ezdxf
        import trimesh

        from forno_app.core.profile import Profile, Segment
        from forno_app.core.profile_scaler import ScalingPolicy

        w = self.window
        tmp = Path(self.tmp.name)

        # Estado manual que deve ser restaurado ao remover o CAD importado por engano.
        w.geom_type_combo.setCurrentIndex(w.geom_type_combo.findData("cilindro_solido"))
        w.geom_diam_spin.setValue(42.0)
        w.geom_len_spin.setValue(123.0)
        w.geom_thick_spin.setValue(3.0)
        w.geom_mass_spin.setValue(0.0)

        stl_path = tmp / "cubo.stl"
        trimesh.creation.box(extents=(10.0, 20.0, 30.0)).export(str(stl_path))
        w._start_cad_load(stl_path, unit="mm", new_import=True)
        self.assertTrue(w.geom_cad_remove_btn.isVisible())
        self.assertEqual(w.geom_cad_remove_btn.text(), "Cancelar")
        self.assertTrue(
            _wait(self.app, lambda: (not w._cad_loading) and w._cad_spec_template is not None, 8.0)
        )
        self.assertEqual(w.geom_cad_remove_btn.text(), "Remover CAD")
        self.assertTrue(w.geom_cad_remove_btn.isEnabled())
        cad_spec = w._panel_workpiece()
        self.assertEqual(cad_spec.source_type, "stl")

        w.geom_cad_remove_btn.click()
        self.app.processEvents()
        self.assertIsNone(w._cad_spec_template)
        self.assertIsNone(w._cad_inspection)
        self.assertFalse(w.geom_cad_remove_btn.isVisible())
        self.assertEqual(w.geom_type_combo.currentData(), "cilindro_solido")
        self.assertEqual(w.geom_diam_spin.value(), 42.0)
        self.assertEqual(w.geom_len_spin.value(), 123.0)
        self.assertEqual(w.geom_thick_spin.value(), 3.0)
        self.assertTrue(w.geom_volume_spin.isEnabled())
        self.assertFalse(w.geom_cad_ext_spin.isEnabled())
        self.assertIn("entrada manual", w.geom_cad_origin_label.text())
        self.assertEqual(w.geom_cad_file_label.text(), "Nenhum arquivo CAD importado")
        self.assertIsNone(w.geom_cad_preview.preview())
        restored = w._panel_workpiece()
        self.assertFalse(restored.is_cad)
        self.assertEqual(restored.source_type, "manual")
        self.assertEqual(restored.geometria, "cilindro_solido")

        # Estado pendente 2D (sem extrusão) também pode ser removido.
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
            )
        )
        self.assertTrue(w.geom_cad_remove_btn.isVisible())
        self.assertEqual(w.geom_cad_remove_btn.text(), "Remover CAD")
        w.geom_cad_remove_btn.click()
        self.app.processEvents()
        self.assertIsNone(w._cad_pending_inspection)
        self.assertIsNone(w._cad_inspection)
        self.assertFalse(w.geom_cad_remove_btn.isVisible())
        self.assertFalse(w.geom_cad_ext_spin.isEnabled())
        self.assertEqual(w._panel_workpiece().source_type, "manual")

        # Peça CAD carregada de um JSON de perfil: remover volta a uma peça manual válida.
        profile = Profile(
            name="Perfil com STL persistido",
            material="SAE 4140",
            max_temp_c=850.0,
            segments=[
                Segment(name="Austenitização", target_c=850.0, ramp_rate_c_h=300.0, soak_min=30.0)
            ],
            workpiece=cad_spec,
            scaling_policy=ScalingPolicy(enabled=True),
        )
        w.profile_combo.addItem(profile.name, profile)
        w.profile_combo.setCurrentIndex(w.profile_combo.count() - 1)
        self.app.processEvents()
        self.assertIsNotNone(w._cad_spec_template)
        self.assertTrue(w.geom_cad_remove_btn.isVisible())
        self.assertEqual(w.geom_type_combo.currentData(), "custom")
        w.geom_cad_remove_btn.click()
        self.app.processEvents()
        self.assertIsNone(w._cad_spec_template)
        self.assertEqual(w.geom_type_combo.currentData(), "cilindro_solido")
        fallback = w._panel_workpiece()
        self.assertFalse(fallback.is_cad)
        self.assertGreater(fallback.diametro_mm, 0.0)
        self.assertGreater(fallback.comprimento_mm, 0.0)

    def test_side_sections_collapsible_and_remember_state(self) -> None:
        w = self.window
        for attr in (
            "section_connection",
            "section_profile",
            "section_profile_selection",
            "section_workpiece",
            "section_run",
            "section_pid",
            "section_manual",
            "section_log",
            "section_cad",
            "section_geom_advanced",
            "section_cad_options",
            "section_material_shortcuts",
            "section_scaling_details",
            "section_process_description",
        ):
            self.assertTrue(hasattr(w, attr), attr)

        # Lateral esquerda: apenas perfil e execução; configuração/peça/preparo à direita.
        self.assertTrue(w.left_scroll.isAncestorOf(w.section_profile))
        self.assertTrue(w.left_scroll.isAncestorOf(w.section_run))
        for moved in (
            w.section_connection,
            w.section_workpiece,
            w.section_carburizing,
            w.section_pid,
            w.section_manual,
            w.section_log,
        ):
            self.assertFalse(w.left_scroll.isAncestorOf(moved))
        self.assertTrue(w.overview_page.isAncestorOf(w.section_workpiece))
        self.assertTrue(w.overview_page.isAncestorOf(w.section_profile_selection))
        self.assertTrue(w.config_page.isAncestorOf(w.section_connection))
        self.assertTrue(w.config_page.isAncestorOf(w.section_pid))
        self.assertTrue(w.config_page.isAncestorOf(w.section_manual))
        self.assertTrue(w.config_page.isAncestorOf(w.section_log))

        # Seções avançadas começam recolhidas; conexão/perfil/peça começam abertas.
        self.assertTrue(w.section_connection.is_expanded())
        self.assertFalse(w.section_pid.is_expanded())
        self.assertFalse(w.section_manual.is_expanded())
        self.assertFalse(w.section_log.is_expanded())
        self.assertFalse(w.section_profile_selection.is_expanded())
        self.assertFalse(w.section_profile_selection.content.isVisible())
        self.assertTrue(w.section_workpiece.is_expanded())
        self.assertTrue(w.section_cad.is_expanded())
        self.assertFalse(w.section_geom_advanced.is_expanded())
        self.assertFalse(w.section_cad_options.is_expanded())
        self.assertFalse(w.section_material_shortcuts.is_expanded())
        self.assertFalse(w.section_scaling_details.is_expanded())
        self.assertFalse(w.section_process_description.is_expanded())

        # A conexão detalhada fica na aba Configuração e continua recolhível.
        w._show_view("config")
        self.app.processEvents()
        self.assertEqual(w._current_view(), "config")
        self.assertTrue(w.section_connection.content.isVisible())
        w.section_connection.toggle_button.click()
        self.app.processEvents()
        self.assertFalse(w.section_connection.is_expanded())
        self.assertFalse(w.section_connection.content.isVisible())
        self.assertIsNotNone(w._settings.value("sections/connection", None))
        w.section_connection.toggle_button.click()
        self.app.processEvents()
        self.assertTrue(w.section_connection.is_expanded())
        self.assertTrue(w.section_connection.content.isVisible())

        # Controles continuam existindo/funcionando ao expandir seção recolhida.
        w.section_log.toggle()
        self.app.processEvents()
        self.assertTrue(w.section_log.is_expanded())
        self.assertTrue(w.section_log.content.isVisible())
        self.assertTrue(w.log_dir_edit.isVisible())
        w.section_log.toggle()
        self.app.processEvents()
        self.assertFalse(w.section_log.is_expanded())

    def test_panel_reorganization_and_contextual_actions(self) -> None:
        w = self.window
        self.assertIn("config", w.view_buttons)
        self.assertTrue(w.config_btn.isVisible())
        self.assertTrue(w.telemetry_page.isAncestorOf(w.telemetry_log_label))
        self.assertLessEqual(w.minimumSizeHint().width(), 900)

        # Desconectado: cartão contextual orienta a configurar a conexão.
        text = w.context_label.text()
        self.assertIn("Desconectado", text)
        self.assertEqual(w.context_action_btn.text(), "Configurar conexão")
        w.context_action_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_view(), "config")
        self.assertIs(w.view_stack.currentWidget(), w.config_page)

        w.overview_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_view(), "overview")

        # Conectado em IDLE: cartão indica preparação e ação leva à Visão geral.
        w.connect_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._connected, 5.0), w.conn_status_label.text())
        self.app.processEvents()
        self.assertIn("preparar", w.context_label.text().lower())
        self.assertEqual(w.context_action_btn.text(), "Revisar preparação")
        w._show_view("config")
        w.context_action_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_view(), "overview")

        # Override manual em IDLE assume o cartão contextual com ação para a Configuração.
        w.manual_check.setChecked(True)
        self.app.processEvents()
        self.assertIn("Override manual", w.context_label.text())
        self.assertEqual(w.context_action_btn.text(), "Ajustar")
        w.manual_check.setChecked(False)
        self.app.processEvents()
        self.assertEqual(w.context_action_btn.text(), "Revisar preparação")

    def test_contextual_carburizing_panel_and_auto_telemetry(self) -> None:
        from forno_app.core.profile import Profile, Segment

        w = self.window
        self.assertLessEqual(w.minimumSizeHint().width(), 900)
        w.connect_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._connected, 5.0), w.conn_status_label.text())

        def select_profile(predicate) -> None:  # type: ignore[no-untyped-def]
            for i in range(w.profile_combo.count()):
                data = w.profile_combo.itemData(i)
                try:
                    prof = w.profile_store.load(data) if not hasattr(data, "segments") else data
                except Exception:
                    continue
                if predicate(prof):
                    w.profile_combo.setCurrentIndex(i)
                    self.app.processEvents()
                    return
            self.fail("perfil não encontrado")

        # Perfil de cementação: painel de pré-voo aparece e cartão acompanha o checklist.
        select_profile(lambda p: bool(p.is_carburizing or p.carburizing is not None))
        self.assertFalse(w.section_carburizing.isHidden())
        self.assertTrue(w.section_carburizing.is_expanded())
        self.assertIn("pré-voo", w.context_label.text().lower())
        self.assertEqual(w.context_action_btn.text(), "Abrir pré-voo")
        if w._preflight_checks:
            w._preflight_checks[0].setChecked(True)
            self.app.processEvents()
            self.assertIn("1/", w.context_label.text())
            w._preflight_checks[0].setChecked(False)
            self.app.processEvents()

        # Perfil comum: painel de cementação some da Visão geral.
        select_profile(lambda p: not (p.is_carburizing or p.carburizing is not None))
        self.assertTrue(w.section_carburizing.isHidden())

        # Iniciar ciclo comum leva automaticamente à Telemetria, com log visível.
        profile = Profile(
            name="Ciclo auto telemetria",
            max_temp_c=150.0,
            segments=[
                Segment(
                    name="Longo",
                    target_c=80.0,
                    ramp_rate_c_h=60.0,
                    soak_min=30.0,
                    controlled_cooling=False,
                    cooling_end_c=30.0,
                )
            ],
        )
        w.profile_combo.addItem("Ciclo auto telemetria", profile)
        w.profile_combo.setCurrentIndex(w.profile_combo.count() - 1)
        w.worker.set_time_scale(1.0)
        w.start_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._current_state in ("RAMP", "SOAK"), 5.0), w._current_state)
        self.assertTrue(_wait(self.app, lambda: w._current_view() == "telemetry", 2.0), w._current_view())
        self.assertIs(w.view_stack.currentWidget(), w.telemetry_page)
        self.assertTrue(_wait(self.app, lambda: ".csv" in w.telemetry_log_label.text(), 3.0), w.telemetry_log_label.text())
        self.assertIn("Espaço em disco", w.telemetry_log_label.text())
        self.assertIn("Ciclo ativo", w.context_label.text())
        self.assertEqual(w.context_action_btn.text(), "Ver telemetria")
        from PySide6.QtCore import QRect, Qt

        text_rect = w.context_label.fontMetrics().boundingRect(
            QRect(0, 0, w.context_label.width(), 10000),
            Qt.TextFlag.TextWordWrap,
            w.context_label.text(),
        )
        self.assertGreaterEqual(w.context_label.height(), text_rect.height() + 2)

        # Configuração segue acessível durante o ciclo e o retorno à telemetria funciona.
        w._show_view("config")
        self.app.processEvents()
        self.assertEqual(w._current_view(), "config")
        w.context_action_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_view(), "telemetry")

        w.abort_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._current_state == "IDLE", 5.0), w._current_state)

    def test_overview_viewport_and_on_demand_telemetry_and_editor(self) -> None:
        w = self.window
        # Estado padrão: viewport na visão geral, sem telemetria exposta.
        self.assertEqual(w._current_view(), "overview")
        self.assertIs(w.view_stack.currentWidget(), w.overview_page)
        self.assertTrue(w.overview_btn.isChecked())
        self.assertFalse(w.telemetry_btn.isVisible())
        self.assertTrue(w.editor_btn.isEnabled())

        # Visão geral mostra material/aplicação/densidade, processo e preview do ciclo.
        material = w.overview_material_label.text()
        self.assertIn("Liga:", material)
        self.assertIn(w._current_material(), material)
        self.assertIn("Aeronáutica (alumínio)", material)
        self.assertIn("Densidade nominal", material)
        self.assertIn("Perfis cadastrados", material)
        profile = w.current_profile()
        self.assertIsNotNone(profile)
        assert profile is not None
        summary = w.profile_summary.text()
        self.assertIn(profile.name, summary)
        self.assertIn("°C/h", summary)
        self.assertTrue(w.overview_description_label.text().strip())
        self.assertGreater(len(w.overview_plot.points), 0)
        self.assertIn("Curva teórica", w.overview_preview_caption.text())

        # Trocar a liga atualiza o cartão de material (grupo naval e densidade nominal).
        w.geom_material_combo.setCurrentText("Monel_K-500")
        self.app.processEvents()
        material = w.overview_material_label.text()
        self.assertIn("Monel_K-500", material)
        self.assertIn("Naval (ligas marítimas)", material)
        self.assertIn("8440", material)

        # Telemetria só aparece quando há contexto (conexão/execução/dados).
        w.connect_btn.click()
        self.assertTrue(_wait(self.app, lambda: w._connected, 5.0), w.conn_status_label.text())
        self.assertTrue(_wait(self.app, lambda: w.telemetry_btn.isVisible(), 2.0))
        self.assertEqual(w._current_view(), "overview")
        w.telemetry_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_view(), "telemetry")
        self.assertIs(w.view_stack.currentWidget(), w.telemetry_page)
        self.assertTrue(w.telemetry_btn.isChecked())
        self.assertTrue(w.plot.isVisible())

        # Editor acionado por botão; em ciclo ativo fica indisponível e sai de cena.
        w.editor_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_view(), "editor")
        self.assertIs(w.view_stack.currentWidget(), w.editor_page)
        self.assertTrue(w.editor_btn.isChecked())
        try:
            w._current_state = "RAMP"
            w._refresh_controls()
            # Sem processEvents aqui: um sample do worker (IDLE) sobrescreveria o estado sintético.
            self.assertFalse(w.editor_btn.isEnabled())
            self.assertNotEqual(w._current_view(), "editor")
            w._show_view("editor")
            self.assertNotEqual(w._current_view(), "editor")
        finally:
            w._current_state = "IDLE"
            w._refresh_controls()
            self.app.processEvents()

        # Voltar à visão geral restaura o preview e oculta a telemetria da tela.
        w.overview_btn.click()
        self.app.processEvents()
        self.assertEqual(w._current_view(), "overview")
        self.assertIs(w.view_stack.currentWidget(), w.overview_page)
        self.assertTrue(w.overview_btn.isChecked())
        self.assertFalse(w.telemetry_btn.isChecked())

        # Sem conexão e sem dados, a telemetria deixa de ser oferecida.
        w.connect_btn.click()
        self.assertTrue(_wait(self.app, lambda: not w._connected, 5.0), w.conn_status_label.text())
        w.plot.clear()
        w._refresh_view_controls()
        self.app.processEvents()
        self.assertFalse(w.telemetry_btn.isVisible())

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
