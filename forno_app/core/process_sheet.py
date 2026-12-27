"""Ficha de processo (opcional) gerada a partir do perfil + peça.

A ficha é um documento de consulta/impressão com os dados do perfil
selecionado, a peça e o escalonamento aplicado, as etapas planejadas com
durações estimadas, parâmetros de supervisão/segurança e o aviso de
cementação em caixa quando aplicável.  O módulo é puro (sem Qt, sem arquivos):
devolve estruturas Python e renderiza HTML autocontido (pronto para
imprimir/PDF pelo navegador) ou Markdown.

Nada é gerado automaticamente pelo aplicativo: a ficha só existe quando o
usuário aciona o gerador opcional na UI (ou chama estas funções).
"""

from __future__ import annotations

import html
import math
from datetime import datetime, timezone
from typing import Any

from .carburizing import (
    CASE_DEPTH_DISCLAIMER_PT,
    DEFAULT_PREFLIGHT_ITEMS,
    estimate_profile_case_depth_mm,
)
from .geometry import (
    CAD_SOURCE_LABELS_PT,
    GEOMETRY_LABELS_PT,
    WorkpieceSpec,
    known_material_density_kg_m3,
    material_application_label,
)
from .load_profiles import resolve_load_tuning
from .pid import PIDGains
from .profile import Profile
from .profile_scaler import ScaledProfileResult, format_duration_pt, scale_profile
from .safety import SafetyConfig
from .task_record import TaskRecord

SHEET_SCHEMA_VERSION = 1
SHEET_DISCLAIMER_PT = (
    "Documento de consulta gerado pelo controlador de rampa/patamar. "
    "Não substitui o procedimento formal da empresa, normas aplicáveis, "
    "laudos metalúrgicos nem os dispositivos físicos independentes de segurança do forno."
)


def plan_profile_segments(profile: Profile, start_temp_c: float = 25.0) -> list[dict[str, Any]]:
    """Duração planejada por segmento (fases controladas), em segundos.

    Considera a temperatura inicial informada, a taxa de cada rampa, patamar
    exato (``soak_duration_effective_s``) + atraso de patamar, e o resfriamento
    controlado quando configurado.  Resfriamento natural final não é estimado
    (depende da inércia térmica da carga).
    """
    segments = list(profile.segments)
    plan: list[dict[str, Any]] = []
    sp = float(start_temp_c)
    last_idx = len(segments) - 1
    for idx, seg in enumerate(segments):
        target = float(seg.target_c)
        has_ramp = abs(target - sp) > 1e-9
        ramp_s = (
            abs(target - sp) / (max(float(seg.ramp_rate_c_h), 1e-9) / 3600.0)
            if has_ramp
            else 0.0
        )
        soak_eff_s = max(0.0, float(seg.soak_duration_effective_s))
        delay_s = max(0.0, float(seg.soak_delay_min)) * 60.0 if soak_eff_s > 0.0 else 0.0
        soak_total_s = (soak_eff_s + delay_s) if soak_eff_s > 0.0 else 0.0
        cool_s: float | None = None
        cooling_planned_rate_c_h: float | None = None
        end_sp = target
        if bool(seg.controlled_cooling):
            cooling_planned_rate_c_h = float(seg.cooling_rate_c_h)
            end_c = float(seg.cooling_end_c)
            cool_s = abs(target - end_c) / (max(cooling_planned_rate_c_h, 1e-9) / 3600.0)
            end_sp = end_c
        elif idx == last_idx:
            # Resfriamento natural final: só o setpoint final é conhecido.
            end_sp = float(seg.cooling_end_c)
        total_s = ramp_s + soak_total_s + (cool_s or 0.0)
        plan.append(
            {
                "index": idx,
                "ramp_s": float(ramp_s),
                "soak_active_s": float(soak_eff_s),
                "soak_delay_s": float(delay_s),
                "soak_s": float(soak_total_s),
                "cool_s": cool_s,
                "cooling_planned_rate_c_h": cooling_planned_rate_c_h,
                "cooling_natural_final": bool(not seg.controlled_cooling and idx == last_idx),
                "total_s": float(total_s),
                "ramp_from_c": float(sp),
                "target_c": target,
                "end_sp_c": float(end_sp),
            }
        )
        sp = end_sp
    return plan


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _normalize_generated_at(value: datetime | str | None) -> str:
    if value is None:
        return _iso_now()
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.isoformat(timespec="seconds")
    text = str(value).strip()
    return text or _iso_now()


def _workpiece_dict(spec: WorkpieceSpec) -> dict[str, Any]:
    return {
        "material": spec.material_liga,
        "application": material_application_label(spec.material_liga),
        "geometry": spec.geometria,
        "geometry_label": GEOMETRY_LABELS_PT.get(spec.geometria, spec.geometria),
        "diameter_mm": float(spec.diametro_mm),
        "inner_diameter_mm": (
            float(spec.diametro_interno_mm) if spec.diametro_interno_mm is not None else None
        ),
        "length_mm": float(spec.comprimento_mm),
        "width_mm": float(spec.largura_mm) if spec.largura_mm is not None else None,
        "height_mm": float(spec.altura_mm) if spec.altura_mm is not None else None,
        "volume_cm3": float(spec.volume_cm3),
        "density_kg_m3": float(spec.densidade_kg_m3),
        "density_nominal_kg_m3": known_material_density_kg_m3(spec.material_liga),
        "mass_kg": float(spec.massa_efetiva_kg),
        "mass_overridden": bool(spec.massa_override),
        "section_mm": float(spec.espessura_secao_efetiva_mm),
        "section_in": float(spec.secao_critica_in),
        "thermal_mass_rel": float(spec.massa_termica_relativa),
        "source_type": spec.source_type,
        "source_type_label": CAD_SOURCE_LABELS_PT.get(spec.source_type, spec.source_type.upper()),
        "source_path": spec.source_path,
        "hash_sha256": spec.hash_sha256,
        "summary_pt": spec.summary_pt(),
        "cad_metrics_pt": spec.cad_metrics_summary_pt() if spec.is_cad else "",
    }


def build_process_sheet(
    profile: Profile,
    *,
    result: ScaledProfileResult | None = None,
    start_temp_c: float = 25.0,
    generated_at: datetime | str | None = None,
    operator: str = "",
    lot: str = "",
    notes: str = "",
    task_record: TaskRecord | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Monta os dados estruturados da ficha de processo (sem gerar arquivos).

    ``result`` é o resultado opcional de :func:`scale_profile` já usado na
    prévia da UI; quando omitido, o escalonamento é calculado aqui sobre uma
    cópia do perfil (o perfil informado nunca é modificado).
    """
    if not _finite(start_temp_c):
        raise ValueError("temperatura inicial inválida para a ficha de processo")
    profile.validated()
    record = (
        TaskRecord.from_dict(task_record)
        if isinstance(task_record, dict)
        else (task_record if isinstance(task_record, TaskRecord) else TaskRecord())
    )
    if str(operator or "").strip():
        record.operator = str(operator).strip()
    if str(lot or "").strip():
        record.task_id = str(lot).strip()
    operator = record.operator
    lot = record.task_id
    if result is None:
        result = scale_profile(profile)
    effective = result.profile
    effective.validated()
    plan = plan_profile_segments(effective, float(start_temp_c))
    total_duration_s = sum(float(item["total_s"]) for item in plan)

    effective_spec = effective.workpiece
    workpiece = _workpiece_dict(effective_spec) if effective_spec is not None else None

    adjusted = set(int(i) for i in result.adjusted_segments)
    segments: list[dict[str, Any]] = []
    cumulative = 0.0
    for idx, seg in enumerate(effective.segments):
        step_plan = plan[idx] if idx < len(plan) else {}
        total_s = float(step_plan.get("total_s", 0.0))
        cumulative += total_s
        segments.append(
            {
                "index": idx + 1,
                "name": seg.name,
                "target_c": float(seg.target_c),
                "ramp_rate_c_h": float(seg.ramp_rate_c_h),
                "ramp_rate_c_min": float(seg.ramp_rate_c_min),
                "soak_min": float(seg.soak_min),
                "soak_duration_s": float(seg.soak_duration_effective_s),
                "soak_delay_min": float(seg.soak_delay_min),
                "soak_strategy": str(seg.soak_strategy),
                "soak_tolerance_c": float(seg.effective_soak_tolerance_c()),
                "controlled_cooling": bool(seg.controlled_cooling),
                "cooling_rate_c_h": float(seg.cooling_rate_c_h),
                "cooling_rate_c_min": float(seg.cooling_rate_c_min),
                "cooling_end_c": float(seg.cooling_end_c),
                "scale_mode": str(seg.scale_mode),
                "adjusted": idx in adjusted,
                "planned_ramp_s": float(step_plan.get("ramp_s", 0.0)),
                "planned_soak_s": float(step_plan.get("soak_s", 0.0)),
                "planned_delay_s": float(step_plan.get("soak_delay_s", 0.0)),
                "planned_cool_s": step_plan.get("cool_s"),
                "planned_total_s": total_s,
                "planned_end_s": float(cumulative),
                "supervision": {
                    "deviation_warn_c": float(seg.deviation_warn_c),
                    "deviation_crit_c": float(seg.deviation_crit_c),
                    "delta_t_max_c": float(seg.delta_t_max_c),
                    "max_dpvdt_c_min": float(seg.max_dpvdt_c_min),
                    "sensor_lag_max_s": float(seg.sensor_lag_max_s),
                    "warn_action": str(seg.warn_action),
                    "crit_action": str(seg.crit_action),
                    "runaway_action": str(seg.runaway_action),
                    "delta_t_action": str(seg.delta_t_action),
                    "sensor_lag_action": str(seg.sensor_lag_action),
                },
            }
        )

    gains, window, band = resolve_load_tuning(effective, PIDGains(), 2.0)
    mass_kg = effective_spec.massa_efetiva_kg if effective_spec is not None else None
    safety = SafetyConfig().scaled_for_mass(mass_kg)

    carburizing: dict[str, Any] = {"enabled": False}
    if effective.carburizing is not None or profile.is_carburizing:
        cfg = effective.carburizing
        preflight = list(cfg.preflight_items) if cfg is not None else list(DEFAULT_PREFLIGHT_ITEMS)
        carburizing = {
            "enabled": True,
            "box_seal_required": bool(cfg.box_seal_required) if cfg is not None else False,
            "case_depth_estimate_mm": float(estimate_profile_case_depth_mm(effective, float(start_temp_c))),
            "case_depth_target_mm": (
                float(cfg.case_depth_target_mm)
                if cfg is not None and cfg.case_depth_target_mm is not None
                else None
            ),
            "require_aux_sensor": bool(cfg.require_aux_sensor) if cfg is not None else False,
            "preflight_items": preflight,
            "disclaimer": CASE_DEPTH_DISCLAIMER_PT,
        }

    warnings: list[str] = []
    for item in list(result.warnings):
        if item and item not in warnings:
            warnings.append(str(item))
    if result.quench_alert and result.quench_alert not in warnings:
        warnings.append(result.quench_alert)

    changed_diffs = [d.to_dict() for d in result.changed_diffs]
    all_diffs = [d.to_dict() for d in result.diffs]
    policy_enabled = bool(getattr(effective.scaling_policy, "enabled", False))
    if not policy_enabled:
        scaling_note = "Escalonamento por geometria/massa desligado — valores-base do perfil."
    elif changed_diffs:
        scaling_note = (
            f"Escalonamento ativo — {len(changed_diffs)} ajuste(s) em "
            f"{len(adjusted)} segmento(s) pela geometria/massa da peça."
        )
    else:
        scaling_note = "Escalonamento ativo — nenhum valor precisou ser alterado para esta peça."

    return {
        "document": "ficha_processo",
        "schema_version": SHEET_SCHEMA_VERSION,
        "generated_at": _normalize_generated_at(generated_at),
        "start_temp_c": float(start_temp_c),
        "operator": str(operator or "").strip(),
        "lot": str(lot or "").strip(),
        "task": record.to_dict(),
        "notes": str(notes or "").strip(),
        "duration_s": float(total_duration_s),
        "duration_label": format_duration_pt(total_duration_s),
        "profile": {
            "name": profile.name,
            "description": profile.description or "",
            "material": profile.material,
            "material_application": material_application_label(profile.material),
            "material_density_nominal_kg_m3": known_material_density_kg_m3(profile.material),
            "max_temp_c": float(profile.max_temp_c),
            "schema_version": int(profile.schema_version),
            "is_carburizing": bool(profile.is_carburizing),
            "segment_count": len(profile.segments),
        },
        "workpiece": workpiece,
        "scaling": {
            "policy_enabled": policy_enabled,
            "adjusted_segments": sorted(adjusted),
            "changed_diffs": changed_diffs,
            "diffs": all_diffs,
            "warnings": list(result.warnings),
            "quench_alert": result.quench_alert or "",
            "quench_medium": result.quench_medium or "",
            "note": scaling_note,
        },
        "segments": segments,
        "carburizing": carburizing,
        "safety": {
            "load_mass_kg": mass_kg,
            "load_scale_factor": float(safety.load_scale_applied),
            "freeze_time_s": float(safety.freeze_time_s),
            "sp_overshoot_margin_c": float(safety.sp_overshoot_margin_c),
            "sp_overshoot_time_s": float(safety.sp_overshoot_time_s),
            "runaway_rise_c": float(safety.runaway_rise_c),
            "overtemp_margin_c": float(safety.overtemp_margin_c),
            "hard_max_c": float(safety.hard_max_c),
        },
        "load_tuning": {
            "band_name": band.name if band is not None else "",
            "kp": float(gains.kp),
            "ki": float(gains.ki),
            "kd": float(gains.kd),
            "ssr_window_s": float(window),
        },
        "warnings": warnings,
        "disclaimer": SHEET_DISCLAIMER_PT,
    }


# ---------------------------------------------------------------------------
# Formatação e renderização
# ---------------------------------------------------------------------------
def _fmt(value: Any, digits: int = 2) -> str:
    if not _finite(value):
        return "—"
    number = float(value)
    text = f"{number:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        return "0"
    return text


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _md_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r\n", "\n").replace("\n", "<br>")


def _cooling_text(seg: dict[str, Any]) -> str:
    if seg["controlled_cooling"]:
        return (
            f"controlado {_fmt(seg['cooling_rate_c_h'], 1)} °C/h "
            f"({_fmt(seg['cooling_rate_c_min'], 2)} °C/min) até {_fmt(seg['cooling_end_c'], 1)} °C"
        )
    return f"natural até {_fmt(seg['cooling_end_c'], 1)} °C (desliga o aquecimento)"


def _soak_text(seg: dict[str, Any]) -> str:
    if seg["soak_duration_s"] > 0.0:
        text = (
            f"{_fmt(seg['soak_min'], 2)} min ({_fmt(seg['soak_duration_s'], 0)} s), "
            f"tolerância ±{_fmt(seg['soak_tolerance_c'], 1)} °C, {seg['soak_strategy']}"
        )
        if seg["soak_delay_min"] > 0.0:
            text += f", atraso {_fmt(seg['soak_delay_min'], 1)} min"
        return text
    return "sem patamar"


_HTML_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 20px; background: #eef2f7; color: #1e293b;
  font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif;
  font-size: 12px; line-height: 1.45;
}
.sheet {
  max-width: 980px; margin: 0 auto; background: #ffffff;
  border: 1px solid #dbe3ec; border-radius: 12px; padding: 24px 28px;
}
h1 { font-size: 21px; margin: 0 0 2px 0; color: #0f172a; }
h2 {
  font-size: 14px; margin: 22px 0 8px 0; color: #1864ab;
  border-bottom: 2px solid #dbeafe; padding-bottom: 4px;
}
h3 { font-size: 12.5px; margin: 14px 0 4px 0; color: #334155; }
.subtitle { color: #64748b; font-size: 12px; margin-bottom: 12px; }
.meta { color: #475569; font-size: 11px; margin: 3px 0; }
.badge {
  display: inline-block; padding: 2px 9px; border-radius: 10px;
  font-weight: 700; font-size: 11px; background: #eaf3fc; color: #1864ab;
}
.badge.warn { background: #fff4e6; color: #b45309; }
.badge.danger { background: #fff5f5; color: #c92a2a; }
.notice {
  border: 1px solid #f1d29a; background: #fff8eb; border-radius: 9px;
  padding: 9px 12px; margin: 10px 0; color: #7c4a03;
}
.notice.danger { border-color: #efb5b5; background: #fff5f5; color: #a61e1e; }
.cards { display: flex; flex-wrap: wrap; gap: 10px; margin: 12px 0; }
.card {
  flex: 1 1 170px; border: 1px solid #dbe3ec; border-radius: 10px;
  padding: 9px 11px; background: #f8fafc;
}
.card .label { color: #64748b; font-size: 10px; text-transform: uppercase; letter-spacing: .03em; }
.card .value { font-size: 14px; font-weight: 700; color: #0f172a; margin-top: 2px; }
.card .hint { color: #64748b; font-size: 10.5px; margin-top: 2px; }
table { width: 100%; border-collapse: collapse; margin: 6px 0 4px 0; }
th, td { border: 1px solid #dbe3ec; padding: 5px 6px; text-align: left; vertical-align: top; }
th { background: #f1f5f9; color: #475569; font-size: 10.5px; font-weight: 700; }
td { font-size: 11px; }
tr.adjusted td { background: #fff8eb; }
.kv { width: 100%; border-collapse: collapse; }
.kv th { width: 34%; }
ul { margin: 4px 0 6px 18px; padding: 0; }
li { margin: 2px 0; }
.muted { color: #64748b; }
.small { font-size: 10.5px; }
.signatures { display: flex; gap: 22px; margin-top: 30px; }
.signature { flex: 1; border-top: 1px solid #64748b; padding-top: 4px; color: #475569; font-size: 10.5px; }
.footer {
  margin-top: 18px; padding-top: 8px; border-top: 1px solid #e2e8f0;
  color: #64748b; font-size: 10px;
}
@media print {
  @page {
    size: A4; margin: 14mm 12mm 16mm 12mm;
    @bottom-center {
      content: "Ficha de processo — página " counter(page) " de " counter(pages);
      font-family: "DejaVu Sans", Arial, sans-serif; font-size: 9px; color: #64748b;
    }
  }
  body { background: #ffffff; padding: 0; font-size: 9.5px; }
  .sheet { max-width: none; border: none; border-radius: 0; padding: 0; }
  h2 { break-after: avoid; }
  tr, .card, .notice { break-inside: avoid; }
  thead { display: table-header-group; }
  .footer { position: fixed; bottom: 0; left: 0; right: 0; }
  .signatures { break-inside: avoid; }
}
"""


def render_process_sheet_html(sheet: dict[str, Any]) -> str:
    """Renderiza a ficha em HTML autocontido (pt-BR), pronto para imprimir/PDF."""
    prof = sheet.get("profile", {})
    wp = sheet.get("workpiece")
    scaling = sheet.get("scaling", {})
    carb = sheet.get("carburizing", {})
    safety = sheet.get("safety", {})
    tuning = sheet.get("load_tuning", {})
    segments = list(sheet.get("segments", []))
    warnings = list(sheet.get("warnings", []))
    title = f"Ficha de processo — {prof.get('name', '')}"

    parts: list[str] = []
    parts.append("<!DOCTYPE html>")
    parts.append("<html lang='pt-BR'><head><meta charset='utf-8'>")
    parts.append("<meta name='viewport' content='width=device-width, initial-scale=1'>")
    parts.append(f"<title>{_esc(title)}</title>")
    parts.append(f"<style>{_HTML_CSS}</style></head><body>")
    parts.append("<main class='sheet'>")
    parts.append(f"<h1>{_esc(title)}</h1>")
    parts.append(
        "<div class='subtitle'>"
        f"{_esc(prof.get('material', ''))} · {_esc(prof.get('material_application', ''))}"
        "</div>"
    )
    meta_bits = [f"Gerada em {_esc(sheet.get('generated_at', ''))}"]
    meta_bits.append(f"Temperatura inicial de referência: {_fmt(sheet.get('start_temp_c'), 1)} °C")
    if sheet.get("operator"):
        meta_bits.append(f"Operador: {_esc(sheet.get('operator'))}")
    if sheet.get("lot"):
        meta_bits.append(f"Lote/peça: {_esc(sheet.get('lot'))}")
    parts.append(f"<div class='meta'>{' · '.join(meta_bits)}</div>")
    task_info = sheet.get("task") or {}

    def _task_value(key: str) -> str:
        return _esc(task_info.get(key) or "não informado")

    parts.append("<table class='kv doc-head'><tbody>")
    for label, value in (
        ("Documento", "Ficha de processo"),
        ("ID do lote/peça", _task_value("task_id")),
        ("Executante", _task_value("operator")),
        ("Revisor", _task_value("reviewer")),
        ("Supervisor", _task_value("supervisor")),
        ("Origem do registro", _esc(task_info.get("source") or "manual")),
    ):
        parts.append(f"<tr><th>{_esc(label)}</th><td>{value}</td></tr>")
    parts.append("</tbody></table>")

    if carb.get("enabled"):
        parts.append(
            "<div class='notice'><b>Ciclo de cementação em caixa / processo longo.</b> "
            f"{_esc(carb.get('disclaimer', CASE_DEPTH_DISCLAIMER_PT))}"
        )
        estimate = carb.get("case_depth_estimate_mm")
        if _finite(estimate):
            target = carb.get("case_depth_target_mm")
            text = f"Camada estimada (indicativa): <b>{_fmt(estimate, 3)} mm</b>"
            if _finite(target):
                text += f" · alvo informado: {_fmt(target, 3)} mm"
            parts.append(f"<br>{text}.")
        if carb.get("box_seal_required"):
            parts.append("<br><b>Vedação da caixa exige confirmação manual antes do início.</b>")
        if carb.get("require_aux_sensor"):
            parts.append("<br><b>Termopar auxiliar/de carga obrigatório.</b>")
        preflight = list(carb.get("preflight_items") or [])
        if preflight:
            parts.append("<br><b>Checklist de pré-voo:</b><ul>")
            for item in preflight:
                parts.append(f"<li>{_esc(item)}</li>")
            parts.append("</ul>")
        parts.append("</div>")

    parts.append("<div class='cards'>")
    parts.append(
        "<div class='card'><div class='label'>Duração estimada</div>"
        f"<div class='value'>{_esc(sheet.get('duration_label', format_duration_pt(sheet.get('duration_s', 0.0))))}</div>"
        "<div class='hint'>fases controladas (rampas, patamares e resfriamento controlado)</div></div>"
    )
    parts.append(
        "<div class='card'><div class='label'>Temperatura máxima</div>"
        f"<div class='value'>{_fmt(prof.get('max_temp_c'), 1)} °C</div>"
        f"<div class='hint'>{len(segments)} segmento(s) no perfil</div></div>"
    )
    if wp is not None:
        parts.append(
            "<div class='card'><div class='label'>Peça</div>"
            f"<div class='value'>{_fmt(wp.get('mass_kg'), 3)} kg</div>"
            f"<div class='hint'>seção {_fmt(wp.get('section_mm'), 2)} mm "
            f"({_fmt(wp.get('section_in'), 3)} in)</div></div>"
        )
        parts.append(
            "<div class='card'><div class='label'>Liga / densidade</div>"
            f"<div class='value'>{_esc(wp.get('material', ''))}</div>"
            f"<div class='hint'>{_fmt(wp.get('density_kg_m3'), 0)} kg/m³</div></div>"
        )
    else:
        parts.append(
            "<div class='card'><div class='label'>Peça</div>"
            "<div class='value'>Sem peça vinculada</div>"
            "<div class='hint'>valores-base do perfil (sem escalonamento)</div></div>"
        )
    parts.append(
        "<div class='card'><div class='label'>Faixa de ganhos</div>"
        f"<div class='value'>{_esc(tuning.get('band_name') or 'padrão/manual')}</div>"
        f"<div class='hint'>Kp {_fmt(tuning.get('kp'), 3)} · Ki {_fmt(tuning.get('ki'), 4)} · "
        f"Kd {_fmt(tuning.get('kd'), 1)} · SSR {_fmt(tuning.get('ssr_window_s'), 1)} s</div></div>"
    )
    parts.append("</div>")

    description = str(prof.get("description", "") or "").strip()
    if description:
        parts.append("<h2>Descrição e instruções do processo</h2>")
        parts.append(f"<p>{_esc(description).replace(chr(10), '<br>')}</p>")

    parts.append("<h2>Peça e escalonamento</h2>")
    if wp is not None:
        parts.append("<table class='kv'>")
        rows_kv = [
            ("Resumo", wp.get("summary_pt", "")),
            ("Geometria", wp.get("geometry_label", wp.get("geometry", ""))),
            ("Massa efetiva", f"{_fmt(wp.get('mass_kg'), 3)} kg" + (" (override manual)" if wp.get("mass_overridden") else " (calculada)")),
            ("Densidade em uso", f"{_fmt(wp.get('density_kg_m3'), 0)} kg/m³"),
            ("Seção crítica", f"{_fmt(wp.get('section_mm'), 2)} mm ({_fmt(wp.get('section_in'), 3)} in)"),
            ("Volume", f"{_fmt(wp.get('volume_cm3'), 3)} cm³"),
            ("Massa térmica relativa", f"{_fmt(wp.get('thermal_mass_rel'), 3)}× (referência 1 kg)"),
        ]
        if wp.get("geometry") == "cilindro_solido":
            rows_kv.append(("Dimensões", f"Ø {_fmt(wp.get('diameter_mm'), 2)} × {_fmt(wp.get('length_mm'), 2)} mm"))
        elif wp.get("geometry") == "tubo_oco":
            rows_kv.append((
                "Dimensões",
                f"Ø externo {_fmt(wp.get('diameter_mm'), 2)} mm · Ø interno "
                f"{_fmt(wp.get('inner_diameter_mm'), 2)} mm × {_fmt(wp.get('length_mm'), 2)} mm",
            ))
        elif wp.get("geometry") == "bloco":
            rows_kv.append((
                "Dimensões",
                f"{_fmt(wp.get('diameter_mm'), 2)} × {_fmt(wp.get('width_mm'), 2)} × "
                f"{_fmt(wp.get('height_mm'), 2)} × {_fmt(wp.get('length_mm'), 2)} mm",
            ))
        rows_kv.append(("Origem", wp.get("source_type_label", wp.get("source_type", ""))))
        if wp.get("source_path"):
            rows_kv.append(("Arquivo CAD", wp.get("source_path")))
        if wp.get("hash_sha256"):
            rows_kv.append(("Hash SHA-256", wp.get("hash_sha256")))
        if wp.get("cad_metrics_pt"):
            rows_kv.append(("Métricas CAD", wp.get("cad_metrics_pt")))
        for label, value in rows_kv:
            parts.append(f"<tr><th>{_esc(label)}</th><td>{_esc(value)}</td></tr>")
        parts.append("</table>")
    else:
        parts.append(
            "<p class='muted'>Nenhuma peça vinculada ao perfil: a ficha usa os valores-base do perfil "
            "sem escalonamento por geometria/massa.</p>"
        )

    parts.append(f"<p><span class='badge{' warn' if scaling.get('changed_diffs') else ''}'>"
                 f"{_esc(scaling.get('note', ''))}</span></p>")
    changed = list(scaling.get("changed_diffs") or [])
    if changed:
        parts.append("<h3>Ajustes pela geometria/massa (base → ajustado)</h3><ul>")
        for diff in changed:
            parts.append(
                f"<li>Seg {int(diff.get('segment_index', 0)) + 1} ({_esc(diff.get('segment_name', ''))}) — "
                f"{_esc(diff.get('label', diff.get('field', '')))}: "
                f"{_fmt(diff.get('base_value'), 3)} → {_fmt(diff.get('adjusted_value'), 3)} "
                f"{_esc(diff.get('unit', ''))}"
                + (f" [{_esc(diff.get('rule', ''))}]" if diff.get("rule") else "")
                + (f" (limitado: {_esc(diff.get('clamped'))})" if diff.get("clamped") else "")
                + "</li>"
            )
        parts.append("</ul>")

    parts.append("<h2>Etapas do processo</h2>")
    parts.append("<table><thead><tr>")
    for heading in (
        "#",
        "Etapa",
        "Alvo (°C)",
        "Rampa (°C/h · °C/min)",
        "Patamar",
        "Resfriamento",
        "Duração estimada",
        "Acumulado",
    ):
        parts.append(f"<th>{_esc(heading)}</th>")
    parts.append("</tr></thead><tbody>")
    for seg in segments:
        cls = " class='adjusted'" if seg.get("adjusted") else ""
        ramp = (
            f"{_fmt(seg.get('ramp_rate_c_h'), 1)} °C/h<br>"
            f"<span class='muted'>{_fmt(seg.get('ramp_rate_c_min'), 2)} °C/min</span>"
        )
        if seg.get("adjusted"):
            ramp += "<br><span class='badge warn'>ajustado</span>"
        parts.append(f"<tr{cls}>")
        parts.append(f"<td>{int(seg.get('index', 0))}</td>")
        parts.append(f"<td><b>{_esc(seg.get('name', ''))}</b></td>")
        parts.append(f"<td>{_fmt(seg.get('target_c'), 1)}</td>")
        parts.append(f"<td>{ramp}</td>")
        parts.append(f"<td>{_esc(_soak_text(seg))}</td>")
        parts.append(f"<td>{_esc(_cooling_text(seg))}</td>")
        parts.append(f"<td>{_esc(format_duration_pt(seg.get('planned_total_s', 0.0)))}</td>")
        parts.append(f"<td>{_esc(format_duration_pt(seg.get('planned_end_s', 0.0)))}</td>")
        parts.append("</tr>")
    parts.append("</tbody></table>")

    if any(bool(s.get("supervision")) for s in segments):
        parts.append("<h2>Supervisão de processo e ações</h2>")
        parts.append("<table><thead><tr>")
        for heading in (
            "#",
            "Desvio atenção/crítico (°C)",
            "ΔT máx (°C)",
            "dPV/dt máx (°C/min)",
            "Atraso sensor máx (s)",
            "Ações (atenção / crítico / runaway / ΔT / atraso)",
        ):
            parts.append(f"<th>{_esc(heading)}</th>")
        parts.append("</tr></thead><tbody>")
        for seg in segments:
            sup = seg.get("supervision") or {}
            if not sup:
                continue
            actions = (
                f"{sup.get('warn_action', '')} / {sup.get('crit_action', '')} / "
                f"{sup.get('runaway_action', '')} / {sup.get('delta_t_action', '')} / "
                f"{sup.get('sensor_lag_action', '')}"
            )
            parts.append(
                f"<tr><td>{int(seg.get('index', 0))}</td>"
                f"<td>{_fmt(sup.get('deviation_warn_c'), 1)} / {_fmt(sup.get('deviation_crit_c'), 1)}</td>"
                f"<td>{_fmt(sup.get('delta_t_max_c'), 1)}</td>"
                f"<td>{_fmt(sup.get('max_dpvdt_c_min'), 1)}</td>"
                f"<td>{_fmt(sup.get('sensor_lag_max_s'), 0)}</td>"
                f"<td>{_esc(actions)}</td></tr>"
            )
        parts.append("</tbody></table>")

    parts.append("<h2>Segurança e limites</h2>")
    parts.append("<table class='kv'>")
    for label, value in (
        (
            "Escala por massa",
            f"×{_fmt(safety.get('load_scale_factor'), 2)}"
            + (
                f" (carga {_fmt(safety.get('load_mass_kg'), 3)} kg)"
                if _finite(safety.get("load_mass_kg"))
                else " (sem peça: limites-base)"
            ),
        ),
        (
            "Limites escalados",
            f"sensor congelado {_fmt(safety.get('freeze_time_s'), 0)} s · "
            f"overshoot SP +{_fmt(safety.get('sp_overshoot_margin_c'), 1)} °C por "
            f"{_fmt(safety.get('sp_overshoot_time_s'), 0)} s · "
            f"runaway {_fmt(safety.get('runaway_rise_c'), 1)} °C",
        ),
        (
            "Temperatura máxima / teto",
            f"perfil {_fmt(prof.get('max_temp_c'), 1)} °C · "
            f"margem de sobretemperatura {_fmt(safety.get('overtemp_margin_c'), 1)} °C · "
            f"teto absoluto {_fmt(safety.get('hard_max_c'), 1)} °C",
        ),
    ):
        parts.append(f"<tr><th>{_esc(label)}</th><td>{_esc(value)}</td></tr>")
    parts.append("</table>")
    parts.append(
        "<p class='small muted'>Em <b>FAULT</b> o duty é forçado a 0% e o perfil não é retomado "
        "automaticamente; é necessário eliminar a causa e confirmar o reset manualmente. "
        "Mantenha o corte físico independente do aquecedor ativo e testado.</p>"
    )

    if warnings:
        parts.append("<h2>Avisos</h2><div class='notice'><ul>")
        for warning in warnings:
            parts.append(f"<li>{_esc(warning)}</li>")
        parts.append("</ul></div>")

    if sheet.get("notes"):
        parts.append("<h2>Observações do operador</h2>")
        parts.append(f"<p>{_esc(sheet.get('notes')).replace(chr(10), '<br>')}</p>")

    parts.append(
        "<div class='signatures'>"
        f"<div class='signature'>{_task_value('operator')}<br><b>Executante</b> · data/hora: __________</div>"
        f"<div class='signature'>{_task_value('reviewer')}<br><b>Revisor</b> · data/hora: __________</div>"
        f"<div class='signature'>{_task_value('supervisor')}<br><b>Supervisor</b> · data/hora: __________</div>"
        "</div>"
    )
    parts.append(f"<div class='footer'>{_esc(sheet.get('disclaimer', SHEET_DISCLAIMER_PT))}</div>")
    parts.append("</main></body></html>")
    return "\n".join(parts) + "\n"


def render_process_sheet_markdown(sheet: dict[str, Any]) -> str:
    """Renderiza a ficha em Markdown (pt-BR), com as mesmas seções do HTML."""
    prof = sheet.get("profile", {})
    wp = sheet.get("workpiece")
    scaling = sheet.get("scaling", {})
    carb = sheet.get("carburizing", {})
    safety = sheet.get("safety", {})
    tuning = sheet.get("load_tuning", {})
    segments = list(sheet.get("segments", []))
    warnings = list(sheet.get("warnings", []))

    lines: list[str] = []
    lines.append(f"# Ficha de processo — {prof.get('name', '')}")
    lines.append("")
    lines.append(f"**Liga:** {prof.get('material', '')} · **Aplicação:** {prof.get('material_application', '')}")
    lines.append("")
    meta = [f"Gerada em {sheet.get('generated_at', '')}"]
    meta.append(f"Temperatura inicial de referência: {_fmt(sheet.get('start_temp_c'), 1)} °C")
    if sheet.get("operator"):
        meta.append(f"Operador: {sheet.get('operator')}")
    if sheet.get("lot"):
        meta.append(f"Lote/peça: {sheet.get('lot')}")
    lines.append(" · ".join(meta))
    lines.append("")
    _task = sheet.get("task") or {}
    lines.append(f"- **ID do lote/peça:** {_task.get('task_id') or 'não informado'}")
    lines.append(f"- **Executante:** {_task.get('operator') or 'não informado'}")
    lines.append(f"- **Revisor:** {_task.get('reviewer') or 'não informado'}")
    lines.append(f"- **Supervisor:** {_task.get('supervisor') or 'não informado'}")
    lines.append("")
    lines.append(f"- **Duração estimada (fases controladas):** {sheet.get('duration_label', format_duration_pt(sheet.get('duration_s', 0.0)))}")
    lines.append(f"- **Temperatura máxima:** {_fmt(prof.get('max_temp_c'), 1)} °C")
    lines.append(f"- **Segmentos:** {len(segments)}")
    if wp is not None:
        lines.append(f"- **Peça:** {wp.get('summary_pt', '')}")
    lines.append(
        f"- **Faixa de ganhos:** {tuning.get('band_name') or 'padrão/manual'} "
        f"(Kp {_fmt(tuning.get('kp'), 3)}, Ki {_fmt(tuning.get('ki'), 4)}, "
        f"Kd {_fmt(tuning.get('kd'), 1)}, SSR {_fmt(tuning.get('ssr_window_s'), 1)} s)"
    )
    lines.append("")

    if carb.get("enabled"):
        lines.append("> **Ciclo de cementação em caixa / processo longo.** " + str(carb.get("disclaimer", CASE_DEPTH_DISCLAIMER_PT)))
        lines.append(">")
        if _finite(carb.get("case_depth_estimate_mm")):
            text = f"> Camada estimada (indicativa): **{_fmt(carb.get('case_depth_estimate_mm'), 3)} mm**"
            if _finite(carb.get("case_depth_target_mm")):
                text += f" · alvo informado: {_fmt(carb.get('case_depth_target_mm'), 3)} mm"
            lines.append(text)
            lines.append(">")
        if carb.get("box_seal_required"):
            lines.append("> **Vedação da caixa exige confirmação manual antes do início.**")
            lines.append(">")
        if carb.get("require_aux_sensor"):
            lines.append("> **Termopar auxiliar/de carga obrigatório.**")
            lines.append(">")
        preflight = list(carb.get("preflight_items") or [])
        if preflight:
            lines.append("> **Checklist de pré-voo:**")
            for item in preflight:
                lines.append(f"> - {item}")
        lines.append("")

    description = str(prof.get("description", "") or "").strip()
    if description:
        lines.append("## Descrição e instruções do processo")
        lines.append("")
        lines.append(description)
        lines.append("")

    lines.append("## Peça e escalonamento")
    lines.append("")
    if wp is not None:
        lines.append(f"- **Resumo:** {wp.get('summary_pt', '')}")
        lines.append(f"- **Geometria:** {wp.get('geometry_label', wp.get('geometry', ''))}")
        lines.append(
            f"- **Massa efetiva:** {_fmt(wp.get('mass_kg'), 3)} kg "
            f"({'override manual' if wp.get('mass_overridden') else 'calculada'})"
        )
        lines.append(f"- **Densidade em uso:** {_fmt(wp.get('density_kg_m3'), 0)} kg/m³")
        lines.append(
            f"- **Seção crítica:** {_fmt(wp.get('section_mm'), 2)} mm ({_fmt(wp.get('section_in'), 3)} in)"
        )
        lines.append(f"- **Volume:** {_fmt(wp.get('volume_cm3'), 3)} cm³")
        lines.append(f"- **Massa térmica relativa:** {_fmt(wp.get('thermal_mass_rel'), 3)}×")
        lines.append(f"- **Origem:** {wp.get('source_type_label', wp.get('source_type', ''))}")
        if wp.get("source_path"):
            lines.append(f"- **Arquivo CAD:** {wp.get('source_path')}")
        if wp.get("hash_sha256"):
            lines.append(f"- **Hash SHA-256:** {wp.get('hash_sha256')}")
        if wp.get("cad_metrics_pt"):
            lines.append(f"- **Métricas CAD:** {wp.get('cad_metrics_pt')}")
    else:
        lines.append("Nenhuma peça vinculada ao perfil: valores-base sem escalonamento.")
    lines.append("")
    lines.append(f"**Escalonamento:** {scaling.get('note', '')}")
    changed = list(scaling.get("changed_diffs") or [])
    if changed:
        lines.append("")
        lines.append("### Ajustes pela geometria/massa")
        for diff in changed:
            text = (
                f"- Seg {int(diff.get('segment_index', 0)) + 1} ({diff.get('segment_name', '')}) — "
                f"{diff.get('label', diff.get('field', ''))}: "
                f"{_fmt(diff.get('base_value'), 3)} → {_fmt(diff.get('adjusted_value'), 3)} "
                f"{diff.get('unit', '')}"
            )
            if diff.get("rule"):
                text += f" [{diff.get('rule')}]"
            if diff.get("clamped"):
                text += f" (limitado: {diff.get('clamped')})"
            lines.append(text)
    lines.append("")

    lines.append("## Etapas do processo")
    lines.append("")
    lines.append(
        "| # | Etapa | Alvo (°C) | Rampa (°C/h · °C/min) | Patamar | Resfriamento | Duração estimada | Acumulado |"
    )
    lines.append("|---:|---|---:|---|---|---|---|---|")
    for seg in segments:
        ramp = f"{_fmt(seg.get('ramp_rate_c_h'), 1)} · {_fmt(seg.get('ramp_rate_c_min'), 2)}"
        if seg.get("adjusted"):
            ramp += " (ajustado)"
        lines.append(
            "| "
            + " | ".join(
                [
                    str(int(seg.get("index", 0))),
                    _md_cell(seg.get("name", "")),
                    _md_cell(_fmt(seg.get("target_c"), 1)),
                    _md_cell(ramp),
                    _md_cell(_soak_text(seg)),
                    _md_cell(_cooling_text(seg)),
                    _md_cell(format_duration_pt(seg.get("planned_total_s", 0.0))),
                    _md_cell(format_duration_pt(seg.get("planned_end_s", 0.0))),
                ]
            )
            + " |"
        )
    lines.append("")

    if any(bool(s.get("supervision")) for s in segments):
        lines.append("## Supervisão de processo e ações")
        lines.append("")
        lines.append(
            "| # | Desvio atenção/crítico (°C) | ΔT máx (°C) | dPV/dt máx (°C/min) | "
            "Atraso sensor máx (s) | Ações (atenção / crítico / runaway / ΔT / atraso) |"
        )
        lines.append("|---:|---|---:|---:|---:|---|")
        for seg in segments:
            sup = seg.get("supervision") or {}
            if not sup:
                continue
            actions = (
                f"{sup.get('warn_action', '')} / {sup.get('crit_action', '')} / "
                f"{sup.get('runaway_action', '')} / {sup.get('delta_t_action', '')} / "
                f"{sup.get('sensor_lag_action', '')}"
            )
            lines.append(
                "| "
                + " | ".join(
                    [
                        str(int(seg.get("index", 0))),
                        f"{_fmt(sup.get('deviation_warn_c'), 1)} / {_fmt(sup.get('deviation_crit_c'), 1)}",
                        _fmt(sup.get("delta_t_max_c"), 1),
                        _fmt(sup.get("max_dpvdt_c_min"), 1),
                        _fmt(sup.get("sensor_lag_max_s"), 0),
                        _md_cell(actions),
                    ]
                )
                + " |"
            )
        lines.append("")

    lines.append("## Segurança e limites")
    lines.append("")
    scale_text = f"×{_fmt(safety.get('load_scale_factor'), 2)}"
    if _finite(safety.get("load_mass_kg")):
        scale_text += f" (carga {_fmt(safety.get('load_mass_kg'), 3)} kg)"
    else:
        scale_text += " (sem peça: limites-base)"
    lines.append(f"- **Escala por massa:** {scale_text}")
    lines.append(
        f"- **Limites escalados:** sensor congelado {_fmt(safety.get('freeze_time_s'), 0)} s · "
        f"overshoot SP +{_fmt(safety.get('sp_overshoot_margin_c'), 1)} °C por "
        f"{_fmt(safety.get('sp_overshoot_time_s'), 0)} s · runaway {_fmt(safety.get('runaway_rise_c'), 1)} °C"
    )
    lines.append(
        f"- **Temperatura máxima / teto:** perfil {_fmt(prof.get('max_temp_c'), 1)} °C · "
        f"margem {_fmt(safety.get('overtemp_margin_c'), 1)} °C · teto absoluto {_fmt(safety.get('hard_max_c'), 1)} °C"
    )
    lines.append("")
    lines.append(
        "Em **FAULT** o duty é forçado a 0% e o perfil não é retomado automaticamente; "
        "elimine a causa e confirme o reset manualmente. Mantenha o corte físico independente ativo."
    )
    lines.append("")

    if warnings:
        lines.append("## Avisos")
        lines.append("")
        for warning in warnings:
            lines.append(f"- {warning}")
        lines.append("")

    if sheet.get("notes"):
        lines.append("## Observações do operador")
        lines.append("")
        lines.append(str(sheet.get("notes")))
        lines.append("")

    lines.append("---")
    lines.append("")
    _task = sheet.get("task") or {}
    lines.append(
        f"Executante ({_task.get('operator') or 'não informado'}): ____________________  Data/hora: ____________________"
    )
    lines.append(
        f"Revisor ({_task.get('reviewer') or 'não informado'}): ____________________  Data/hora: ____________________"
    )
    lines.append(
        f"Supervisor ({_task.get('supervisor') or 'não informado'}): ____________________  Data/hora: ____________________"
    )
    lines.append("")
    lines.append(f"_{sheet.get('disclaimer', SHEET_DISCLAIMER_PT)}_")
    lines.append("")
    return "\n".join(lines)
