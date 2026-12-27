"""Testes da ficha de processo e do relatório de rampas pós-tratamento (opcionais).

Cobre:
* ``forno_app.core.process_sheet``: dados estruturados, durações planejadas,
  escalonamento (diffs), cementação/pré-voo, HTML autocontido escapado e Markdown;
* ``forno_app.core.process_report``: análise de telemetria por ciclo/segmento,
  taxas reais por regressão, patamar na banda, desvios, pausas, falhas, status
  indicativo e renderizadores HTML/Markdown;
* ``forno_app.storage.report_store``: leitura de CSV + rotações + sidecar,
  escrita atômica, nomes/diretórios padrão e erros claros sem gravagem;
* integração opcional na UI (seção recolhida, geração sob demanda com
  ``QFileDialog``, cancelamento, log ativo, rotações, erros e largura mínima).
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from forno_app.core.carburizing import CASE_DEPTH_DISCLAIMER_PT, DEFAULT_PREFLIGHT_ITEMS
from forno_app.core.geometry import WorkpieceSpec
from forno_app.core.process_report import (
    REPORT_METHODOLOGY_PT,
    STATUS_LABELS_PT,
    analyze_telemetry,
    render_ramp_report_html,
    render_ramp_report_markdown,
)
from forno_app.core.process_sheet import (
    SHEET_DISCLAIMER_PT,
    build_process_sheet,
    plan_profile_segments,
    render_process_sheet_html,
    render_process_sheet_markdown,
)
from forno_app.core.profile import Profile
from forno_app.core.profile_scaler import (
    ScalingPolicy,
    format_duration_pt,
    format_hours_minutes,
    scale_profile,
)
from forno_app.storage.report_store import (
    build_ramp_report_from_csv,
    default_process_sheet_path,
    default_ramp_report_path,
    default_reports_dir,
    format_from_path,
    generate_process_sheet_document,
    load_telemetry_csv,
    normalize_format,
    render_report,
    render_sheet,
    rotated_siblings,
    save_process_sheet,
    save_ramp_report,
    slugify,
    write_text_atomic,
)

try:
    from PySide6.QtWidgets import QApplication

    _HAS_QT = True
except Exception:  # pragma: no cover - depende do ambiente
    QApplication = None  # type: ignore[assignment]
    _HAS_QT = False


REPO_ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = REPO_ROOT / "profiles"
CSV_HEADER_LINE = "timestamp_iso,elapsed_s,state,seg_idx,sp_c,pv_c,duty_pct,fault_code"
BASE_TIME = datetime(2026, 1, 15, 8, 0, 0)


# ---------------------------------------------------------------------------
# Auxiliares
# ---------------------------------------------------------------------------
def make_profile(
    *,
    name: str = "Perfil de teste",
    material: str = "SAE_4140",
    description: str = "",
    segments: list[dict] | None = None,
    max_temp_c: float = 1000.0,
) -> Profile:
    data = {
        "schema_version": 2,
        "name": name,
        "description": description,
        "material": material,
        "max_temp_c": max_temp_c,
        "segments": segments
        if segments is not None
        else [
            {
                "name": "Aquecimento e patamar",
                "target_c": 525.0,
                "ramp_rate_c_h": 500.0,
                "soak_min": 60.0,
                "controlled_cooling": False,
                "cooling_rate_c_h": 120.0,
                "cooling_end_c": 60.0,
            }
        ],
    }
    return Profile.from_dict(data)


def report_profile(**overrides) -> Profile:
    """Perfil de 2 segmentos com números redondos para telemetria sintética.

    Seg 0: 25 → 525 °C a 500 °C/h (1 h) + patamar 10 min (600 s).
    Seg 1: 525 → 200 °C a 325 °C/h (1 h) + resfriamento controlado 200 → 20 °C
    a 180 °C/h (1 h).  Duração planejada total: 3h10min = 11 400 s.
    """
    seg0 = {
        "name": "Aquecimento",
        "target_c": 525.0,
        "ramp_rate_c_h": 500.0,
        "soak_min": 10.0,
        "controlled_cooling": False,
        "cooling_rate_c_h": 120.0,
        "cooling_end_c": 60.0,
    }
    seg1 = {
        "name": "Resfriamento controlado",
        "target_c": 200.0,
        "ramp_rate_c_h": 325.0,
        "soak_min": 0.0,
        "controlled_cooling": True,
        "cooling_rate_c_h": 180.0,
        "cooling_end_c": 20.0,
    }
    seg0.update(overrides.pop("seg0", {}))
    seg1.update(overrides.pop("seg1", {}))
    return make_profile(
        name=overrides.pop("name", "Ciclo de teste"),
        material=overrides.pop("material", "SAE_4140"),
        description=overrides.pop("description", "Descrição do ciclo de teste."),
        max_temp_c=overrides.pop("max_temp_c", 900.0),
        segments=[seg0, seg1],
    )


def _row(
    elapsed_s: float,
    state: str,
    seg_idx: int,
    sp_c: float | None,
    pv_c: float | None,
    duty_pct: float | None = 50.0,
    fault_code: str = "",
) -> dict[str, object]:
    stamp = (BASE_TIME + timedelta(seconds=float(elapsed_s))).isoformat()
    return {
        "timestamp_iso": stamp,
        "elapsed_s": elapsed_s,
        "state": state,
        "seg_idx": seg_idx,
        "sp_c": sp_c,
        "pv_c": pv_c,
        "duty_pct": duty_pct,
        "fault_code": fault_code,
    }


def complete_cycle_rows(*, noise: float = 0.5) -> list[dict[str, object]]:
    """Ciclo ideal do ``report_profile``: rampa/patamar/rampa/resfriamento/DONE."""
    rows: list[dict[str, object]] = []
    for t in range(0, 3601, 10):
        temp = 25.0 + 500.0 * (t / 3600.0)
        rows.append(_row(t, "RAMP", 0, temp, temp, 80.0))
    for index, t in enumerate(range(3610, 4201, 10)):
        pv = 525.0 + (noise if index % 2 == 0 else -noise)
        rows.append(_row(t, "SOAK", 0, 525.0, pv, 25.0))
    for t in range(4210, 7801, 10):
        temp = 525.0 - 325.0 * ((t - 4210) / 3600.0)
        rows.append(_row(t, "RAMP", 1, temp, temp, 70.0))
    for t in range(7810, 11401, 10):
        temp = 200.0 - 180.0 * ((t - 7810) / 3600.0)
        rows.append(_row(t, "COOL", 1, temp, temp, 0.0))
    rows.append(_row(11410, "DONE", 1, 20.0, 20.0, 0.0))
    return rows


def cycle_metadata(profile: Profile, *, profile_hash: str = "hash-teste") -> dict[str, object]:
    return {
        "timestamp_iso": "2026-01-15T08:00:00+00:00",
        "profile": {
            "name": profile.name,
            "material": profile.material,
            "schema_version": profile.schema_version,
            "max_temp_c": profile.max_temp_c,
        },
        "workpiece": profile.workpiece.to_dict() if profile.workpiece is not None else None,
        "scaling": {"policy_enabled": False, "diffs": [], "changed_diffs": [], "warnings": []},
        "effective_profile": profile.to_dict(),
        "profile_hash": profile_hash,
    }


def _csv_text(rows: list[dict[str, object]]) -> str:
    lines = [CSV_HEADER_LINE]
    for row in rows:
        lines.append(
            ",".join(str(row.get(column, "")) for column in CSV_HEADER_LINE.split(","))
        )
    return "\n".join(lines) + "\n"


def _wait(app, condition, timeout: float = 10.0, step: float = 0.02) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(step)
    app.processEvents()
    return bool(condition())


# ---------------------------------------------------------------------------
# Ficha de processo
# ---------------------------------------------------------------------------
class ProcessSheetCoreTests(unittest.TestCase):
    def test_plan_segments_durations_controlled_cooling_and_natural_final(self) -> None:
        profile = make_profile(
            segments=[
                {
                    "name": "Rampa com patamar e atraso",
                    "target_c": 525.0,
                    "ramp_rate_c_h": 500.0,  # 25 → 525 = 1 h
                    "soak_min": 10.0,  # 600 s
                    "soak_delay_min": 5.0,  # 300 s
                    "controlled_cooling": False,
                    "cooling_rate_c_h": 120.0,
                    "cooling_end_c": 60.0,
                },
                {
                    "name": "Queda para segundo patamar",
                    "target_c": 200.0,
                    "ramp_rate_c_h": 325.0,  # 525 → 200 = 1 h
                    "soak_min": 0.0,
                    "controlled_cooling": False,
                    "cooling_end_c": 60.0,
                },
                {
                    "name": "Patamar final e resfriamento controlado",
                    "target_c": 200.0,
                    "ramp_rate_c_h": 100.0,  # sem rampa (já está em 200)
                    "soak_min": 15.0,  # 900 s
                    "controlled_cooling": True,
                    "cooling_rate_c_h": 180.0,  # 200 → 20 = 1 h
                    "cooling_end_c": 20.0,
                },
            ]
        )
        plan = plan_profile_segments(profile, 25.0)
        self.assertEqual(len(plan), 3)
        self.assertAlmostEqual(plan[0]["ramp_s"], 3600.0, places=6)
        self.assertAlmostEqual(plan[0]["soak_active_s"], 600.0, places=6)
        self.assertAlmostEqual(plan[0]["soak_delay_s"], 300.0, places=6)
        self.assertAlmostEqual(plan[0]["soak_s"], 900.0, places=6)
        self.assertAlmostEqual(plan[0]["total_s"], 4500.0, places=6)
        self.assertIsNone(plan[0]["cool_s"])
        self.assertAlmostEqual(plan[0]["end_sp_c"], 525.0, places=6)
        self.assertAlmostEqual(plan[1]["ramp_s"], 3600.0, places=6)
        self.assertAlmostEqual(plan[1]["soak_s"], 0.0, places=6)
        self.assertIsNone(plan[1]["cool_s"])
        self.assertAlmostEqual(plan[1]["total_s"], 3600.0, places=6)
        self.assertAlmostEqual(plan[1]["end_sp_c"], 200.0, places=6)
        self.assertAlmostEqual(plan[2]["ramp_s"], 0.0, places=6)
        self.assertAlmostEqual(plan[2]["soak_s"], 900.0, places=6)
        self.assertAlmostEqual(plan[2]["cool_s"], 3600.0, places=6)
        self.assertAlmostEqual(plan[2]["total_s"], 4500.0, places=6)
        self.assertAlmostEqual(plan[2]["ramp_from_c"], 200.0, places=6)
        self.assertEqual(plan[2]["cooling_planned_rate_c_h"], 180.0)
        self.assertFalse(plan[2]["cooling_natural_final"])
        self.assertAlmostEqual(plan[2]["end_sp_c"], 20.0, places=6)

        sheet = build_process_sheet(profile, start_temp_c=25.0, generated_at="2026-01-01T00:00:00+00:00")
        self.assertEqual(len(sheet["segments"]), 3)
        self.assertAlmostEqual(sheet["duration_s"], 4500.0 + 3600.0 + 4500.0, places=6)
        self.assertEqual(sheet["duration_label"], format_duration_pt(sheet["duration_s"]))
        ends = [float(seg["planned_end_s"]) for seg in sheet["segments"]]
        self.assertEqual(ends, sorted(ends))
        self.assertAlmostEqual(ends[-1], sheet["duration_s"], places=6)
        self.assertAlmostEqual(sheet["segments"][0]["planned_soak_s"], 900.0, places=6)  # patamar + atraso
        self.assertAlmostEqual(sheet["segments"][0]["planned_delay_s"], 300.0, places=6)
        self.assertIsNone(sheet["segments"][1]["planned_cool_s"])
        self.assertAlmostEqual(sheet["segments"][2]["planned_cool_s"], 3600.0, places=6)
        self.assertEqual(sheet["profile"]["segment_count"], 3)

        # Último segmento sem resfriamento controlado: resfriamento natural final
        # (não estimado em duração; só registra o setpoint final).
        natural = make_profile(
            segments=[
                {
                    "name": "Têmpera com resfriamento natural final",
                    "target_c": 200.0,
                    "ramp_rate_c_h": 175.0,  # 25 → 200 = 1 h
                    "soak_min": 0.0,
                    "controlled_cooling": False,
                    "cooling_end_c": 60.0,
                }
            ]
        )
        plan_nat = plan_profile_segments(natural, 25.0)
        self.assertAlmostEqual(plan_nat[0]["ramp_s"], 3600.0, places=6)
        self.assertIsNone(plan_nat[0]["cool_s"])
        self.assertTrue(plan_nat[0]["cooling_natural_final"])
        self.assertAlmostEqual(plan_nat[0]["total_s"], 3600.0, places=6)
        self.assertAlmostEqual(plan_nat[0]["end_sp_c"], 60.0, places=6)

    def test_sheet_simple_profile_renders_html_and_markdown_with_escaping(self) -> None:
        profile = make_profile(
            name='Ensaio <A&B> "Ciclo"',
            description="Rampa & patamar <script>alert('x')</script>\nSegunda linha",
            segments=[
                {
                    "name": "Aquecimento <1>",
                    "target_c": 525.0,
                    "ramp_rate_c_h": 500.0,
                    "soak_min": 60.0,
                    "controlled_cooling": False,
                    "cooling_rate_c_h": 120.0,
                    "cooling_end_c": 60.0,
                }
            ],
        )
        original = copy.deepcopy(profile.to_dict())
        sheet = build_process_sheet(
            profile,
            start_temp_c=25.0,
            generated_at="2026-01-01T12:00:00+00:00",
            operator='Operador <b>&</b>',
            lot="Lote | 01\nlinha 2",
            notes="Usar EPI <b>obrigatório</b>\nconferir termopar",
        )
        # Não altera o perfil original.
        self.assertEqual(profile.to_dict(), original)
        self.assertEqual(sheet["document"], "ficha_processo")
        self.assertEqual(sheet["schema_version"], 1)
        self.assertEqual(sheet["operator"], "Operador <b>&</b>")
        self.assertEqual(sheet["lot"], "Lote | 01\nlinha 2")
        self.assertAlmostEqual(sheet["duration_s"], 7200.0, places=6)  # 1 h rampa + 1 h patamar
        self.assertEqual(sheet["duration_label"], "2h")
        self.assertFalse(sheet["carburizing"]["enabled"])
        self.assertIsNone(sheet["workpiece"])
        self.assertIn("Escalonamento por geometria/massa desligado", sheet["scaling"]["note"])
        self.assertEqual(sheet["warnings"], [])
        self.assertIn("safety", sheet)
        self.assertIn("load_tuning", sheet)
        seg = sheet["segments"][0]
        self.assertEqual(seg["index"], 1)
        self.assertAlmostEqual(seg["planned_ramp_s"], 3600.0, places=6)
        self.assertAlmostEqual(seg["planned_soak_s"], 3600.0, places=6)
        self.assertAlmostEqual(seg["planned_total_s"], 7200.0, places=6)
        self.assertAlmostEqual(seg["soak_tolerance_c"], 3.0, places=6)

        html = render_process_sheet_html(sheet)
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("lang='pt-BR'", html)
        self.assertIn("<meta charset='utf-8'>", html)
        self.assertIn("@page", html)
        self.assertIn("size: A4", html)
        self.assertIn("Ficha de processo", html)
        self.assertIn("Ensaio &lt;A&amp;B&gt; &quot;Ciclo&quot;", html)
        self.assertIn("Aquecimento &lt;1&gt;", html)
        self.assertIn("&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertIn("Operador &lt;b&gt;&amp;&lt;/b&gt;", html)
        self.assertIn("Usar EPI &lt;b&gt;obrigatório&lt;/b&gt;", html)
        self.assertIn("Lote | 01", html)
        self.assertIn("2h", html)
        self.assertIn(SHEET_DISCLAIMER_PT, html)
        self.assertIn("FAULT", html)
        self.assertIn("<b>Executante</b>", html)
        self.assertIn("<b>Revisor</b>", html)
        self.assertIn("<b>Supervisor</b>", html)
        self.assertIn("não informado", html)

        md = render_process_sheet_markdown(sheet)
        self.assertTrue(md.startswith("# Ficha de processo — Ensaio <A&B>"))
        self.assertIn("## Etapas do processo", md)
        self.assertIn("| # | Etapa | Alvo (°C)", md)
        self.assertIn("Aquecimento <1>", md)
        self.assertIn("Lote | 01", md)
        self.assertIn("Usar EPI <b>obrigatório</b>", md)
        self.assertIn(SHEET_DISCLAIMER_PT, md)
        self.assertIn("Executante (Operador <b>&</b>)", md)
        self.assertIn("Revisor (não informado)", md)
        self.assertIn("Supervisor (não informado)", md)

    def test_sheet_with_workpiece_scaling_diffs_and_warnings(self) -> None:
        base = Profile.from_dict(
            json.loads(
                (PROFILES_DIR / "sae4140_tempera_oleo_eixo_escalonado.json").read_text(
                    encoding="utf-8"
                )
            )
        )
        configured = copy.deepcopy(base)
        configured.workpiece = WorkpieceSpec(
            material_liga="SAE_4140",
            geometria="cilindro_solido",
            diametro_mm=100.0,
            comprimento_mm=600.0,
            densidade_kg_m3=7850.0,
        )
        policy = copy.deepcopy(configured.scaling_policy) or ScalingPolicy()
        policy.enabled = True
        configured.scaling_policy = policy
        result = scale_profile(configured)
        self.assertTrue(result.changed_diffs)
        self.assertEqual(sorted(result.adjusted_segments), [0, 1])

        sheet = build_process_sheet(base, result=result, start_temp_c=25.0)
        self.assertIsNotNone(sheet["workpiece"])
        wp = sheet["workpiece"]
        assert wp is not None
        self.assertAlmostEqual(wp["mass_kg"], configured.workpiece.massa_efetiva_kg, places=6)
        self.assertAlmostEqual(wp["section_mm"], 50.0, places=6)
        self.assertAlmostEqual(wp["section_in"], 50.0 / 25.4, places=5)
        self.assertEqual(wp["geometry"], "cilindro_solido")
        self.assertIn("Cilindro sólido", wp["geometry_label"])
        self.assertFalse(wp["mass_overridden"])
        self.assertIn("SAE_4140", wp["summary_pt"])
        self.assertTrue(sheet["scaling"]["policy_enabled"])
        self.assertEqual(len(sheet["scaling"]["changed_diffs"]), len(result.changed_diffs))
        self.assertIn(
            "Escalonamento ativo", sheet["scaling"]["note"]
        )
        self.assertTrue(all(seg["adjusted"] for seg in sheet["segments"]))
        # Aviso de têmpera repetido é deduplicado e o alerta de meio aparece.
        self.assertTrue(sheet["warnings"])
        self.assertIn(sheet["scaling"]["quench_alert"], sheet["warnings"])
        self.assertEqual(sheet["scaling"]["quench_medium"], "oleo_aquecido_agitado")
        changed = sheet["scaling"]["changed_diffs"][0]
        self.assertIn("segment_index", changed)
        self.assertIn("base_value", changed)
        self.assertIn("adjusted_value", changed)
        self.assertTrue(changed["changed"])

        html = render_process_sheet_html(sheet)
        self.assertIn("Ajustes pela geometria/massa", html)
        self.assertIn("class='adjusted'", html)
        self.assertIn("ajustado", html)
        self.assertIn("Seção crítica", html)
        self.assertIn("Cilindro sólido", html)
        self.assertIn("Origem", html)
        self.assertIn("Avisos", html)
        md = render_process_sheet_markdown(sheet)
        self.assertIn("### Ajustes pela geometria/massa", md)
        self.assertIn("(ajustado)", md)
        self.assertIn("**Peça:**", md)

    def test_sheet_carburizing_block_and_preflight(self) -> None:
        profile = Profile.from_dict(
            json.loads(
                (PROFILES_DIR / "sae1020_cementacao_caixa.json").read_text(encoding="utf-8")
            )
        )
        self.assertTrue(profile.is_carburizing)
        sheet = build_process_sheet(profile, start_temp_c=25.0)
        carb = sheet["carburizing"]
        self.assertTrue(carb["enabled"])
        self.assertTrue(carb["box_seal_required"])
        self.assertGreater(carb["case_depth_estimate_mm"], 0.0)
        self.assertAlmostEqual(carb["case_depth_target_mm"], 0.9, places=6)
        self.assertEqual(carb["disclaimer"], CASE_DEPTH_DISCLAIMER_PT)
        self.assertEqual(carb["preflight_items"], list(profile.carburizing.preflight_items))
        self.assertTrue(all(item in carb["preflight_items"] for item in DEFAULT_PREFLIGHT_ITEMS))
        # 2 segmentos no perfil: 25→900 (875/150 h) + 6 h de patamar.
        plan = plan_profile_segments(profile, 25.0)
        self.assertAlmostEqual(plan[0]["ramp_s"], 875.0 / 150.0 * 3600.0, places=4)
        self.assertAlmostEqual(plan[1]["soak_s"], 360.0 * 60.0, places=4)
        self.assertAlmostEqual(sheet["duration_s"], plan[0]["total_s"] + plan[1]["total_s"], places=4)

        html = render_process_sheet_html(sheet)
        self.assertIn("Ciclo de cementação em caixa / processo longo", html)
        self.assertIn(CASE_DEPTH_DISCLAIMER_PT, html)
        self.assertIn("Checklist de pré-voo", html)
        self.assertIn("Vedação da caixa exige confirmação manual", html)
        for item in DEFAULT_PREFLIGHT_ITEMS:
            self.assertIn(item, html)
        md = render_process_sheet_markdown(sheet)
        self.assertIn("> **Ciclo de cementação em caixa / processo longo.**", md)
        self.assertIn("> **Checklist de pré-voo:**", md)
        self.assertIn(f"> - {DEFAULT_PREFLIGHT_ITEMS[0]}", md)
        self.assertIn("Camada estimada (indicativa)", md)

    def test_sheet_handles_nan_and_missing_values_in_renderers(self) -> None:
        profile = make_profile()
        sheet = build_process_sheet(profile)
        # Simula dados ausentes/NaN sem quebrar a renderização.
        sheet["workpiece"] = None
        sheet["load_tuning"]["kp"] = float("nan")
        sheet["safety"]["load_scale_factor"] = float("inf")
        sheet["carburizing"]["enabled"] = True
        sheet["carburizing"]["case_depth_estimate_mm"] = float("nan")
        html = render_process_sheet_html(sheet)
        md = render_process_sheet_markdown(sheet)
        self.assertIn("—", html)
        self.assertIn("—", md)
        self.assertNotIn(">nan<", html)
        self.assertNotIn(">inf<", html)


# ---------------------------------------------------------------------------
# Relatório de rampas
# ---------------------------------------------------------------------------
class ProcessReportCoreTests(unittest.TestCase):
    def test_duration_formatting_in_hours_and_minutes(self) -> None:
        self.assertEqual(format_duration_pt(5400.0), "1h30min")
        self.assertEqual(format_duration_pt(7200.0), "2h")
        self.assertEqual(format_duration_pt(2700.0), "45min")
        self.assertEqual(format_duration_pt(90.0), "1min30s")
        self.assertEqual(format_duration_pt(45.0), "45 s")
        self.assertEqual(format_duration_pt(float("nan")), "—")
        self.assertEqual(format_hours_minutes(5400.0), "1h30min")
        self.assertEqual(format_hours_minutes(7200.0), "2h")
        self.assertEqual(format_hours_minutes(600.0), "10min")
        self.assertEqual(format_hours_minutes(0.0, zero="0h"), "0h")
        # Eixo do gráfico: nada de decimal em horas (ex.: 1.5h).
        from forno_app.ui.plot import _axis_time

        self.assertEqual(_axis_time(5400.0, 7200.0), "1h30min")
        self.assertEqual(_axis_time(3600.0, 7200.0), "1h")
        self.assertEqual(_axis_time(0.0, 7200.0), "0h")
        self.assertFalse(_axis_time(5400.0, 7200.0).endswith("5h"))

    def test_complete_cycle_ok_metrics_and_renderers(self) -> None:
        profile = report_profile()
        rows = complete_cycle_rows()
        report = analyze_telemetry(rows, profile=profile, source_name="ciclo_ok.csv")
        summary = report["summary"]
        self.assertEqual(report["document"], "relatorio_rampas")
        self.assertEqual(report["cycle_count"], 1)
        self.assertEqual(report["cycle_number"], 1)
        self.assertEqual(report["profile"]["name"], profile.name)
        self.assertEqual(report["profile"]["material"], profile.material)
        self.assertTrue(report["profile"]["planned_available"])
        self.assertEqual(report["invalid_rows_skipped"], 0)
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["status_label"], STATUS_LABELS_PT["ok"])
        self.assertTrue(summary["completed"])
        self.assertEqual(summary["final_state"], "DONE")
        self.assertEqual(summary["sample_count"], len(rows))
        self.assertAlmostEqual(summary["duration_s"], 11410.0, places=6)
        self.assertAlmostEqual(summary["planned_duration_s"], 11400.0, places=6)
        self.assertEqual(summary["planned_duration_label"], "3h10min")
        self.assertAlmostEqual(summary["duration_delta_s"], 10.0, places=6)
        self.assertAlmostEqual(summary["duration_ratio_pct"], 100.0 * 11410.0 / 11400.0, places=5)
        self.assertEqual(summary["faults_count"], 0)
        self.assertEqual(summary["fault_codes"], [])
        self.assertAlmostEqual(summary["max_abs_dev_c"], 0.5, places=6)
        self.assertEqual(summary["max_abs_dev_state"], "SOAK")
        self.assertAlmostEqual(summary["pv_min_c"], 20.0, places=6)
        self.assertAlmostEqual(summary["pv_max_c"], 525.5, places=6)
        self.assertAlmostEqual(summary["mean_duty_pct"], (80.0 * 361 + 25.0 * 60 + 70.0 * 360 + 0.0 * 360 + 0.0) / len(rows), places=4)
        self.assertEqual(summary["max_duty_pct"], 80.0)
        self.assertTrue(summary["reasons"])
        self.assertIn("DONE sem desvios relevantes", summary["reasons"][0])

        states = {item["state"]: item for item in report["states"]}
        self.assertEqual(states["RAMP"]["samples"], 361 + 360)
        self.assertAlmostEqual(states["SOAK"]["duration_s"], 600.0, places=6)
        self.assertAlmostEqual(states["COOL"]["duration_s"], 3600.0, places=6)
        self.assertEqual(states["DONE"]["samples"], 1)
        self.assertAlmostEqual(states["RAMP"]["duration_s"], 3610.0 + 3600.0, places=6)

        self.assertEqual(len(report["segments"]), 2)
        seg0, seg1 = report["segments"]
        self.assertEqual(seg0["index"], 1)
        self.assertEqual(seg0["name"], "Aquecimento")
        self.assertEqual(seg0["status"], "ok")
        self.assertTrue(seg0["planned_available"])
        self.assertAlmostEqual(seg0["ramp_pv_rate_c_h"], 500.0, places=4)
        self.assertAlmostEqual(seg0["ramp_sp_rate_c_h"], 500.0, places=4)
        self.assertAlmostEqual(seg0["ramp_planned_rate_c_h"], 500.0, places=6)
        self.assertAlmostEqual(seg0["ramp_rate_ratio_pct"], 100.0, places=4)
        self.assertAlmostEqual(seg0["ramp_duration_s"], 3610.0, places=6)
        self.assertAlmostEqual(seg0["planned_ramp_s"], 3600.0, places=6)
        self.assertAlmostEqual(seg0["soak_duration_s"], 600.0, places=6)
        self.assertAlmostEqual(seg0["planned_soak_s"], 600.0, places=6)
        self.assertAlmostEqual(seg0["planned_soak_active_s"], 600.0, places=6)
        self.assertAlmostEqual(seg0["soak_in_band_s"], 600.0, places=6)
        self.assertAlmostEqual(seg0["soak_in_band_pct"], 100.0, places=6)
        self.assertAlmostEqual(seg0["soak_max_abs_dev_c"], 0.5, places=6)
        self.assertAlmostEqual(seg0["soak_tolerance_c"], 3.0, places=6)
        self.assertEqual(seg0["hold_duration_s"], 0.0)
        self.assertEqual(seg0["fault_codes"], [])
        self.assertEqual(seg0["states"], ["RAMP", "SOAK"])

        self.assertEqual(seg1["index"], 2)
        self.assertEqual(seg1["name"], "Resfriamento controlado")
        self.assertEqual(seg1["status"], "ok")
        self.assertAlmostEqual(seg1["ramp_pv_rate_c_h"], -325.0, places=4)
        self.assertAlmostEqual(seg1["ramp_rate_ratio_pct"], 100.0, places=4)
        self.assertAlmostEqual(seg1["soak_duration_s"], 0.0, places=6)
        self.assertIsNone(seg1["soak_in_band_pct"])
        self.assertTrue(seg1["cooling_controlled"])
        self.assertFalse(seg1["cooling_natural_final"])
        self.assertAlmostEqual(seg1["cool_planned_rate_c_h"], 180.0, places=6)
        self.assertAlmostEqual(seg1["cool_pv_rate_c_h"], -180.0, places=4)
        self.assertAlmostEqual(seg1["cool_sp_rate_c_h"], -180.0, places=4)
        self.assertAlmostEqual(seg1["cool_rate_ratio_pct"], 100.0, places=4)
        self.assertAlmostEqual(seg1["cool_duration_s"], 3600.0, places=6)
        self.assertAlmostEqual(seg1["planned_cool_s"], 3600.0, places=6)
        self.assertEqual(seg1["states"], ["RAMP", "COOL", "DONE"])
        self.assertEqual(seg1["target_c"], 200.0)

        html = render_ramp_report_html(report)
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("Relatório de rampas pós-tratamento", html)
        self.assertIn("OK (indicativo)", html)
        self.assertIn("Tempo por estado", html)
        self.assertIn("Resumo por segmento", html)
        self.assertIn("Detalhamento por segmento", html)
        self.assertIn("Aquecimento", html)
        self.assertIn("Resfriamento controlado", html)
        self.assertIn("3h10min", html)
        self.assertIn(REPORT_METHODOLOGY_PT, html)
        self.assertNotIn("Eventos de falha", html)
        md = render_ramp_report_markdown(report)
        self.assertTrue(md.startswith("# Relatório de rampas pós-tratamento"))
        self.assertIn("## Status geral: OK (indicativo)", md)
        self.assertIn("| Estado | Amostras | Tempo | % da duração |", md)
        self.assertIn("| Seg | Etapa / alvo | Status |", md)
        self.assertIn("### Segmento 1 — Aquecimento", md)
        self.assertIn(REPORT_METHODOLOGY_PT, md)
        self.assertNotIn("## Eventos de falha", md)

    def test_attention_on_out_of_band_soak_desvio_hold_and_escape(self) -> None:
        profile = report_profile(
            name='Ciclo <A&B> "Atenção"',
            description="Descrição <b>com marcação</b>",
            seg0={
                "soak_tolerance_c": 2.0,
                "deviation_warn_c": 10.0,
                "soak_strategy": "accumulated_soak",
            },
        )
        rows: list[dict[str, object]] = []
        for t in range(0, 3601, 30):
            sp = 25.0 + 500.0 * (t / 3600.0)
            # Rampa real a 250 °C/h (50% da planejada) e bem abaixo do SP.
            pv = 25.0 + 250.0 * (t / 3600.0)
            rows.append(_row(t, "RAMP", 0, sp, pv, 90.0))
        # Patamar: metade dentro da banda de 2 °C, metade fora (7 °C) + HOLD.
        for index, t in enumerate(range(3610, 4081, 30)):
            pv = 525.0 + (1.0 if index % 2 == 0 else 7.0)
            state = "SOAK" if t < 3900 else "HOLD"
            rows.append(_row(t, state, 0, 525.0, pv, 10.0))
        rows.append(_row(4200, "DONE", 0, 525.0, 525.0, 0.0))
        rows.append({"timestamp_iso": "bad", "elapsed_s": "abc"})  # inválida

        report = analyze_telemetry(rows, profile=profile, tolerance_c=3.0)
        self.assertEqual(report["invalid_rows_skipped"], 1)
        summary = report["summary"]
        self.assertEqual(summary["status"], "atencao")
        self.assertEqual(summary["status_label"], STATUS_LABELS_PT["atencao"])
        self.assertTrue(summary["completed"])
        self.assertEqual(len(report["segments"]), 1)
        seg = report["segments"][0]
        self.assertEqual(seg["status"], "atencao")
        self.assertAlmostEqual(seg["soak_tolerance_c"], 2.0, places=6)  # usa a do perfil
        self.assertEqual(seg["soak_strategy"], "accumulated_soak")
        self.assertAlmostEqual(seg["soak_max_abs_dev_c"], 7.0, places=6)
        self.assertGreater(seg["hold_duration_s"], 0.0)
        self.assertLess(seg["soak_in_band_pct"], 95.0)
        reasons = " | ".join(seg["reasons"])
        self.assertIn("Patamar dentro da banda", reasons)
        self.assertIn("Pausa/HOLD", reasons)
        self.assertIn("Desvio máximo", reasons)
        self.assertIn("Taxa real de rampa", reasons)
        overall = " | ".join(summary["reasons"])
        self.assertIn("Seg 1:", overall)

        html = render_ramp_report_html(report)
        self.assertIn("Ciclo &lt;A&amp;B&gt; &quot;Atenção&quot;", html)
        self.assertIn("Descrição &lt;b&gt;com marcação&lt;/b&gt;", html)
        self.assertNotIn("<b>com marcação</b>", html)
        self.assertIn("Atenção", html)
        self.assertIn("badge warn", html)
        md = render_ramp_report_markdown(report)
        self.assertIn("Atenção", md)
        self.assertIn("Resumo por segmento", md)
        self.assertIn("Descrição <b>com marcação</b>", md)

    def test_fault_events_grouped_and_overall_fault(self) -> None:
        profile = report_profile()
        rows: list[dict[str, object]] = []
        for t in range(0, 1201, 30):
            temp = 25.0 + 500.0 * (t / 3600.0)
            rows.append(_row(t, "RAMP", 0, temp, temp - 5.0, 80.0))
        # Falha sustentada: mesmo código em várias linhas seguidas = 1 evento.
        rows.append(_row(1230, "FAULT", 0, 100.0, 950.0, 0.0, fault_code="E_OVERTEMP"))
        rows.append(_row(1260, "FAULT", 0, 100.0, 951.0, 0.0, fault_code="E_OVERTEMP"))
        rows.append(_row(1290, "FAULT", 1, 100.0, 952.0, 0.0, fault_code="E_SENSOR"))
        rows.append(_row(1320, "FAULT", 1, 100.0, 952.0, 0.0, fault_code="E_SENSOR"))
        rows.append(_row(1350, "IDLE", 1, 100.0, 900.0, 0.0, fault_code=""))

        report = analyze_telemetry(rows, profile=profile)
        summary = report["summary"]
        self.assertEqual(summary["status"], "falha")
        self.assertEqual(summary["status_label"], STATUS_LABELS_PT["falha"])
        self.assertFalse(summary["completed"])
        self.assertEqual(summary["final_state"], "IDLE")
        self.assertEqual(summary["faults_count"], 2)
        self.assertEqual(summary["fault_codes"], ["E_OVERTEMP", "E_SENSOR"])
        self.assertEqual([f["code"] for f in report["faults"]], ["E_OVERTEMP", "E_SENSOR"])
        self.assertEqual(report["faults"][0]["elapsed_s"], 1230.0)
        self.assertIn("E_OVERTEMP", " ".join(summary["reasons"]))
        faulty = [seg for seg in report["segments"] if seg["seg_idx"] in (0, 1)]
        self.assertTrue(faulty)
        self.assertTrue(all(seg["status"] == "falha" for seg in faulty))
        self.assertIn("E_OVERTEMP", report["segments"][0]["fault_codes"])
        self.assertIn("E_SENSOR", report["segments"][1]["fault_codes"])
        # Linha IDLE sem código não gera novo evento nem apaga o histórico.
        self.assertEqual(len(report["faults"]), 2)

        html = render_ramp_report_html(report)
        self.assertIn("Eventos de falha", html)
        self.assertIn("E_OVERTEMP", html)
        self.assertIn("E_SENSOR", html)
        self.assertIn("badge danger", html)
        md = render_ramp_report_markdown(report)
        self.assertIn("## Eventos de falha", md)
        self.assertIn("E_OVERTEMP", md)

    def test_fault_state_without_code_still_fault(self) -> None:
        rows = [
            _row(0, "RAMP", 0, 25.0, 25.0),
            _row(60, "RAMP", 0, 525.0, 400.0),
            _row(120, "FAULT", 0, 525.0, 400.0, 0.0, fault_code=""),
            _row(180, "FAULT", 0, 525.0, 400.0, 0.0, fault_code=""),
        ]
        report = analyze_telemetry(rows)
        self.assertEqual(report["summary"]["status"], "falha")
        self.assertEqual(report["summary"]["faults_count"], 0)
        self.assertEqual(report["summary"]["fault_codes"], ["FAULT"])
        self.assertEqual(report["segments"][0]["status"], "falha")
        self.assertIn("FAULT", " ".join(report["segments"][0]["reasons"]))
        self.assertIn("FAULT", " ".join(report["summary"]["reasons"]))
        # Sem perfil planejado: ainda renderiza e informa ausência de plano.
        self.assertFalse(report["profile"]["planned_available"])
        html = render_ramp_report_html(report)
        self.assertIn("sem perfil planejado nos metadados", html)
        self.assertIn("badge danger", html)

    def test_incomplete_cycle_when_final_state_not_done(self) -> None:
        rows = [
            _row(0, "RAMP", 0, 25.0, 25.0),
            _row(60, "RAMP", 0, 80.0, 78.0),
            _row(120, "RAMP", 0, 130.0, 128.0),
        ]
        report = analyze_telemetry(rows, profile=report_profile())
        summary = report["summary"]
        self.assertEqual(summary["status"], "incompleto")
        self.assertEqual(summary["status_label"], STATUS_LABELS_PT["incompleto"])
        self.assertFalse(summary["completed"])
        self.assertEqual(summary["final_state"], "RAMP")
        self.assertIn("Ciclo não concluído", summary["reasons"][0])
        self.assertIn("RAMP", summary["reasons"][0])
        html = render_ramp_report_html(report)
        self.assertIn("Incompleto", html)
        self.assertIn("badge warn", html)
        md = render_ramp_report_markdown(report)
        self.assertIn("## Status geral: Incompleto", md)

    def test_multiple_cycles_split_by_elapsed_reset_and_cycle_index(self) -> None:
        profile = report_profile(name="Ciclo multi")
        cycle2 = complete_cycle_rows(noise=0.5)
        cycle1 = [
            _row(0, "RAMP", 0, 25.0, 25.0, 80.0),
            _row(60, "RAMP", 0, 100.0, 98.0, 80.0),
            _row(120, "FAULT", 0, 100.0, 300.0, 0.0, fault_code="E_TERMOPAR"),
        ]
        rows = cycle1 + cycle2

        latest = analyze_telemetry(rows, profile=profile)
        self.assertEqual(latest["cycle_count"], 2)
        self.assertEqual(latest["cycle_index"], 1)
        self.assertEqual(latest["cycle_number"], 2)
        self.assertEqual(latest["summary"]["sample_count"], len(cycle2))
        self.assertEqual(latest["summary"]["status"], "ok")
        self.assertEqual(latest["summary"]["faults_count"], 0)
        self.assertAlmostEqual(latest["summary"]["duration_s"], 11410.0, places=6)
        self.assertEqual(latest["summary"]["started_at"], cycle2[0]["timestamp_iso"])

        first = analyze_telemetry(rows, profile=profile, cycle_index=0)
        self.assertEqual(first["cycle_number"], 1)
        self.assertEqual(first["summary"]["sample_count"], 3)
        self.assertEqual(first["summary"]["status"], "falha")
        self.assertEqual(first["summary"]["fault_codes"], ["E_TERMOPAR"])
        self.assertAlmostEqual(first["summary"]["duration_s"], 120.0, places=6)

        negative = analyze_telemetry(rows, profile=profile, cycle_index=-2)
        self.assertEqual(negative["cycle_number"], 1)
        self.assertEqual(negative["summary"]["fault_codes"], ["E_TERMOPAR"])

        with self.assertRaises(ValueError) as ctx:
            analyze_telemetry(rows, profile=profile, cycle_index=2)
        self.assertIn("fora da faixa", str(ctx.exception))
        with self.assertRaises(ValueError):
            analyze_telemetry(rows, profile=profile, cycle_index="x")  # type: ignore[arg-type]

    def test_non_decreasing_elapsed_stays_one_cycle_and_invalid_rows_skipped(self) -> None:
        rows = [
            {"elapsed_s": 0, "state": "RAMP", "seg_idx": 0, "sp_c": 25, "pv_c": 25},
            {"elapsed_s": "nan", "state": "RAMP", "seg_idx": 0, "sp_c": 25, "pv_c": 25},
            {"elapsed_s": None, "state": "RAMP", "seg_idx": 0, "sp_c": 25, "pv_c": 25},
            {"elapsed_s": 60, "state": "RAMP", "seg_idx": 0, "sp_c": 60, "pv_c": 58},
            {"elapsed_s": 60, "state": "RAMP", "seg_idx": 0, "sp_c": 60, "pv_c": 59},
            {"elapsed_s": 120, "state": "done", "seg_idx": 0, "sp_c": 60, "pv_c": 60},
        ]
        report = analyze_telemetry(rows)
        self.assertEqual(report["cycle_count"], 1)
        self.assertEqual(report["invalid_rows_skipped"], 2)
        self.assertEqual(report["summary"]["sample_count"], 4)
        self.assertEqual(report["summary"]["final_state"], "DONE")
        self.assertEqual(report["summary"]["status"], "ok")
        self.assertAlmostEqual(report["summary"]["duration_s"], 120.0, places=6)

    def test_empty_or_all_invalid_rows_raise_value_error(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            analyze_telemetry([])
        self.assertIn("sem amostras", str(ctx.exception))
        with self.assertRaises(ValueError):
            analyze_telemetry(
                [
                    {"elapsed_s": "nan"},
                    {"elapsed_s": None},
                    {"elapsed_s": "abc"},
                    {"timestamp_iso": "2026-01-01T00:00:00"},
                ]
            )
        with self.assertRaises(TypeError):
            analyze_telemetry([{"elapsed_s": 1}], profile="não é perfil")  # type: ignore[arg-type]

    def test_missing_optional_columns_render_with_placeholders(self) -> None:
        rows = [
            {"elapsed_s": 0, "state": "RAMP", "seg_idx": 0, "sp_c": None, "pv_c": None, "duty_pct": None},
            {"elapsed_s": 60, "state": "RAMP", "seg_idx": 0, "sp_c": None, "pv_c": None, "duty_pct": "nan"},
            {"elapsed_s": 120, "state": "DONE", "seg_idx": 0, "sp_c": None, "pv_c": None, "duty_pct": None},
        ]
        report = analyze_telemetry(rows)
        summary = report["summary"]
        self.assertEqual(summary["status"], "ok")  # DONE, sem perfil planejado, sem desvio
        self.assertIsNone(summary["pv_min_c"])
        self.assertIsNone(summary["max_abs_dev_c"])
        self.assertIsNone(summary["mean_duty_pct"])
        self.assertIsNone(report["segments"][0]["ramp_pv_rate_c_h"])
        self.assertIsNone(report["segments"][0]["ramp_rate_ratio_pct"])
        html = render_ramp_report_html(report)
        self.assertIn("—", html)
        self.assertIn("sem perfil planejado nos metadados", html)
        md = render_ramp_report_markdown(report)
        self.assertIn("—", md)

    def test_metadata_effective_profile_workpiece_and_mismatch_warning(self) -> None:
        configured = copy.deepcopy(report_profile(name="Ciclo com peça"))
        configured.workpiece = WorkpieceSpec(
            material_liga="SAE_4140",
            geometria="cilindro_solido",
            diametro_mm=60.0,
            comprimento_mm=300.0,
            densidade_kg_m3=7850.0,
        )
        meta = {"cycles": [cycle_metadata(configured, profile_hash="abc123")]}
        rows = complete_cycle_rows()
        report = analyze_telemetry(rows, metadata=meta)
        self.assertTrue(report["profile"]["planned_available"])
        self.assertEqual(report["profile"]["name"], configured.name)
        self.assertEqual(report["profile"]["material"], "SAE_4140")
        self.assertEqual(report["profile"]["profile_hash"], "abc123")
        self.assertIn("SAE_4140", report["profile"]["workpiece_summary"])
        self.assertAlmostEqual(report["summary"]["planned_duration_s"], 11400.0, places=6)
        self.assertEqual(report["summary"]["status"], "ok")
        self.assertEqual(report["warnings"], [])

        # Metadados com quantidade diferente de ciclos geram aviso, não falha.
        rows_two = rows[:5] + complete_cycle_rows()
        mismatch = analyze_telemetry(rows_two, metadata=meta)
        self.assertEqual(mismatch["cycle_count"], 2)
        self.assertTrue(any("1 ciclo(s)" in w for w in mismatch["warnings"]))
        html = render_ramp_report_html(mismatch)
        self.assertIn("Avisos", html)
        md = render_ramp_report_markdown(mismatch)
        self.assertIn("## Avisos", md)

        # Metadados de perfil inválido são ignorados com aviso.
        bad_meta = {"cycles": [cycle_metadata(configured) | {"effective_profile": {"name": "x", "segments": "ruim"}}]}
        fallback = analyze_telemetry(rows, metadata=bad_meta)
        self.assertFalse(fallback["profile"]["planned_available"])
        self.assertTrue(any("Perfil efetivo dos metadados ignorado" in w for w in fallback["warnings"]))


# ---------------------------------------------------------------------------
# Armazenamento e leitura de CSV/rotações/sidecar
# ---------------------------------------------------------------------------
class ReportStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.logs = self.root / "logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.profile = report_profile()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_default_paths_slugs_and_formats(self) -> None:
        self.assertEqual(default_reports_dir(self.logs), self.root / "reports")
        self.assertEqual(normalize_format("HTML"), "html")
        self.assertEqual(normalize_format(".md"), "md")
        self.assertEqual(normalize_format("markdown"), "md")
        with self.assertRaises(ValueError):
            normalize_format("pdf")
        self.assertEqual(slugify("Cementação SAE 1020 — ciclo longo"), "cementacao_sae_1020_ciclo_longo")
        self.assertEqual(slugify("   "), "processo")
        self.assertLessEqual(len(slugify("x" * 200, max_len=20)), 20)

        stamp = datetime(2026, 2, 3, 4, 5, 6)
        sheet_html = default_process_sheet_path(self.profile, fmt="html", reports_dir=self.root / "reports", stamp=stamp)
        self.assertEqual(sheet_html.name, "ficha_processo_ciclo_de_teste_20260203_040506.html")
        sheet_md = default_process_sheet_path(self.profile.name, fmt="md", reports_dir=self.root / "reports", stamp=stamp)
        self.assertEqual(sheet_md.suffix, ".md")
        self.assertIn("ciclo_de_teste", sheet_md.name)

        base_csv = self.logs / "forno_20260203_040506.csv"
        report_path = default_ramp_report_path(base_csv, fmt="md", reports_dir=self.root / "reports", stamp=stamp)
        self.assertEqual(report_path.name, "relatorio_rampas_forno_20260203_040506_20260203_040506.md")
        rotated = self.logs / "forno_20260203_040506.rot0003.csv"
        report_from_rot = default_ramp_report_path(rotated, fmt="html", reports_dir=self.root / "reports", stamp=stamp)
        self.assertEqual(report_path.with_suffix(".html").name, report_from_rot.name)
        self.assertEqual(format_from_path("a.html"), "html")
        self.assertEqual(format_from_path("a.MD"), "md")
        self.assertEqual(format_from_path("a.txt", default="md"), "md")

    def test_write_text_atomic_creates_dirs_overwrites_and_cleans_tmp(self) -> None:
        target = self.root / "a" / "b" / "doc.md"
        saved = write_text_atomic(target, "conteúdo ção\n")
        self.assertEqual(saved, target)
        self.assertEqual(target.read_text(encoding="utf-8"), "conteúdo ção\n")
        self.assertEqual([p.name for p in target.parent.iterdir()], ["doc.md"])
        write_text_atomic(target, "novo\n")
        self.assertEqual(target.read_text(encoding="utf-8"), "novo\n")
        self.assertEqual(sorted(p.name for p in target.parent.iterdir()), ["doc.md"])

        with self.assertRaises(IsADirectoryError):
            write_text_atomic(target.parent, "x")
        self.assertTrue(target.parent.is_dir())

        # Falha no replace preserva o arquivo anterior e remove o temporário.
        with patch("forno_app.storage.report_store.os.replace", side_effect=OSError("disco cheio")):
            with self.assertRaises(OSError):
                write_text_atomic(target, "conteúdo novo")
        self.assertEqual(target.read_text(encoding="utf-8"), "novo\n")
        self.assertEqual(sorted(p.name for p in target.parent.iterdir()), ["doc.md"])

    def test_save_and_render_documents_by_format(self) -> None:
        sheet = build_process_sheet(self.profile)
        report = analyze_telemetry(complete_cycle_rows(), profile=self.profile)
        self.assertIn("Ficha de processo", render_sheet(sheet, "html"))
        self.assertTrue(render_sheet(sheet, "md").startswith("# Ficha de processo"))
        self.assertIn("Relatório de rampas", render_report(report, "html"))
        self.assertTrue(render_report(report, "md").startswith("# Relatório de rampas"))

        html_path = save_process_sheet(sheet, self.root / "docs" / "ficha.html")
        self.assertEqual(html_path.suffix, ".html")
        self.assertIn("<!DOCTYPE html>", html_path.read_text(encoding="utf-8"))
        md_path = save_process_sheet(sheet, self.root / "docs" / "ficha.md")
        self.assertTrue(md_path.read_text(encoding="utf-8").startswith("# Ficha de processo"))
        # fmt explícito prevalece sobre a extensão.
        forced = save_process_sheet(sheet, self.root / "docs" / "forcada.html", fmt="md")
        self.assertTrue(forced.read_text(encoding="utf-8").startswith("# Ficha de processo"))

        report_html = save_ramp_report(report, self.root / "docs" / "rampas.html")
        self.assertIn("Relatório de rampas pós-tratamento", report_html.read_text(encoding="utf-8"))
        report_md = save_ramp_report(report, self.root / "docs" / "rampas.md")
        self.assertTrue(report_md.read_text(encoding="utf-8").startswith("# Relatório de rampas"))
        forced_report = save_ramp_report(report, self.root / "docs" / "rampas_forcado.md", fmt="html")
        self.assertIn("<!DOCTYPE html>", forced_report.read_text(encoding="utf-8"))

        generated = generate_process_sheet_document(
            self.profile, self.root / "docs" / "atalho.md", operator="Op", lot="L1"
        )
        text = generated.read_text(encoding="utf-8")
        self.assertIn("Operador: Op", text)
        self.assertIn("Lote/peça: L1", text)

    def test_load_telemetry_csv_reads_rotations_first_and_sidecar(self) -> None:
        stem = "forno_20260115_080000"
        rot1 = self.logs / f"{stem}.rot0001.csv"
        rot2 = self.logs / f"{stem}.rot0010.csv"
        base = self.logs / f"{stem}.csv"
        cycle_old = [
            _row(0, "RAMP", 0, 25.0, 25.0),
            _row(60, "RAMP", 0, 100.0, 95.0),
        ]
        cycle_mid = [
            _row(0, "RAMP", 0, 25.0, 25.0),
            _row(60, "RAMP", 0, 100.0, 100.0),
            _row(120, "DONE", 0, 100.0, 100.0),
        ]
        cycle_new = complete_cycle_rows()
        rot1.write_text(_csv_text(cycle_old), encoding="utf-8")
        rot2.write_text(_csv_text(cycle_mid), encoding="utf-8")
        base.write_text(_csv_text(cycle_new), encoding="utf-8")

        profile_old = report_profile(name="Ciclo antigo")
        profile_mid = report_profile(name="Ciclo intermediário")
        profile_new = report_profile(name="Ciclo novo")
        meta = {
            "schema_version": 1,
            "csv_file": base.name,
            "cycles": [
                cycle_metadata(profile_old, profile_hash="old"),
                cycle_metadata(profile_mid, profile_hash="mid"),
                cycle_metadata(profile_new, profile_hash="new"),
            ],
        }
        base.with_suffix(".meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )

        self.assertEqual([p.name for p in rotated_siblings(base)], [rot1.name, rot2.name])
        self.assertEqual(rotated_siblings(rot1), [])

        log = load_telemetry_csv(base)
        self.assertEqual(log.files, [rot1, rot2, base])
        self.assertEqual(log.source, base)
        self.assertEqual(log.metadata, meta)
        self.assertEqual(len(log.rows), len(cycle_old) + len(cycle_mid) + len(cycle_new))
        self.assertEqual(log.warnings, [])
        # Sem incluir rotações lê só o arquivo base.
        only_base = load_telemetry_csv(base, include_rotations=False)
        self.assertEqual(only_base.files, [base])
        self.assertEqual(len(only_base.rows), len(cycle_new))
        # Escolher um rotacionado diretamente lê só ele e seu próprio sidecar.
        only_rot = load_telemetry_csv(rot1)
        self.assertEqual(only_rot.files, [rot1])
        self.assertEqual(len(only_rot.rows), len(cycle_old))
        self.assertIsNone(only_rot.metadata)

        # Relatório do CSV base enxerga os 3 ciclos (rot0001, rot0010 e base).
        report = build_ramp_report_from_csv(base)
        self.assertEqual(report["cycle_count"], 3)
        self.assertEqual(report["cycle_number"], 3)
        self.assertEqual(report["source_name"], base.name)
        self.assertEqual(report["source_files"], [rot1.name, rot2.name, base.name])
        self.assertEqual(report["profile"]["name"], "Ciclo novo")
        self.assertEqual(report["profile"]["profile_hash"], "new")
        # Ciclo 1 selecionado explicitamente usa metadados antigos.
        report_first = build_ramp_report_from_csv(base, cycle_index=0)
        self.assertEqual(report_first["profile"]["name"], "Ciclo antigo")
        self.assertEqual(report_first["profile"]["profile_hash"], "old")

    def test_load_telemetry_csv_bom_extra_columns_sidecar_errors_and_corrupt_meta(self) -> None:
        csv_path = self.logs / "forno_bom.csv"
        csv_path.write_text(
            "\ufeff" + CSV_HEADER_LINE + ",extra\n\n"
            "2026-01-15T08:00:00+00:00,0,RAMP,0,25,25,80,,x\n"
            "2026-01-15T08:01:00+00:00,60,DONE,0,25,25,0,,y\n",
            encoding="utf-8",
        )
        log = load_telemetry_csv(csv_path)
        self.assertEqual(len(log.rows), 2)
        self.assertEqual(log.rows[0]["state"], "RAMP")
        self.assertEqual(log.rows[1]["fault_code"], "")
        self.assertIsNone(log.metadata)
        report = build_ramp_report_from_csv(csv_path)
        self.assertEqual(report["summary"]["status"], "ok")

        # Sidecar corrompido gera aviso, mas as linhas continuam utilizáveis.
        csv_path.with_suffix(".meta.json").write_text("{não é json", encoding="utf-8")
        log = load_telemetry_csv(csv_path)
        self.assertIsNone(log.metadata)
        self.assertTrue(any("Metadados laterais" in w for w in log.warnings))
        report_bad_meta = build_ramp_report_from_csv(csv_path)
        self.assertTrue(any("Metadados laterais" in w for w in report_bad_meta["warnings"]))
        self.assertIn("Avisos", render_ramp_report_html(report_bad_meta))

        # Sidecar que não é objeto JSON também é ignorado com aviso.
        csv_path.with_suffix(".meta.json").write_text("[1, 2]", encoding="utf-8")
        log = load_telemetry_csv(csv_path)
        self.assertIsNone(log.metadata)
        self.assertTrue(any("formato inválido" in w for w in log.warnings))

    def test_load_telemetry_csv_clear_errors(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_telemetry_csv(self.logs / "nao_existe.csv")

        empty = self.logs / "vazio.csv"
        empty.write_text("", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            load_telemetry_csv(empty)
        self.assertIn("vazio", str(ctx.exception))

        header_only = self.logs / "so_cabecalho.csv"
        header_only.write_text(CSV_HEADER_LINE + "\n", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            load_telemetry_csv(header_only)
        self.assertIn("não contém linhas de dados", str(ctx.exception))
        with self.assertRaises(ValueError):
            build_ramp_report_from_csv(header_only)

        missing = self.logs / "colunas_ausentes.csv"
        missing.write_text("timestamp_iso,elapsed_s,state\n2026-01-01T00:00:00,0,RAMP\n", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            load_telemetry_csv(missing)
        message = str(ctx.exception)
        self.assertIn("colunas_ausentes.csv", message)
        for column in ("seg_idx", "sp_c", "pv_c", "duty_pct", "fault_code"):
            self.assertIn(column, message)

        invalid = self.logs / "invalidos.csv"
        invalid.write_text(
            CSV_HEADER_LINE + "\n"
            "2026-01-01T00:00:00,nan,RAMP,0,25,25,80,\n"
            "2026-01-01T00:01:00,abc,RAMP,0,25,25,80,\n",
            encoding="utf-8",
        )
        with self.assertRaises(ValueError) as ctx:
            build_ramp_report_from_csv(invalid)
        self.assertIn("sem amostras de telemetria válidas", str(ctx.exception))

        # build_ramp_report_from_csv não grava nada ao falhar.
        reports_dir = self.root / "reports"
        self.assertFalse(reports_dir.exists())


# ---------------------------------------------------------------------------
# Integração opcional na UI
# ---------------------------------------------------------------------------
@unittest.skipUnless(_HAS_QT, "PySide6 não disponível neste ambiente")
class DocumentosUiTests(unittest.TestCase):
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
        self.root = Path(self.tmp.name)
        self.window = self.MainWindow()
        self.window._confirm = lambda *a, **k: True
        self.window.show()
        self.app.processEvents()
        self.window._apply_log_dir(str(self.root / "logs"))
        self.window.worker.set_time_scale(60.0)
        self.assertTrue(
            _wait(
                self.app,
                lambda: self.window.log_path_label.text().startswith(self.tmp.name),
                5.0,
            )
        )
        self.out = self.root / "docs"

    def tearDown(self) -> None:
        self.window._confirm = lambda *a, **k: True
        self.window.close()
        self.app.processEvents()
        self.window.worker.wait(4000)
        self.tmp.cleanup()

    def _valid_csv(self, name: str = "amostra.csv", rows: list[dict[str, object]] | None = None) -> Path:
        path = self.root / "samples" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_csv_text(rows if rows is not None else complete_cycle_rows()), encoding="utf-8")
        return path

    def test_section_is_optional_collapsed_and_controls_exist(self) -> None:
        w = self.window
        self.assertTrue(hasattr(w, "section_documents"))
        self.assertFalse(w.section_documents.is_expanded())
        self.assertFalse(w.section_documents.content.isVisible())
        self.assertEqual(w.doc_format_combo.itemData(0), "html")
        self.assertEqual(w.doc_format_combo.itemData(1), "md")
        self.assertEqual(w.doc_format_combo.currentData(), "html")
        self.assertTrue(w.gen_sheet_btn.isEnabled())
        self.assertTrue(w.gen_report_btn.isEnabled())
        self.assertEqual(w.doc_status_label.text(), "Nenhum documento gerado.")
        self.assertEqual(w._reports_dir(), self.root / "reports")
        self.assertEqual(w._document_format(), "html")
        # Nada é gerado automaticamente ao abrir a janela/aplicar diretório de logs.
        self.assertFalse(self.out.exists())
        self.assertFalse((self.root / "reports").exists())
        self.assertLessEqual(w.minimumSizeHint().width(), 900)

        w.section_documents.set_expanded(True)
        self.app.processEvents()
        self.assertTrue(w.section_documents.is_expanded())
        self.assertTrue(w.gen_sheet_btn.isVisible())
        self.assertTrue(w.gen_report_btn.isVisible())
        self.assertTrue(w.doc_status_label.isVisible())
        self.assertTrue(w.doc_format_combo.isVisible())
        self.assertLessEqual(w.minimumSizeHint().width(), 900)

    def test_generate_process_sheet_html_markdown_cancel_and_errors(self) -> None:
        w = self.window
        profile = w.current_profile()
        self.assertIsNotNone(profile)
        assert profile is not None

        # Markdown: alvo sem extensão recebe .md e usa o formato selecionado.
        w.doc_format_combo.setCurrentIndex(1)
        self.app.processEvents()
        with patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(self.out / "ficha_sem_ext"), ""),
        ) as dialog:
            w.gen_sheet_btn.click()
            self.app.processEvents()
            args = dialog.call_args.args
        target_md = self.out / "ficha_sem_ext.md"
        self.assertTrue(target_md.is_file())
        self.assertTrue(target_md.read_text(encoding="utf-8").startswith("# Ficha de processo"))
        self.assertIn(profile.name, target_md.read_text(encoding="utf-8"))
        self.assertIn(str(self.root / "reports"), args[2])
        self.assertTrue(args[2].endswith(".md"))
        self.assertIn("Markdown", args[3])
        self.assertIn("salva", w.doc_status_label.text())
        self.assertIn(str(target_md), w.doc_status_label.text())
        self.assertIn("#2b8a3e", w.doc_status_label.styleSheet())
        self.assertEqual(w.statusBar().currentMessage(), w.doc_status_label.text())
        self.assertEqual(w.last_document_path, target_md)

        # HTML: extensão explícita .html com formato selecionado HTML.
        w.doc_format_combo.setCurrentIndex(0)
        self.app.processEvents()
        with patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(self.out / "ficha.html"), ""),
        ) as dialog:
            w.gen_sheet_btn.click()
            self.app.processEvents()
            args = dialog.call_args.args
        target_html = self.out / "ficha.html"
        html_text = target_html.read_text(encoding="utf-8")
        self.assertIn("<!DOCTYPE html>", html_text)
        self.assertIn("Ficha de processo", html_text)
        self.assertIn(profile.name, html_text)
        self.assertTrue(args[2].endswith(".html"))
        self.assertIn("HTML", args[3])
        self.assertIn("(HTML)", w.doc_status_label.text())

        # Extensão do alvo prevalece sobre o combo (ex.: usuário digita .md).
        with patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(self.out / "forcado_md.md"), ""),
        ):
            w.gen_sheet_btn.click()
            self.app.processEvents()
        self.assertTrue((self.out / "forcado_md.md").read_text(encoding="utf-8").startswith("# Ficha"))

        # Cancelar não grava nem altera arquivos.
        before = sorted(p.name for p in self.out.iterdir())
        with patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName",
            return_value=("", ""),
        ):
            w.gen_sheet_btn.click()
            self.app.processEvents()
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), before)
        self.assertIn("cancelada", w.doc_status_label.text())
        self.assertIn("nenhum arquivo foi gravado", w.doc_status_label.text())
        self.assertIn("#64748b", w.doc_status_label.styleSheet())
        self.assertIn("cancelada", w.statusBar().currentMessage())

        # Falha de gravação vira status de erro (sem diálogo modal).
        with patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(self.out / "falha.html"), ""),
        ), patch(
            "forno_app.ui.main_window.save_process_sheet",
            side_effect=OSError("disco cheio"),
        ):
            w.gen_sheet_btn.click()
            self.app.processEvents()
        self.assertIn("Falha ao gravar a ficha", w.doc_status_label.text())
        self.assertIn("disco cheio", w.doc_status_label.text())
        self.assertIn("#c92a2a", w.doc_status_label.styleSheet())
        self.assertFalse((self.out / "falha.html").exists())

        # Sem perfil selecionado: erro claro, sem abrir diálogo.
        with patch.object(w, "current_profile", return_value=None), patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName"
        ) as dialog:
            w.gen_sheet_btn.click()
            self.app.processEvents()
        self.assertFalse(dialog.called)
        self.assertIn("Ficha não gerada", w.doc_status_label.text())
        self.assertIn("nenhum perfil", w.doc_status_label.text())
        self.assertIn("#c92a2a", w.doc_status_label.styleSheet())

    def test_generate_ramp_report_from_active_log_selection_rotations_and_errors(self) -> None:
        w = self.window
        csv_path = self._valid_csv("ciclo_ativo.csv")
        w.log_path_label.setText(str(csv_path))
        w.doc_format_combo.setCurrentIndex(0)
        self.app.processEvents()

        # Log ativo: não abre seletor de CSV; salva no alvo escolhido.
        with patch(
            "forno_app.ui.main_window.QFileDialog.getOpenFileName",
            side_effect=AssertionError("não deve abrir seletor com log ativo"),
        ), patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(self.out / "relatorio"), ""),
        ) as save_dialog:
            w.gen_report_btn.click()
            self.app.processEvents()
            args = save_dialog.call_args.args
        report_html = self.out / "relatorio.html"
        text = report_html.read_text(encoding="utf-8")
        self.assertIn("Relatório de rampas pós-tratamento", text)
        self.assertIn("Ciclo 1 de 1", text)
        self.assertIn("OK (indicativo)", text)
        self.assertIn(str(self.root / "reports"), args[2])
        self.assertTrue(args[2].endswith(".html"))
        self.assertIn("HTML", args[3])
        self.assertIn("Relatório de rampas salvo", w.doc_status_label.text())
        self.assertIn(str(report_html), w.doc_status_label.text())
        self.assertIn("#2b8a3e", w.doc_status_label.styleSheet())
        self.assertEqual(w.statusBar().currentMessage(), w.doc_status_label.text())
        self.assertEqual(w.last_document_path, report_html)

        # Markdown com log ativo + rotações e sidecar (2 ciclos no total).
        stem = "forno_rot"
        rot = csv_path.parent / f"{stem}.rot0001.csv"
        base = csv_path.parent / f"{stem}.csv"
        old_cycle = [_row(0, "RAMP", 0, 25.0, 25.0), _row(60, "FAULT", 0, 30.0, 300.0, 0.0, "E_X")]
        rot.write_text(_csv_text(old_cycle), encoding="utf-8")
        base.write_text(_csv_text(complete_cycle_rows()), encoding="utf-8")
        old_profile = report_profile(name="Ciclo antigo")
        new_profile = report_profile(name="Ciclo novo <b>")
        base.with_suffix(".meta.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "csv_file": base.name,
                    "cycles": [
                        cycle_metadata(old_profile, profile_hash="old"),
                        cycle_metadata(new_profile, profile_hash="new"),
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        w.log_path_label.setText(str(base))
        w.doc_format_combo.setCurrentIndex(1)
        self.app.processEvents()
        with patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(self.out / "rot.md"), ""),
        ):
            w.gen_report_btn.click()
            self.app.processEvents()
        md_text = (self.out / "rot.md").read_text(encoding="utf-8")
        self.assertIn("Ciclo 2 de 2", md_text)
        self.assertIn("Ciclo novo <b>", md_text)
        self.assertIn("## Status geral: OK (indicativo)", md_text)
        self.assertIn("(MD)", w.doc_status_label.text())

        # Sem log ativo: abre seletor de CSV; cancelar não grava nem chama o save.
        w.log_path_label.setText("—")
        with patch(
            "forno_app.ui.main_window.QFileDialog.getOpenFileName",
            return_value=(str(csv_path), ""),
        ) as open_dialog, patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(self.out / "de_outro.html"), ""),
        ):
            w.gen_report_btn.click()
            self.app.processEvents()
        self.assertTrue(open_dialog.called)
        self.assertIn(str(self.root / "logs"), open_dialog.call_args.args[2])
        self.assertTrue((self.out / "de_outro.html").is_file())
        self.assertIn("Relatório de rampas salvo", w.doc_status_label.text())

        with patch(
            "forno_app.ui.main_window.QFileDialog.getOpenFileName",
            return_value=("", ""),
        ), patch("forno_app.ui.main_window.QFileDialog.getSaveFileName") as save_dialog:
            w.gen_report_btn.click()
            self.app.processEvents()
        self.assertFalse(save_dialog.called)
        self.assertIn("cancelada", w.doc_status_label.text())
        self.assertIn("nenhum arquivo foi gravado", w.doc_status_label.text())

        # CSV inválido (colunas ausentes): erro claro, sem save e sem arquivo.
        bad = csv_path.parent / "sem_colunas.csv"
        bad.write_text("foo,bar\n1,2\n", encoding="utf-8")
        w.log_path_label.setText(str(bad))
        with patch("forno_app.ui.main_window.QFileDialog.getSaveFileName") as save_dialog:
            w.gen_report_btn.click()
            self.app.processEvents()
        self.assertFalse(save_dialog.called)
        status = w.doc_status_label.text()
        self.assertIn("Relatório não gerado", status)
        self.assertIn("sem_colunas.csv", status)
        self.assertIn("elapsed_s", status)
        self.assertIn("#c92a2a", w.doc_status_label.styleSheet())

        # CSV só com cabeçalho / sem amostras válidas: também não grava.
        empty = csv_path.parent / "vazio.csv"
        empty.write_text(CSV_HEADER_LINE + "\n", encoding="utf-8")
        w.log_path_label.setText(str(empty))
        with patch("forno_app.ui.main_window.QFileDialog.getSaveFileName") as save_dialog:
            w.gen_report_btn.click()
            self.app.processEvents()
        self.assertFalse(save_dialog.called)
        self.assertIn("não contém linhas de dados", w.doc_status_label.text())

        nan_csv = csv_path.parent / "nan.csv"
        nan_csv.write_text(
            CSV_HEADER_LINE + "\n2026-01-01T00:00:00,nan,RAMP,0,25,25,80,\n",
            encoding="utf-8",
        )
        w.log_path_label.setText(str(nan_csv))
        with patch("forno_app.ui.main_window.QFileDialog.getSaveFileName") as save_dialog:
            w.gen_report_btn.click()
            self.app.processEvents()
        self.assertFalse(save_dialog.called)
        self.assertIn("sem amostras de telemetria válidas", w.doc_status_label.text())

        # Cancelar o salvamento após analisar: nenhum arquivo é criado.
        before = sorted(p.name for p in self.out.iterdir())
        w.log_path_label.setText(str(csv_path))
        with patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName",
            return_value=("", ""),
        ) as save_dialog:
            w.gen_report_btn.click()
            self.app.processEvents()
        self.assertTrue(save_dialog.called)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), before)
        self.assertIn("cancelada", w.doc_status_label.text())

        # Falha de gravação vira status de erro, sem modal.
        with patch(
            "forno_app.ui.main_window.QFileDialog.getSaveFileName",
            return_value=(str(self.out / "nao_gravado.html"), ""),
        ), patch(
            "forno_app.ui.main_window.save_ramp_report",
            side_effect=OSError("permissão negada"),
        ):
            w.gen_report_btn.click()
            self.app.processEvents()
        self.assertIn("Falha ao gravar o relatório", w.doc_status_label.text())
        self.assertIn("permissão negada", w.doc_status_label.text())
        self.assertIn("#c92a2a", w.doc_status_label.styleSheet())
        self.assertFalse((self.out / "nao_gravado.html").exists())


class TaskRecordAndTraceabilityTests(unittest.TestCase):
    def test_task_record_roundtrip_aliases_and_warnings(self) -> None:
        from forno_app.core.task_record import TaskRecord

        record = TaskRecord.from_dict(
            {"lot": "LOTE-1", "executor": "Ada", "revisor": "Beto", "supervisor": "Cida"}
        )
        self.assertEqual(record.task_id, "LOTE-1")
        self.assertEqual(record.operator, "Ada")
        self.assertEqual(record.reviewer, "Beto")
        self.assertEqual(record.warnings_pt(), [])
        self.assertEqual(TaskRecord.from_dict(record.to_dict()), record)
        empty = TaskRecord.from_dict(None)
        self.assertTrue(empty.is_empty())
        self.assertEqual(len(empty.warnings_pt()), 4)
        merged = TaskRecord(operator="Ada").filled_from(record)
        self.assertEqual(merged.operator, "Ada")
        self.assertEqual(merged.task_id, "LOTE-1")

    def test_task_template_roundtrip_problems_and_repo_examples(self) -> None:
        from forno_app.core.task_record import TaskRecord
        from forno_app.core.task_template import (
            TaskTemplate,
            load_task_template,
            save_task_template,
        )

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "modelo.json"
            template = TaskTemplate(
                name="Modelo X",
                task=TaskRecord(task_id="LOTE-1", operator="Ada"),
                profile_file="sae4140_tempera_oleo.json",
                scaling={"preset": "conservador", "ramp_cap_base_c_h": 321.0},
            )
            save_task_template(template, target)
            loaded = load_task_template(target)
            self.assertEqual(loaded.name, "Modelo X")
            self.assertEqual(loaded.task.task_id, "LOTE-1")
            self.assertEqual(loaded.scaling["ramp_cap_base_c_h"], 321.0)
            self.assertEqual(loaded.problems(PROFILES_DIR), [])

            missing = TaskTemplate(name="Sem perfil", profile_file="nao_existe.json")
            self.assertTrue(any("não encontrado" in p for p in missing.problems(PROFILES_DIR)))
            traversal = TaskTemplate(name="X", profile_file="../segredo.json", scaling={"preset": "turbo"})
            problems = traversal.problems(PROFILES_DIR)
            self.assertTrue(any("inválido" in p for p in problems))
            self.assertTrue(any("Preset" in p for p in problems))

        examples = sorted((REPO_ROOT / "templates").glob("*.json"))
        self.assertGreaterEqual(len(examples), 2)
        for path in examples:
            example = load_task_template(path)
            self.assertEqual(example.problems(PROFILES_DIR), [], path.name)

    def test_telemetry_end_outcome_and_truncation(self) -> None:
        rows = complete_cycle_rows()
        report = analyze_telemetry(rows, profile=report_profile())
        end = report["telemetry_end"]
        self.assertEqual(end["outcome"], "completed")
        self.assertEqual(end["final_state"], "DONE")
        self.assertAlmostEqual(end["final_elapsed_s"], float(rows[-1]["elapsed_s"]), places=6)
        self.assertEqual(end["ended_at"], rows[-1]["timestamp_iso"])
        self.assertFalse(end["truncated"])
        html = render_ramp_report_html(report)
        self.assertIn("Encerramento da telemetria", html)
        self.assertIn("O que ocorreu no ciclo", html)
        from forno_app.core.process_report import _cycle_timeline

        self.assertTrue(any("Encerramento:" in line for line in _cycle_timeline(report)))
        md = render_ramp_report_markdown(report)
        self.assertIn("## Encerramento da telemetria", md)
        self.assertIn("**Desfecho:** Concluído", md)

        truncated = analyze_telemetry(
            rows,
            profile=report_profile(),
            metadata={
                "task": {"task_id": "LOTE-X"},
                "outcome": "aborted",
                "finished_at": "2026-01-15T12:00:00-03:00",
                "final_elapsed_s": 999999.0,
            },
        )
        tend = truncated["telemetry_end"]
        self.assertEqual(tend["outcome"], "aborted")
        self.assertTrue(tend["truncated"])
        thetml = render_ramp_report_html(truncated)
        self.assertIn("Telemetria truncada", thetml)
        self.assertIn("Abortado", thetml)

    def test_engine_metadata_stamps_task_record(self) -> None:
        from forno_app.core.engine import ControlEngine
        from forno_app.core.task_record import TaskRecord

        engine = ControlEngine()
        engine.start(
            make_profile(),
            25.0,
            task_record=TaskRecord(task_id="LOTE-7", operator="Ada"),
        )
        meta = engine.cycle_metadata()
        self.assertEqual(meta["task"]["task_id"], "LOTE-7")
        self.assertEqual(meta["task"]["operator"], "Ada")

    def test_sheet_and_report_carry_traceability(self) -> None:
        from forno_app.core.task_record import TaskRecord

        record = TaskRecord(
            task_id="LOTE-9", operator="Ada", reviewer="Ada", supervisor="Cida"
        )
        sheet = build_process_sheet(make_profile(), task_record=record)
        self.assertEqual(sheet["task"]["supervisor"], "Cida")
        self.assertEqual(sheet["lot"], "LOTE-9")
        html = render_process_sheet_html(sheet)
        self.assertIn("ID do lote/peça", html)
        self.assertIn("LOTE-9", html)
        self.assertIn("Supervisor", html)
        md = render_process_sheet_markdown(sheet)
        self.assertIn("**ID do lote/peça:** LOTE-9", md)

        rows = complete_cycle_rows()
        report = analyze_telemetry(
            rows,
            profile=report_profile(),
            metadata={"task": {"task_id": "LOTE-SIDE", "operator": "Side"}},
            task_record=record,
        )
        # Sidecar do ciclo tem precedência sobre o rascunho explícito.
        self.assertEqual(report["task"]["task_id"], "LOTE-SIDE")
        self.assertLessEqual(len(report["chart_series"]), 300)
        self.assertGreater(len(report["chart_series"]), 2)
        rhtml = render_ramp_report_html(report)
        self.assertIn("<svg", rhtml)
        self.assertIn("verdict", rhtml)
        self.assertIn("LOTE-SIDE", rhtml)
        self.assertIn("<details", rhtml)
        rmd = render_ramp_report_markdown(report)
        self.assertIn("**ID do lote/peça:** LOTE-SIDE", rmd)
        self.assertIn("**Segmentos:**", rmd)


if __name__ == "__main__":
    unittest.main()
