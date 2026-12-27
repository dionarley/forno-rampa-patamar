"""Relatório de rampas pós-tratamento (opcional) a partir do CSV de telemetria.

O módulo é puro: recebe linhas (``dict``/mapeamentos com as 8 colunas do CSV
``timestamp_iso, elapsed_s, state, seg_idx, sp_c, pv_c, duty_pct, fault_code``)
e, opcionalmente, o perfil planejado/metadados laterais, e devolve métricas
por segmento (rampas, patamares, resfriamento, pausas, desvios e falhas) e
renderizadores HTML/Markdown prontos para consulta/impressão.

Critérios de status são **indicativos** (não certificam o tratamento):
``ok``, ``atencao``, ``falha`` ou ``incompleto``.
"""

from __future__ import annotations

import html
import math
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from .geometry import WorkpieceSpec
from .process_sheet import plan_profile_segments
from .profile import Profile
from .profile_scaler import format_duration_pt
from .task_record import TaskRecord
from .state_machine import STATE_LABELS_PT

REPORT_SCHEMA_VERSION = 1

STATUS_LABELS_PT: dict[str, str] = {
    "ok": "OK (indicativo)",
    "atencao": "Atenção",
    "falha": "Falha",
    "incompleto": "Incompleto",
}

STATUS_BADGE_CLASSES: dict[str, str] = {
    "ok": "ok",
    "atencao": "warn",
    "falha": "danger",
    "incompleto": "warn",
}

STATE_ORDER_PT: tuple[str, ...] = ("IDLE", "RAMP", "SOAK", "COOL", "HOLD", "DONE", "FAULT")

REPORT_METHODOLOGY_PT = (
    "Relatório indicativo gerado a partir do CSV de telemetria. As taxas reais "
    "de rampa/resfriamento são estimadas por regressão linear sobre PV no "
    "respectivo estado; o resfriamento natural final não é estimado no tempo "
    "planejado. Ruído do termopar, taxa de amostragem, pausas e limites "
    "escalados podem alterar os valores. Não substitui registros metrológicos, "
    "laudos ou a avaliação do responsável técnico."
)


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _opt_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _as_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()


def _parse_row(row: Any) -> dict[str, Any] | None:
    if isinstance(row, Mapping):

        def get(key: str, default: Any = None) -> Any:
            return row.get(key, default)

    else:

        def get(key: str, default: Any = None) -> Any:
            return getattr(row, key, default)

    raw_elapsed = get("elapsed_s", None)
    if raw_elapsed is None or isinstance(raw_elapsed, bool):
        return None
    try:
        elapsed = float(raw_elapsed)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(elapsed):
        return None
    raw_seg = get("seg_idx", 0)
    try:
        seg_idx = int(float(raw_seg)) if raw_seg not in (None, "") else 0
    except (TypeError, ValueError):
        seg_idx = 0
    if seg_idx < 0:
        seg_idx = 0
    return {
        "elapsed_s": float(elapsed),
        "timestamp_iso": _as_text(get("timestamp_iso", "")),
        "state": _as_text(get("state", "")).upper(),
        "seg_idx": int(seg_idx),
        "sp_c": _opt_float(get("sp_c", None)),
        "pv_c": _opt_float(get("pv_c", None)),
        "duty_pct": _opt_float(get("duty_pct", None)),
        "fault_code": _as_text(get("fault_code", "")),
    }


def _slope_per_h(points: list[tuple[float, float | None, float | None]], key: str) -> float | None:
    """Inclinação por regressão linear (y em °C, t em s) convertida para °C/h."""
    samples: list[tuple[float, float]] = []
    for t_s, pv, sp in points:
        value = pv if key == "pv_c" else sp
        if value is not None and math.isfinite(value) and math.isfinite(t_s):
            samples.append((float(t_s), float(value)))
    if len(samples) < 2:
        return None
    n = float(len(samples))
    mean_t = sum(t for t, _ in samples) / n
    mean_y = sum(y for _, y in samples) / n
    denom = sum((t - mean_t) ** 2 for t, _ in samples)
    if denom <= 1e-12:
        return None
    numer = sum((t - mean_t) * (y - mean_y) for t, y in samples)
    slope_per_s = numer / denom
    return float(slope_per_s * 3600.0)


def _summary_stats(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "max": None, "mean": None}
    return {
        "min": float(min(values)),
        "max": float(max(values)),
        "mean": float(sum(values) / len(values)),
    }


def _select_metadata_cycle(
    metadata: Mapping[str, Any] | None,
    cycle_index: int,
    cycle_count: int,
    warnings: list[str],
) -> dict[str, Any] | None:
    if not isinstance(metadata, Mapping):
        return None
    cycles = metadata.get("cycles")
    if isinstance(cycles, list) and cycles:
        if len(cycles) != cycle_count:
            warnings.append(
                f"Metadados laterais têm {len(cycles)} ciclo(s), mas o CSV tem {cycle_count}; "
                "os metadados foram associados pela posição disponível."
            )
        if cycle_index < len(cycles):
            chosen = cycles[cycle_index]
        else:
            chosen = cycles[-1]
        return dict(chosen) if isinstance(chosen, Mapping) else None
    if any(k in metadata for k in ("profile", "effective_profile", "workpiece", "scaling", "task")):
        return dict(metadata)
    return None


def _profile_from_metadata(
    meta: Mapping[str, Any] | None,
    warnings: list[str],
) -> tuple[Profile | None, dict[str, Any]]:
    """Extrai perfil planejado e resumo da peça dos metadados laterais."""
    info: dict[str, Any] = {}
    planned: Profile | None = None
    if not isinstance(meta, Mapping):
        return None, info
    raw_profile = meta.get("profile")
    if isinstance(raw_profile, Mapping):
        info["name"] = _as_text(raw_profile.get("name"))
        info["material"] = _as_text(raw_profile.get("material"))
        info["max_temp_c"] = _opt_float(raw_profile.get("max_temp_c"))
    effective = meta.get("effective_profile")
    if isinstance(effective, Mapping):
        try:
            planned = Profile.from_dict(dict(effective))
        except (ValueError, TypeError) as exc:
            warnings.append(f"Perfil efetivo dos metadados ignorado: {exc}")
            planned = None
    if info.get("name") is None and planned is not None:
        info["name"] = planned.name
    if not info.get("name") and planned is not None:
        info["name"] = planned.name
    if not info.get("material") and planned is not None:
        info["material"] = planned.material
    if info.get("max_temp_c") is None and planned is not None:
        info["max_temp_c"] = float(planned.max_temp_c)

    wp_summary = ""
    if planned is not None and planned.workpiece is not None:
        wp_summary = planned.workpiece.summary_pt()
    elif isinstance(meta.get("workpiece"), Mapping):
        try:
            wp_summary = WorkpieceSpec.from_dict(dict(meta["workpiece"])).summary_pt()
        except (ValueError, TypeError):
            wp_summary = ""
    info["workpiece_summary"] = wp_summary
    info["profile_hash"] = _as_text(meta.get("profile_hash"))
    return planned, info


def analyze_telemetry(
    rows: Iterable[Any],
    *,
    profile: Profile | None = None,
    metadata: Mapping[str, Any] | None = None,
    tolerance_c: float | None = None,
    start_temp_c: float = 25.0,
    cycle_index: int | None = None,
    source_name: str = "",
    task_record: TaskRecord | Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Analisa a telemetria e devolve o relatório estruturado de rampas.

    O CSV pode conter vários ciclos: um novo ciclo começa quando ``elapsed_s``
    volta a diminuir (o motor zera o cronômetro ao iniciar). Por padrão usa o
    último ciclo (``cycle_index=None``); informe ``cycle_index`` para escolher
    outro (0 = primeiro).  Levanta ``ValueError`` se não houver amostras válidas.
    """
    warnings: list[str] = []
    valid: list[dict[str, Any]] = []
    skipped = 0
    for row in rows:
        parsed = _parse_row(row)
        if parsed is None:
            skipped += 1
        else:
            valid.append(parsed)
    if not valid:
        raise ValueError("CSV sem amostras de telemetria válidas (elapsed_s numérico)")

    cycles: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    prev_elapsed: float | None = None
    for row in valid:
        if prev_elapsed is not None and row["elapsed_s"] < prev_elapsed - 1e-6:
            cycles.append(current)
            current = []
        current.append(row)
        prev_elapsed = row["elapsed_s"]
    if current:
        cycles.append(current)
    cycle_count = len(cycles)
    if cycle_index is None:
        chosen_idx = cycle_count - 1
    else:
        try:
            chosen_idx = int(cycle_index)
        except (TypeError, ValueError) as exc:
            raise ValueError("cycle_index inválido") from exc
        if chosen_idx < 0:
            chosen_idx += cycle_count
        if not (0 <= chosen_idx < cycle_count):
            raise ValueError(
                f"cycle_index {cycle_index!r} fora da faixa (CSV tem {cycle_count} ciclo(s))"
            )
    selected = cycles[chosen_idx]

    meta_cycle = _select_metadata_cycle(metadata, chosen_idx, cycle_count, warnings)
    meta_planned, meta_info = _profile_from_metadata(meta_cycle, warnings)
    _meta_task = (
        TaskRecord.from_dict(meta_cycle.get("task"))
        if meta_cycle is not None and isinstance(meta_cycle.get("task"), Mapping)
        else TaskRecord()
    )
    if isinstance(task_record, TaskRecord):
        _explicit_task = TaskRecord(**task_record.to_dict())
    elif isinstance(task_record, Mapping):
        _explicit_task = TaskRecord.from_dict(task_record)
    else:
        _explicit_task = TaskRecord()
    # O sidecar do ciclo (carimbado na execução) tem precedência sobre o rascunho atual.
    task = _meta_task if not _meta_task.is_empty() else _explicit_task

    if profile is not None:
        if not isinstance(profile, Profile):
            raise TypeError("profile deve ser um Profile")
        profile.validated()
        planned_profile = profile
    else:
        planned_profile = meta_planned

    planned_segments = list(planned_profile.segments) if planned_profile is not None else []
    plan = (
        plan_profile_segments(planned_profile, float(start_temp_c))
        if planned_profile is not None
        else []
    )
    tolerance_default = (
        float(tolerance_c)
        if tolerance_c is not None and _finite(tolerance_c) and float(tolerance_c) > 0.0
        else 3.0
    )

    # ---- agregação temporal (intervalos entre amostras) --------------------
    state_count: dict[str, int] = {}
    state_time: dict[str, float] = {}
    state_first_seen: list[str] = []
    seg_state_time: dict[tuple[int, str], float] = {}
    seg_rows: dict[int, list[dict[str, Any]]] = {}
    soak_in_band_time: dict[int, float] = {}
    for row in selected:
        state = row["state"] or "DESCONHECIDO"
        state_count[state] = state_count.get(state, 0) + 1
        if state not in state_first_seen:
            state_first_seen.append(state)
        seg_rows.setdefault(row["seg_idx"], []).append(row)
    for i in range(len(selected) - 1):
        row = selected[i]
        nxt = selected[i + 1]
        dt = max(0.0, float(nxt["elapsed_s"]) - float(row["elapsed_s"]))
        if dt <= 0.0:
            continue
        state = row["state"] or "DESCONHECIDO"
        state_time[state] = state_time.get(state, 0.0) + dt
        key = (row["seg_idx"], state)
        seg_state_time[key] = seg_state_time.get(key, 0.0) + dt
        if state == "SOAK" and row["pv_c"] is not None:
            sg_idx = row["seg_idx"]
            if 0 <= sg_idx < len(planned_segments):
                seg_p = planned_segments[sg_idx]
                target: float | None = float(seg_p.target_c)
                tol = float(seg_p.effective_soak_tolerance_c(tolerance_default))
            else:
                target = row["sp_c"]
                tol = tolerance_default
            if target is not None and abs(float(row["pv_c"]) - target) <= tol + 1e-9:
                soak_in_band_time[sg_idx] = soak_in_band_time.get(sg_idx, 0.0) + dt

    first = selected[0]
    last = selected[-1]
    start_elapsed = float(first["elapsed_s"])
    end_elapsed = float(last["elapsed_s"])
    duration_s = max(0.0, end_elapsed - start_elapsed)

    # ---- estatísticas gerais ------------------------------------------------
    pv_vals = [float(r["pv_c"]) for r in selected if r["pv_c"] is not None]
    sp_vals = [float(r["sp_c"]) for r in selected if r["sp_c"] is not None]
    duty_vals = [float(r["duty_pct"]) for r in selected if r["duty_pct"] is not None]
    max_dev_c: float | None = None
    max_dev_row: dict[str, Any] | None = None
    for row in selected:
        if row["sp_c"] is None or row["pv_c"] is None:
            continue
        dev = abs(float(row["sp_c"]) - float(row["pv_c"]))
        if max_dev_c is None or dev > max_dev_c + 1e-12:
            max_dev_c = dev
            max_dev_row = row
    pv_stats = _summary_stats(pv_vals)
    duty_stats = _summary_stats(duty_vals)

    pv_max_row: dict[str, Any] | None = None
    if pv_vals:
        max_pv = max(pv_vals)
        for row in selected:
            if row["pv_c"] is not None and abs(float(row["pv_c"]) - max_pv) <= 1e-12:
                pv_max_row = row
                break

    faults: list[dict[str, Any]] = []
    prev_fault = ""
    for row in selected:
        code = row["fault_code"]
        if code:
            if code != prev_fault:
                faults.append(
                    {
                        "elapsed_s": float(row["elapsed_s"]),
                        "timestamp_iso": row["timestamp_iso"],
                        "state": row["state"],
                        "seg_idx": int(row["seg_idx"]),
                        "code": code,
                    }
                )
            prev_fault = code
        else:
            prev_fault = ""
    fault_codes_all: list[str] = []
    for item in faults:
        if item["code"] not in fault_codes_all:
            fault_codes_all.append(item["code"])
    for row in selected:
        if row["state"] == "FAULT" and not fault_codes_all:
            fault_codes_all.append("FAULT")

    # ---- por segmento -------------------------------------------------------
    segments: list[dict[str, Any]] = []
    for seg_id in sorted(seg_rows.keys()):
        srows = seg_rows[seg_id]
        s_first, s_last = srows[0], srows[-1]
        planned_seg = (
            planned_segments[seg_id] if 0 <= seg_id < len(planned_segments) else None
        )
        plan_item = plan[seg_id] if 0 <= seg_id < len(plan) else None
        states_seen: list[str] = []
        for row in srows:
            state = row["state"] or "DESCONHECIDO"
            if state not in states_seen:
                states_seen.append(state)
        seg_faults: list[str] = []
        for row in srows:
            if row["fault_code"] and row["fault_code"] not in seg_faults:
                seg_faults.append(row["fault_code"])
        seg_pv = [float(r["pv_c"]) for r in srows if r["pv_c"] is not None]
        seg_sp = [float(r["sp_c"]) for r in srows if r["sp_c"] is not None]
        seg_duty = [float(r["duty_pct"]) for r in srows if r["duty_pct"] is not None]
        pv_s = _summary_stats(seg_pv)
        duty_s = _summary_stats(seg_duty)

        seg_max_dev: float | None = None
        seg_max_dev_row: dict[str, Any] | None = None
        for row in srows:
            if row["sp_c"] is None or row["pv_c"] is None:
                continue
            dev = abs(float(row["sp_c"]) - float(row["pv_c"]))
            if seg_max_dev is None or dev > seg_max_dev + 1e-12:
                seg_max_dev = dev
                seg_max_dev_row = row

        seg_time_total = sum(
            value for (sid, _st), value in seg_state_time.items() if sid == seg_id
        )
        ramp_dur = seg_state_time.get((seg_id, "RAMP"), 0.0)
        soak_dur = seg_state_time.get((seg_id, "SOAK"), 0.0)
        cool_dur = seg_state_time.get((seg_id, "COOL"), 0.0)
        hold_dur = seg_state_time.get((seg_id, "HOLD"), 0.0)

        ramp_points = [
            (float(r["elapsed_s"]), r["pv_c"], r["sp_c"])
            for r in srows
            if r["state"] == "RAMP"
        ]
        cool_points = [
            (float(r["elapsed_s"]), r["pv_c"], r["sp_c"])
            for r in srows
            if r["state"] == "COOL"
        ]
        ramp_pv_rate = _slope_per_h(ramp_points, "pv_c")
        ramp_sp_rate = _slope_per_h(ramp_points, "sp_c")
        cool_pv_rate = _slope_per_h(cool_points, "pv_c")
        cool_sp_rate = _slope_per_h(cool_points, "sp_c")

        planned_ramp_rate = (
            float(planned_seg.ramp_rate_c_h) if planned_seg is not None else None
        )
        ramp_ratio = (
            100.0 * abs(ramp_pv_rate) / planned_ramp_rate
            if ramp_pv_rate is not None
            and planned_ramp_rate is not None
            and planned_ramp_rate > 0.0
            else None
        )
        planned_cool_rate: float | None = None
        if plan_item is not None and plan_item.get("cooling_planned_rate_c_h") is not None:
            planned_cool_rate = float(plan_item["cooling_planned_rate_c_h"])
        cool_ratio = (
            100.0 * abs(cool_pv_rate) / planned_cool_rate
            if cool_pv_rate is not None
            and planned_cool_rate is not None
            and planned_cool_rate > 0.0
            else None
        )

        soak_rows = [r for r in srows if r["state"] == "SOAK"]
        soak_pv_vals = [float(r["pv_c"]) for r in soak_rows if r["pv_c"] is not None]
        soak_sp_vals = [float(r["sp_c"]) for r in soak_rows if r["sp_c"] is not None]
        if planned_seg is not None:
            soak_target: float | None = float(planned_seg.target_c)
            soak_tol = float(planned_seg.effective_soak_tolerance_c(tolerance_default))
            soak_strategy = str(planned_seg.soak_strategy)
        else:
            soak_target = soak_sp_vals[-1] if soak_sp_vals else None
            soak_tol = tolerance_default
            soak_strategy = ""
        soak_max_dev: float | None = None
        if soak_target is not None and soak_pv_vals:
            soak_max_dev = max(abs(v - soak_target) for v in soak_pv_vals)
        in_band_s = soak_in_band_time.get(seg_id, 0.0)
        in_band_pct = (100.0 * in_band_s / soak_dur) if soak_dur > 0.0 else None
        soak_stats = _summary_stats(soak_pv_vals)

        target_value: float | None
        if planned_seg is not None:
            target_value = float(planned_seg.target_c)
        elif seg_sp:
            target_value = float(seg_sp[-1])
        else:
            target_value = None

        planned_ramp_s = float(plan_item["ramp_s"]) if plan_item is not None else None
        planned_soak_s = float(plan_item["soak_s"]) if plan_item is not None else None
        planned_soak_active_s = (
            float(plan_item["soak_active_s"]) if plan_item is not None else None
        )
        planned_cool_s = (
            None
            if plan_item is None or plan_item.get("cool_s") is None
            else float(plan_item["cool_s"])
        )
        planned_seg_s = float(plan_item["total_s"]) if plan_item is not None else None
        natural_final = bool(plan_item.get("cooling_natural_final", False)) if plan_item else False

        reasons: list[str] = []
        faulty = (
            bool(seg_faults)
            or "FAULT" in states_seen
            or any(r["state"] == "FAULT" for r in srows)
        )
        if faulty:
            reasons.append(
                "Falha registrada: " + (", ".join(seg_faults) if seg_faults else "FAULT")
            )
        if hold_dur > 0.5:
            reasons.append(f"Pausa/HOLD de {format_duration_pt(hold_dur)}")
        if soak_dur > 0.0 and in_band_pct is not None and in_band_pct < 95.0:
            reasons.append(f"Patamar dentro da banda em {in_band_pct:.1f}% (< 95%)")
        warn_threshold = (
            float(planned_seg.deviation_warn_c) if planned_seg is not None else 10.0
        )
        if seg_max_dev is not None and seg_max_dev > warn_threshold + 1e-9:
            reasons.append(
                f"Desvio máximo |SP−PV| {seg_max_dev:.1f} °C > {warn_threshold:g} °C"
            )
        if (
            ramp_ratio is not None
            and planned_ramp_s is not None
            and planned_ramp_s >= 60.0
            and (ramp_ratio < 80.0 or ramp_ratio > 120.0)
        ):
            reasons.append(f"Taxa real de rampa {ramp_ratio:.0f}% da planejada")
        if planned_seg is not None:
            if (
                ramp_dur > 0.0
                and planned_ramp_s is not None
                and planned_ramp_s >= 60.0
            ):
                dev = abs(ramp_dur - planned_ramp_s) / planned_ramp_s
                if dev > 0.20:
                    reasons.append(
                        f"Duração da rampa {ramp_dur:.0f} s difere {dev * 100:.0f}% "
                        f"do planejado ({planned_ramp_s:.0f} s)"
                    )
            if (
                soak_dur > 0.0
                and planned_soak_s is not None
                and planned_soak_s >= 60.0
            ):
                dev = abs(soak_dur - planned_soak_s) / planned_soak_s
                if dev > 0.20:
                    reasons.append(
                        f"Duração do patamar {soak_dur:.0f} s difere {dev * 100:.0f}% "
                        f"do planejado ({planned_soak_s:.0f} s)"
                    )
            if (
                cool_dur > 0.0
                and planned_cool_s is not None
                and planned_cool_s >= 60.0
            ):
                dev = abs(cool_dur - planned_cool_s) / planned_cool_s
                if dev > 0.20:
                    reasons.append(
                        f"Duração do resfriamento {cool_dur:.0f} s difere {dev * 100:.0f}% "
                        f"do planejado ({planned_cool_s:.0f} s)"
                    )
            if (
                cool_ratio is not None
                and planned_cool_s is not None
                and planned_cool_s >= 60.0
                and (cool_ratio < 80.0 or cool_ratio > 120.0)
            ):
                reasons.append(
                    f"Taxa real de resfriamento {cool_ratio:.0f}% da planejada"
                )

        status = "falha" if faulty else ("atencao" if reasons else "ok")
        segments.append(
            {
                "index": seg_id + 1,
                "seg_idx": seg_id,
                "name": planned_seg.name if planned_seg is not None else f"Segmento {seg_id + 1}",
                "target_c": target_value,
                "states": states_seen,
                "samples": len(srows),
                "elapsed_start_s": float(s_first["elapsed_s"]),
                "elapsed_end_s": float(s_last["elapsed_s"]),
                "duration_s": float(seg_time_total),
                "ramp_duration_s": float(ramp_dur),
                "soak_duration_s": float(soak_dur),
                "cool_duration_s": float(cool_dur),
                "hold_duration_s": float(hold_dur),
                "planned_ramp_s": planned_ramp_s,
                "planned_soak_s": planned_soak_s,
                "planned_soak_active_s": planned_soak_active_s,
                "planned_cool_s": planned_cool_s,
                "planned_segment_s": planned_seg_s,
                "planned_available": planned_seg is not None,
                "pv_start_c": seg_pv[0] if seg_pv else None,
                "pv_end_c": seg_pv[-1] if seg_pv else None,
                "pv_min_c": pv_s["min"],
                "pv_max_c": pv_s["max"],
                "pv_mean_c": pv_s["mean"],
                "mean_duty_pct": duty_s["mean"],
                "max_duty_pct": duty_s["max"],
                "max_abs_dev_c": seg_max_dev,
                "max_abs_dev_elapsed_s": (
                    float(seg_max_dev_row["elapsed_s"]) if seg_max_dev_row else None
                ),
                "max_abs_dev_at": (
                    seg_max_dev_row["timestamp_iso"] if seg_max_dev_row else ""
                ),
                "max_abs_dev_state": (
                    seg_max_dev_row["state"] if seg_max_dev_row else ""
                ),
                "ramp_planned_rate_c_h": planned_ramp_rate,
                "ramp_pv_rate_c_h": ramp_pv_rate,
                "ramp_sp_rate_c_h": ramp_sp_rate,
                "ramp_rate_ratio_pct": ramp_ratio,
                "soak_target_c": soak_target,
                "soak_tolerance_c": soak_tol,
                "soak_strategy": soak_strategy,
                "soak_in_band_s": float(in_band_s),
                "soak_in_band_pct": in_band_pct,
                "soak_max_abs_dev_c": soak_max_dev,
                "soak_mean_pv_c": soak_stats["mean"],
                "soak_min_pv_c": soak_stats["min"],
                "soak_max_pv_c": soak_stats["max"],
                "cool_planned_rate_c_h": planned_cool_rate,
                "cool_pv_rate_c_h": cool_pv_rate,
                "cool_sp_rate_c_h": cool_sp_rate,
                "cool_rate_ratio_pct": cool_ratio,
                "cooling_controlled": (
                    bool(planned_seg.controlled_cooling) if planned_seg is not None else False
                ),
                "cooling_natural_final": natural_final,
                "fault_codes": seg_faults,
                "status": status,
                "status_label": STATUS_LABELS_PT[status],
                "reasons": reasons,
            }
        )

    # ---- resumo geral -------------------------------------------------------
    planned_total_s: float | None = None
    if plan:
        planned_total_s = float(sum(float(item["total_s"]) for item in plan))
    duration_delta_s = (
        float(duration_s - planned_total_s) if planned_total_s is not None else None
    )
    duration_ratio_pct = (
        100.0 * duration_s / planned_total_s
        if planned_total_s is not None and planned_total_s > 0.0
        else None
    )

    seg_statuses = [seg["status"] for seg in segments]
    final_state = last["state"] or "DESCONHECIDO"
    # Onde a telemetria encerra: última amostra do CSV x encerramento no sidecar.
    _meta_outcome = str((meta_cycle or {}).get("outcome") or "")
    _outcome_labels = {
        "completed": "Concluído",
        "completed_manual": "Concluído manualmente",
        "aborted": "Abortado",
        "fault": "Falha",
        "interrupted": "Interrompido (sem encerramento limpo)",
    }
    if _meta_outcome in _outcome_labels:
        _outcome = _meta_outcome
    elif final_state == "DONE":
        _outcome = "completed"
    elif final_state == "FAULT":
        _outcome = "fault"
    elif final_state == "IDLE":
        _outcome = "aborted"
    else:
        _outcome = ""
    _meta_final_elapsed = (meta_cycle or {}).get("final_elapsed_s")
    telemetry_end = {
        "outcome": _outcome,
        "outcome_label": _outcome_labels.get(_outcome, "Sem encerramento registrado"),
        "ended_at": str((meta_cycle or {}).get("finished_at") or last["timestamp_iso"] or ""),
        "last_timestamp_iso": last["timestamp_iso"],
        "final_state": final_state,
        "final_state_label": STATE_LABELS_PT.get(final_state, final_state),
        "final_elapsed_s": end_elapsed,
        "start_elapsed_s": start_elapsed,
        "sample_count": len(selected),
        "last_pv_c": last.get("pv_c"),
        "last_sp_c": last.get("sp_c"),
        "last_duty_pct": last.get("duty_pct"),
        "metadata_final_elapsed_s": (
            float(_meta_final_elapsed) if _finite(_meta_final_elapsed) else None
        ),
        "metadata_finished_at": str((meta_cycle or {}).get("finished_at") or ""),
        "truncated": bool(
            _finite(_meta_final_elapsed) and float(_meta_final_elapsed) > end_elapsed + 1.0
        ),
    }
    if any(st == "falha" for st in seg_statuses):
        overall_status = "falha"
    elif final_state != "DONE":
        overall_status = "incompleto"
    elif any(st == "atencao" for st in seg_statuses):
        overall_status = "atencao"
    else:
        overall_status = "ok"

    overall_reasons: list[str] = []
    if overall_status == "falha":
        overall_reasons.append(
            "Falha(s) registrada(s): " + (", ".join(fault_codes_all) if fault_codes_all else "FAULT")
        )
        for seg in segments:
            for reason in seg["reasons"]:
                if reason not in overall_reasons:
                    overall_reasons.append(reason)
    elif overall_status == "incompleto":
        overall_reasons.append(
            f"Ciclo não concluído: estado final {final_state} (esperado DONE)."
        )
        for seg in segments:
            for reason in seg["reasons"]:
                if reason not in overall_reasons:
                    overall_reasons.append(reason)
    elif overall_status == "atencao":
        for seg in segments:
            if seg["status"] != "ok":
                for reason in seg["reasons"]:
                    text = f"Seg {seg['index']}: {reason}"
                    if text not in overall_reasons:
                        overall_reasons.append(text)
    else:
        overall_reasons.append(
            "Ciclo concluído em DONE sem desvios relevantes dentro dos critérios indicativos."
        )

    states_summary: list[dict[str, Any]] = []
    ordered_states = [
        state for state in STATE_ORDER_PT if state in state_count or state in state_time
    ] + [state for state in state_first_seen if state not in STATE_ORDER_PT]
    for state in ordered_states:
        span = float(state_time.get(state, 0.0))
        pct = (100.0 * span / duration_s) if duration_s > 0.0 else 0.0
        label = STATE_LABELS_PT.get(state, state)
        if state == "DESCONHECIDO":
            label = "—"
        states_summary.append(
            {
                "state": state,
                "label": label,
                "samples": int(state_count.get(state, 0)),
                "duration_s": span,
                "pct": float(pct),
            }
        )

    profile_name = (
        planned_profile.name if planned_profile is not None else str(meta_info.get("name", ""))
    )
    material = (
        planned_profile.material
        if planned_profile is not None
        else str(meta_info.get("material", ""))
    )
    max_temp = (
        float(planned_profile.max_temp_c)
        if planned_profile is not None
        else meta_info.get("max_temp_c")
    )
    description = planned_profile.description if planned_profile is not None else ""
    wp_summary = (
        planned_profile.workpiece.summary_pt()
        if planned_profile is not None and planned_profile.workpiece is not None
        else str(meta_info.get("workpiece_summary", ""))
    )

    return {
        "document": "relatorio_rampas",
        "task": task.to_dict(),
        "telemetry_end": telemetry_end,
        "chart_series": _chart_series(selected),
        "schema_version": REPORT_SCHEMA_VERSION,
        "generated_at": _iso_now(),
        "source_name": str(source_name or ""),
        "cycle_count": int(cycle_count),
        "cycle_index": int(chosen_idx),
        "cycle_number": int(chosen_idx + 1),
        "start_temp_c": float(start_temp_c),
        "tolerance_c": float(tolerance_default),
        "profile": {
            "name": profile_name,
            "material": material,
            "description": description,
            "max_temp_c": max_temp,
            "segment_count": len(planned_segments) if planned_profile is not None else None,
            "executed_segment_count": len(segments),
            "is_carburizing": bool(
                planned_profile.is_carburizing if planned_profile is not None else False
            ),
            "workpiece_summary": wp_summary,
            "profile_hash": str(meta_info.get("profile_hash", "") or ""),
            "planned_available": bool(planned_profile is not None),
        },
        "summary": {
            "status": overall_status,
            "status_label": STATUS_LABELS_PT[overall_status],
            "reasons": overall_reasons,
            "sample_count": len(selected),
            "duration_s": float(duration_s),
            "duration_label": format_duration_pt(duration_s),
            "planned_duration_s": planned_total_s,
            "planned_duration_label": (
                format_duration_pt(planned_total_s) if planned_total_s is not None else "—"
            ),
            "duration_delta_s": duration_delta_s,
            "duration_ratio_pct": duration_ratio_pct,
            "started_at": first["timestamp_iso"],
            "ended_at": last["timestamp_iso"],
            "start_elapsed_s": start_elapsed,
            "end_elapsed_s": end_elapsed,
            "final_state": final_state,
            "final_state_label": STATE_LABELS_PT.get(final_state, final_state),
            "completed": bool(final_state == "DONE"),
            "faults_count": len(faults),
            "fault_codes": fault_codes_all,
            "pv_min_c": pv_stats["min"],
            "pv_max_c": pv_stats["max"],
            "pv_max_elapsed_s": (
                float(pv_max_row["elapsed_s"]) if pv_max_row is not None else None
            ),
            "pv_max_at": pv_max_row["timestamp_iso"] if pv_max_row is not None else "",
            "pv_mean_c": pv_stats["mean"],
            "sp_min_c": min(sp_vals) if sp_vals else None,
            "sp_max_c": max(sp_vals) if sp_vals else None,
            "max_abs_dev_c": max_dev_c,
            "max_abs_dev_elapsed_s": (
                float(max_dev_row["elapsed_s"]) if max_dev_row is not None else None
            ),
            "max_abs_dev_at": max_dev_row["timestamp_iso"] if max_dev_row is not None else "",
            "max_abs_dev_state": max_dev_row["state"] if max_dev_row is not None else "",
            "mean_duty_pct": duty_stats["mean"],
            "max_duty_pct": duty_stats["max"],
        },
        "states": states_summary,
        "segments": segments,
        "faults": faults,
        "warnings": warnings,
        "invalid_rows_skipped": int(skipped),
        "methodology": REPORT_METHODOLOGY_PT,
    }


# ---------------------------------------------------------------------------
# Renderização
# ---------------------------------------------------------------------------
def _fmt(value: Any, digits: int = 1) -> str:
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


def _dur_pair(actual: Any, planned: Any) -> str:
    if not _finite(actual):
        return "—"
    actual_txt = format_duration_pt(float(actual))
    if planned is None or not _finite(planned):
        return f"{actual_txt} / —"
    return f"{actual_txt} / {format_duration_pt(float(planned))}"


def _rate_pair(actual: Any, planned: Any, unit: str = "°C/h") -> str:
    actual_txt = f"{_fmt(actual, 1)} {unit}" if _finite(actual) else "—"
    planned_txt = f"{_fmt(planned, 1)} {unit}" if _finite(planned) else "—"
    return f"{actual_txt} / {planned_txt}"


def _segment_observations(seg: Mapping[str, Any]) -> str:
    reasons = list(seg.get("reasons") or [])
    if reasons:
        return "; ".join(reasons)
    return "Dentro dos critérios indicativos."


def _state_sequence(seg: Mapping[str, Any]) -> str:
    states = list(seg.get("states") or [])
    if not states:
        return "—"
    return " → ".join(STATE_LABELS_PT.get(state, state) for state in states)


_REPORT_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 20px; background: #eef2f7; color: #1e293b;
  font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif;
  font-size: 12px; line-height: 1.45;
}
.sheet {
  max-width: 1060px; margin: 0 auto; background: #ffffff;
  border: 1px solid #dbe3ec; border-radius: 12px; padding: 24px 28px;
}
h1 { font-size: 21px; margin: 0 0 2px 0; color: #0f172a; }
h2 {
  font-size: 14px; margin: 22px 0 8px 0; color: #1864ab;
  border-bottom: 2px solid #dbeafe; padding-bottom: 4px;
}
h3 { font-size: 12.5px; margin: 14px 0 5px 0; color: #334155; }
.subtitle { color: #64748b; font-size: 12px; margin-bottom: 10px; }
.meta { color: #475569; font-size: 11px; margin: 3px 0; }
.badge {
  display: inline-block; padding: 2px 9px; border-radius: 10px;
  font-weight: 700; font-size: 11px; background: #eaf3fc; color: #1864ab;
}
.badge.ok { background: #e6f4ea; color: #237032; }
.badge.warn { background: #fff4e6; color: #b45309; }
.badge.danger { background: #fff5f5; color: #c92a2a; }
.notice {
  border: 1px solid #dbe3ec; background: #f8fafc; border-radius: 9px;
  padding: 9px 12px; margin: 10px 0; color: #334155;
}
.notice.ok { border-color: #b7dfc2; background: #f1faf4; color: #1e5f2e; }
.notice.warn { border-color: #f1d29a; background: #fff8eb; color: #7c4a03; }
.notice.danger { border-color: #efb5b5; background: #fff5f5; color: #a61e1e; }
.cards { display: flex; flex-wrap: wrap; gap: 10px; margin: 12px 0; }
.card {
  flex: 1 1 150px; border: 1px solid #dbe3ec; border-radius: 10px;
  padding: 9px 11px; background: #f8fafc;
}
.card .label { color: #64748b; font-size: 10px; text-transform: uppercase; letter-spacing: .03em; }
.card .value { font-size: 14px; font-weight: 700; color: #0f172a; margin-top: 2px; }
.card .hint { color: #64748b; font-size: 10.5px; margin-top: 2px; }
table { width: 100%; border-collapse: collapse; margin: 6px 0 4px 0; }
th, td { border: 1px solid #dbe3ec; padding: 5px 6px; text-align: left; vertical-align: top; }
th { background: #f1f5f9; color: #475569; font-size: 10.5px; font-weight: 700; }
td { font-size: 11px; }
table.kv th { width: 28%; }
ul { margin: 4px 0 6px 18px; padding: 0; }
li { margin: 2px 0; }
.muted { color: #64748b; }
.small { font-size: 10.5px; }
.segment-card {
  border: 1px solid #dbe3ec; border-radius: 10px; padding: 10px 12px;
  margin: 10px 0; background: #fbfdff;
}
.footer {
  margin-top: 18px; padding-top: 8px; border-top: 1px solid #e2e8f0;
  color: #64748b; font-size: 10px;
}
.notice.verdict { font-size: 13px; border-width: 2px; padding: 12px 14px; }
.notice.verdict .badge { font-size: 12px; }
.chart-box {
  border: 1px solid #dbe3ec; border-radius: 10px; background: #ffffff;
  padding: 8px 10px; margin: 10px 0;
}
.bar {
  display: inline-block; width: 84px; height: 7px; border-radius: 4px;
  background: #e2e8f0; vertical-align: middle; overflow: hidden;
}
.bar > span { display: block; height: 100%; background: #4da3ff; }
details.segment-card > summary { cursor: pointer; list-style-position: inside; }
details.segment-card > summary h3 { display: inline; }
@media print {
  @page {
    size: A4; margin: 14mm 12mm 16mm 12mm;
    @bottom-center {
      content: "Relatório de rampas — página " counter(page) " de " counter(pages);
      font-family: "DejaVu Sans", Arial, sans-serif; font-size: 9px; color: #64748b;
    }
  }
  body { background: #ffffff; padding: 0; font-size: 9.5px; }
  .sheet { max-width: none; border: none; border-radius: 0; padding: 0; }
  h2 { break-after: avoid; }
  tr, .card, .notice, .segment-card { break-inside: avoid; }
  thead { display: table-header-group; }
}
"""


def _chart_series(rows: list[dict[str, Any]], max_points: int = 300) -> list[dict[str, float]]:
    """Série PV/SP/Duty dizimada (para o gráfico SVG embutido no relatório)."""
    if not rows:
        return []
    if len(rows) <= max_points:
        chosen = list(rows)
    else:
        step = (len(rows) - 1) / (max_points - 1)
        chosen = [rows[round(i * step)] for i in range(max_points)]

    def _num(row: Mapping[str, Any], key: str) -> float:
        value = row.get(key)
        return float(value) if _finite(value) else float("nan")

    return [
        {
            "t": round(_num(row, "elapsed_s"), 1),
            "pv": round(_num(row, "pv_c"), 2),
            "sp": round(_num(row, "sp_c"), 2),
            "duty": round(_num(row, "duty_pct"), 1),
        }
        for row in chosen
        if _finite(row.get("elapsed_s"))
    ]


def _chart_svg(series: list[Mapping[str, Any]]) -> str:
    """Gráfico PV/SP/Duty em SVG inline (sem dependências externas)."""
    points = [p for p in series if _finite(p.get("t"))]
    if len(points) < 2:
        return "<p class='muted'>Gráfico indisponível (amostras insuficientes).</p>"
    width, height = 900, 260
    left, right, top, bottom = 52, width - 52, 14, height - 30
    temps = [
        float(p[key])
        for p in points
        for key in ("pv", "sp")
        if _finite(p.get(key))
    ]
    if not temps:
        return "<p class='muted'>Gráfico indisponível (sem PV/SP válidos).</p>"
    t_min, t_max = float(points[0]["t"]), float(points[-1]["t"])
    if t_max <= t_min:
        t_max = t_min + 1.0
    temp_min, temp_max = min(temps), max(temps)
    pad = max((temp_max - temp_min) * 0.08, 5.0)
    temp_min -= pad
    temp_max += pad

    def _x(t: float) -> float:
        return left + (float(t) - t_min) / (t_max - t_min) * (right - left)

    def _y(temp: float) -> float:
        return bottom - (float(temp) - temp_min) / (temp_max - temp_min) * (bottom - top)

    def _polyline(key: str, color: str, dashed: bool = False, duty: bool = False) -> str:
        coords: list[str] = []
        for point in points:
            raw = point.get(key)
            if not _finite(raw):
                continue
            y = (
                bottom - (float(raw) / 100.0) * (bottom - top)
                if duty
                else _y(float(raw))
            )
            coords.append(f"{_x(float(point['t'])):.1f},{y:.1f}")
        if len(coords) < 2:
            return ""
        dash = " stroke-dasharray='6 4'" if dashed else ""
        return (
            f"<polyline points='{' '.join(coords)}' fill='none' "
            f"stroke='{color}' stroke-width='1.6'{dash}/>"
        )

    duty_present = any(_finite(p.get("duty")) for p in points)
    grid_lines = "".join(
        f"<line x1='{left}' y1='{top + i * (bottom - top) / 4:.0f}' x2='{right}' "
        f"y2='{top + i * (bottom - top) / 4:.0f}' stroke='#e2e8f0' stroke-width='1'/>"
        f"<text x='4' y='{top + i * (bottom - top) / 4 + 4:.0f}' font-size='10' fill='#64748b'>"
        f"{temp_max - i * (temp_max - temp_min) / 4:.0f}</text>"
        for i in range(5)
    )
    return (
        "<div class='chart-box'>"
        f"<svg viewBox='0 0 {width} {height}' width='100%' role='img' "
        "aria-label='Gráfico PV, SP e Duty do ciclo' xmlns='http://www.w3.org/2000/svg'>"
        f"{grid_lines}"
        f"<line x1='{left}' y1='{bottom}' x2='{right}' y2='{bottom}' stroke='#94a3b8'/>"
        f"{_polyline('sp', '#4da3ff', dashed=True)}"
        f"{_polyline('pv', '#e8590c')}"
        f"{_polyline('duty', '#2b8a3e', duty=True) if duty_present else ''}"
        f"<text x='{left}' y='{height - 6}' font-size='10' fill='#64748b'>"
        f"tempo (s) · PV laranja · SP azul tracejado"
        f"{' · Duty verde (eixo %) ' if duty_present else ''}· faixa {temp_min + pad:.0f}–{temp_max - pad:.0f} °C</text>"
        "</svg></div>"
    )


def _cycle_timeline(report: Mapping[str, Any]) -> list[str]:
    """Resumo do que ocorreu no ciclo (eventos), sem despejar a telemetria inteira."""
    summary = report.get("summary") or {}
    segments = list(report.get("segments") or [])
    faults = list(report.get("faults") or [])
    end = report.get("telemetry_end") or {}
    events: list[str] = []
    if summary.get("started_at"):
        events.append(
            f"Início às {summary.get('started_at')} (t={_fmt(summary.get('start_elapsed_s'), 1)} s)."
        )
    for seg in segments:
        hold = float(seg.get("hold_duration_s") or 0.0)
        pause_txt = f" · pausa/HOLD {format_duration_pt(hold)}" if hold > 0 else ""
        events.append(
            f"t={_fmt(seg.get('elapsed_start_s'), 0)}–{_fmt(seg.get('elapsed_end_s'), 0)} s · "
            f"Seg {int(seg.get('index', 0))} {seg.get('name', '')} "
            f"(alvo {_fmt(seg.get('target_c'), 1)} °C) — {seg.get('status_label', seg.get('status', ''))}{pause_txt}"
        )
    if _finite(summary.get("max_abs_dev_c")):
        events.append(
            f"Máximo desvio |SP−PV|: {_fmt(summary.get('max_abs_dev_c'), 1)} °C em "
            f"t={_fmt(summary.get('max_abs_dev_elapsed_s'), 1)} s ({summary.get('max_abs_dev_state') or '—'})."
        )
    for fault in faults:
        events.append(
            f"Falha {fault.get('code', '')} em t={_fmt(fault.get('elapsed_s'), 1)} s "
            f"({fault.get('timestamp_iso', '')})."
        )
    if end:
        events.append(
            f"Encerramento: {end.get('outcome_label', 'Sem encerramento registrado')} · "
            f"última amostra t={_fmt(end.get('final_elapsed_s'), 1)} s"
            f" ({end.get('last_timestamp_iso', '')})."
        )
    return events


def render_ramp_report_html(report: Mapping[str, Any]) -> str:
    """Renderiza o relatório de rampas em HTML autocontido (pt-BR)."""
    profile = report.get("profile", {}) or {}
    summary = report.get("summary", {}) or {}
    segments = list(report.get("segments", []) or [])
    states = list(report.get("states", []) or [])
    faults = list(report.get("faults", []) or [])
    warnings = list(report.get("warnings", []) or [])
    status = str(summary.get("status", "incompleto"))
    badge_class = STATUS_BADGE_CLASSES.get(status, "warn")

    parts: list[str] = []
    parts.append("<!DOCTYPE html>")
    parts.append("<html lang='pt-BR'><head><meta charset='utf-8'>")
    parts.append("<meta name='viewport' content='width=device-width, initial-scale=1'>")
    parts.append("<title>Relatório de rampas pós-tratamento</title>")
    parts.append(f"<style>{_REPORT_CSS}</style></head><body>")
    parts.append("<main class='sheet'>")
    parts.append("<h1>Relatório de rampas pós-tratamento</h1>")
    subtitle_bits = []
    if profile.get("name"):
        subtitle_bits.append(str(profile.get("name")))
    if profile.get("material"):
        subtitle_bits.append(str(profile.get("material")))
    parts.append(
        "<div class='subtitle'>"
        + (_esc(" · ".join(subtitle_bits)) if subtitle_bits else "Telemetria do ciclo")
        + "</div>"
    )
    meta_bits = [f"Gerado em {_esc(report.get('generated_at', ''))}"]
    meta_bits.append(
        f"Ciclo {int(report.get('cycle_number', 1))} de {int(report.get('cycle_count', 1))}"
    )
    if report.get("source_name"):
        meta_bits.append(f"Arquivo: {_esc(report.get('source_name'))}")
    parts.append(f"<div class='meta'>{' · '.join(meta_bits)}</div>")
    if profile.get("workpiece_summary"):
        parts.append(f"<div class='meta'>Peça: {_esc(profile.get('workpiece_summary'))}</div>")
    if report.get("invalid_rows_skipped"):
        parts.append(
            f"<div class='meta'>{int(report.get('invalid_rows_skipped', 0))} linha(s) inválida(s) "
            "ignorada(s) na leitura do CSV.</div>"
        )

    task_info = report.get("task") or {}

    def _task_value(key: str) -> str:
        return _esc(task_info.get(key) or "não informado")

    parts.append("<table class='kv doc-head'><tbody>")
    for label, value in (
        ("Documento", "Relatório de rampas pós-tratamento"),
        ("ID do lote/peça", _task_value("task_id")),
        ("Executante", _task_value("operator")),
        ("Revisor", _task_value("reviewer")),
        ("Supervisor", _task_value("supervisor")),
    ):
        parts.append(f"<tr><th>{_esc(label)}</th><td>{value}</td></tr>")
    parts.append("</tbody></table>")

    parts.append(f"<div class='notice verdict {badge_class}'>")
    parts.append(
        f"<b>Status geral:</b> <span class='badge {badge_class}'>{_esc(summary.get('status_label', ''))}</span>"
    )
    reasons = list(summary.get("reasons") or [])
    if reasons:
        parts.append("<ul>")
        for reason in reasons:
            parts.append(f"<li>{_esc(reason)}</li>")
        parts.append("</ul>")
    parts.append("</div>")

    _end = report.get("telemetry_end") or {}
    if _end:
        parts.append("<h2>Encerramento da telemetria</h2>")
        parts.append("<table class='kv'><tbody>")
        _end_rows = [
            ("Desfecho", _esc(_end.get("outcome_label") or "Sem encerramento registrado")),
            (
                "Última amostra",
                f"{_esc(_end.get('last_timestamp_iso') or '—')} · t="
                f"{_fmt(_end.get('final_elapsed_s'), 1)} s · estado {_esc(_end.get('final_state') or '—')}",
            ),
            (
                "Valores na última amostra",
                f"PV {_fmt(_end.get('last_pv_c'), 1)} °C · SP {_fmt(_end.get('last_sp_c'), 1)} °C · "
                f"Duty {_fmt(_end.get('last_duty_pct'), 0)}%",
            ),
            ("Amostras no ciclo", f"{int(_end.get('sample_count', 0))}"),
        ]
        if _end.get("metadata_finished_at"):
            _end_rows.append(("Encerramento nos metadados", _esc(_end.get("metadata_finished_at"))))
        for _label, _value in _end_rows:
            parts.append(f"<tr><th>{_esc(_label)}</th><td>{_value}</td></tr>")
        parts.append("</tbody></table>")
        if _end.get("truncated"):
            parts.append(
                "<div class='notice warn'><b>Telemetria truncada:</b> os metadados do ciclo "
                f"indicam encerramento em {_fmt(_end.get('metadata_final_elapsed_s'), 1)} s, mas o CSV "
                f"termina em {_fmt(_end.get('final_elapsed_s'), 1)} s — as últimas amostras podem "
                "não ter sido gravadas (ex.: encerramento abrupto).</div>"
            )

    parts.append("<div class='cards'>")
    planned_duration = summary.get("planned_duration_s")
    duration_hint = (
        f"planejado (fases controladas): {_esc(summary.get('planned_duration_label', '—'))}"
        if planned_duration is not None
        else "sem perfil planejado nos metadados"
    )
    parts.append(
        "<div class='card'><div class='label'>Duração real</div>"
        f"<div class='value'>{_esc(summary.get('duration_label', '—'))}</div>"
        f"<div class='hint'>{duration_hint}</div></div>"
    )
    parts.append(
        "<div class='card'><div class='label'>Amostras</div>"
        f"<div class='value'>{int(summary.get('sample_count', 0))}</div>"
        f"<div class='hint'>estado final: {_esc(summary.get('final_state', '—'))}</div></div>"
    )
    parts.append(
        "<div class='card'><div class='label'>Pico de PV</div>"
        f"<div class='value'>{_fmt(summary.get('pv_max_c'), 1)} °C</div>"
        f"<div class='hint'>mín {_fmt(summary.get('pv_min_c'), 1)} °C · méd {_fmt(summary.get('pv_mean_c'), 1)} °C</div></div>"
    )
    parts.append(
        "<div class='card'><div class='label'>Desvio máx |SP−PV|</div>"
        f"<div class='value'>{_fmt(summary.get('max_abs_dev_c'), 1)} °C</div>"
        f"<div class='hint'>{_esc(summary.get('max_abs_dev_state') or '—')} · "
        f"{_fmt(summary.get('max_abs_dev_elapsed_s'), 1)} s</div></div>"
    )
    parts.append(
        "<div class='card'><div class='label'>Falhas</div>"
        f"<div class='value'>{int(summary.get('faults_count', 0))}</div>"
        f"<div class='hint'>{_esc(', '.join(summary.get('fault_codes') or []) or 'nenhuma')}</div></div>"
    )
    _seg_counts = {"ok": 0, "atencao": 0, "falha": 0, "incompleto": 0}
    for _seg in segments:
        _st = str(_seg.get("status", "ok"))
        _seg_counts[_st] = _seg_counts.get(_st, 0) + 1
    parts.append(
        "<div class='card'><div class='label'>Segmentos</div>"
        f"<div class='value'>{_seg_counts.get('ok', 0)} OK · {_seg_counts.get('atencao', 0)} atenção · "
        f"{_seg_counts.get('falha', 0)} falha</div>"
        f"<div class='hint'>{len(segments)} segmento(s) observado(s) na telemetria</div></div>"
    )
    parts.append(
        "<div class='card'><div class='label'>Duty médio / máx</div>"
        f"<div class='value'>{_fmt(summary.get('mean_duty_pct'), 1)} %</div>"
        f"<div class='hint'>máx {_fmt(summary.get('max_duty_pct'), 1)} % · "
        f"razão dur. {_fmt(summary.get('duration_ratio_pct'), 0)}%</div></div>"
    )
    parts.append("</div>")

    parts.append("<h2>Curva do ciclo (PV × SP × Duty)</h2>")
    parts.append(_chart_svg(list(report.get("chart_series") or [])))

    parts.append("<h2>O que ocorreu no ciclo</h2>")
    _timeline = _cycle_timeline(report)
    if _timeline:
        parts.append("<ul>")
        for _item in _timeline:
            parts.append(f"<li>{_esc(_item)}</li>")
        parts.append("</ul>")
    else:
        parts.append("<p class='muted'>Sem eventos registrados.</p>")

    parts.append("<h2>Tempo por estado</h2>")
    parts.append(
        "<table><thead><tr><th>Estado</th><th>Amostras</th><th>Tempo</th><th>% da duração</th></tr></thead><tbody>"
    )
    for item in states:
        parts.append(
            f"<tr><td>{_esc(item.get('label', item.get('state', '')))} "
            f"<span class='muted'>({_esc(item.get('state', ''))})</span></td>"
            f"<td>{int(item.get('samples', 0))}</td>"
            f"<td>{_esc(format_duration_pt(item.get('duration_s', 0.0)))}</td>"
            f"<td>{_fmt(item.get('pct'), 1)}%</td></tr>"
        )
    parts.append("</tbody></table>")

    parts.append("<h2>Resumo por segmento</h2>")
    if not segments:
        parts.append("<p class='muted'>Nenhum segmento observado na telemetria.</p>")
    else:
        parts.append("<table><thead><tr>")
        for heading in (
            "Seg",
            "Etapa / alvo",
            "Status",
            "Rampa real / planejada (°C/h)",
            "Rampa dur. real / plan.",
            "Patamar real / plan.",
            "Banda %",
            "Resfr. real / planej. (°C/h)",
            "Pausa",
            "Desvio máx",
            "Observações",
        ):
            parts.append(f"<th>{_esc(heading)}</th>")
        parts.append("</tr></thead><tbody>")
        for seg in segments:
            st = str(seg.get("status", "ok"))
            parts.append("<tr>")
            parts.append(f"<td>{int(seg.get('index', 0))}</td>")
            parts.append(
                f"<td><b>{_esc(seg.get('name', ''))}</b><br>"
                f"<span class='muted'>{_fmt(seg.get('target_c'), 1)} °C</span></td>"
            )
            parts.append(
                f"<td><span class='badge {STATUS_BADGE_CLASSES.get(st, 'warn')}'>"
                f"{_esc(seg.get('status_label', st))}</span></td>"
            )
            _ratio = seg.get("ramp_rate_ratio_pct")
            _bar_pct = (
                min(max(float(_ratio), 0.0), 150.0) / 150.0 * 100.0 if _finite(_ratio) else 0.0
            )
            parts.append(
                f"<td>{_esc(_rate_pair(seg.get('ramp_pv_rate_c_h'), seg.get('ramp_planned_rate_c_h')))}"
                f"<br><span class='bar' title='rampa real × planejada: {_fmt(_ratio, 0)}% (escala 0–150%)'>"
                f"<span style='width:{_bar_pct:.0f}%'></span></span></td>"
            )
            parts.append(
                f"<td>{_esc(_dur_pair(seg.get('ramp_duration_s'), seg.get('planned_ramp_s')))}</td>"
            )
            parts.append(
                f"<td>{_esc(_dur_pair(seg.get('soak_duration_s'), seg.get('planned_soak_s')))}</td>"
            )
            parts.append(f"<td>{_fmt(seg.get('soak_in_band_pct'), 0)}%</td>")
            cool_planned = seg.get("cool_planned_rate_c_h")
            if cool_planned is None and seg.get("cool_pv_rate_c_h") is not None:
                parts.append(
                    f"<td>{_fmt(seg.get('cool_pv_rate_c_h'), 1)} °C/h "
                    "<span class='muted'>(natural/sem taxa planejada)</span></td>"
                )
            else:
                parts.append(
                    f"<td>{_esc(_rate_pair(seg.get('cool_pv_rate_c_h'), cool_planned))}</td>"
                )
            parts.append(f"<td>{_esc(format_duration_pt(seg.get('hold_duration_s', 0.0)))}</td>")
            parts.append(f"<td>{_fmt(seg.get('max_abs_dev_c'), 1)} °C</td>")
            parts.append(f"<td>{_esc(_segment_observations(seg))}</td>")
            parts.append("</tr>")
        parts.append("</tbody></table>")

    parts.append("<h2>Detalhamento por segmento</h2>")
    if not segments:
        parts.append("<p class='muted'>Sem segmentos para detalhar.</p>")
    for seg in segments:
        st = str(seg.get("status", "ok"))
        parts.append("<details class='segment-card' open>")
        parts.append("<summary>")
        parts.append(
            f"<h3>Segmento {int(seg.get('index', 0))} — {_esc(seg.get('name', ''))} "
            f"<span class='badge {STATUS_BADGE_CLASSES.get(st, 'warn')}'>"
            f"{_esc(seg.get('status_label', st))}</span></h3>"
        )
        parts.append("</summary>")
        parts.append("<table class='kv'>")
        rows_kv: list[tuple[str, str]] = [
            ("Alvo / estados", f"{_fmt(seg.get('target_c'), 1)} °C · {_state_sequence(seg)}"),
            ("Amostras / tempo observado", f"{int(seg.get('samples', 0))} · {format_duration_pt(seg.get('duration_s', 0.0))}"),
            (
                "Rampa",
                f"real {_rate_pair(seg.get('ramp_pv_rate_c_h'), seg.get('ramp_planned_rate_c_h'))} · "
                f"SP {_fmt(seg.get('ramp_sp_rate_c_h'), 1)} °C/h · "
                f"razão {_fmt(seg.get('ramp_rate_ratio_pct'), 0)}% · "
                f"duração {_dur_pair(seg.get('ramp_duration_s'), seg.get('planned_ramp_s'))}",
            ),
            (
                "Patamar",
                f"alvo {_fmt(seg.get('soak_target_c'), 1)} °C ± {_fmt(seg.get('soak_tolerance_c'), 1)} °C · "
                f"duração {_dur_pair(seg.get('soak_duration_s'), seg.get('planned_soak_s'))} · "
                f"banda {_fmt(seg.get('soak_in_band_pct'), 1)}% · "
                f"PV méd {_fmt(seg.get('soak_mean_pv_c'), 1)} / "
                f"mín {_fmt(seg.get('soak_min_pv_c'), 1)} / máx {_fmt(seg.get('soak_max_pv_c'), 1)} °C · "
                f"desvio máx {_fmt(seg.get('soak_max_abs_dev_c'), 1)} °C"
                + (f" · {_esc(seg.get('soak_strategy'))}" if seg.get("soak_strategy") else ""),
            ),
            (
                "Resfriamento",
                (
                    "controlado"
                    if seg.get("cooling_controlled")
                    else ("natural final" if seg.get("cooling_natural_final") else "natural")
                )
                + f" · real {_rate_pair(seg.get('cool_pv_rate_c_h'), seg.get('cool_planned_rate_c_h'))} · "
                f"SP {_fmt(seg.get('cool_sp_rate_c_h'), 1)} °C/h · "
                f"razão {_fmt(seg.get('cool_rate_ratio_pct'), 0)}% · "
                f"duração {_dur_pair(seg.get('cool_duration_s'), seg.get('planned_cool_s'))}",
            ),
            (
                "Desvio máximo |SP−PV|",
                f"{_fmt(seg.get('max_abs_dev_c'), 2)} °C em "
                f"{_fmt(seg.get('max_abs_dev_elapsed_s'), 1)} s "
                f"({seg.get('max_abs_dev_state') or '—'})"
                + (f" · {_esc(seg.get('max_abs_dev_at'))}" if seg.get("max_abs_dev_at") else ""),
            ),
            (
                "Duty / pausa",
                f"méd {_fmt(seg.get('mean_duty_pct'), 1)}% · máx {_fmt(seg.get('max_duty_pct'), 1)}% · "
                f"pausa/HOLD {format_duration_pt(seg.get('hold_duration_s', 0.0))}",
            ),
            ("Falhas", ", ".join(seg.get("fault_codes") or []) or "nenhuma"),
            ("Observações", _segment_observations(seg)),
        ]
        for label, value in rows_kv:
            parts.append(f"<tr><th>{_esc(label)}</th><td>{_esc(value)}</td></tr>")
        parts.append("</table></details>")

    if faults:
        parts.append("<h2>Eventos de falha</h2>")
        parts.append(
            "<table><thead><tr><th>Elapsed (s)</th><th>Timestamp</th><th>Estado</th>"
            "<th>Segmento</th><th>Código</th></tr></thead><tbody>"
        )
        for item in faults:
            parts.append(
                f"<tr><td>{_fmt(item.get('elapsed_s'), 1)}</td>"
                f"<td>{_esc(item.get('timestamp_iso', ''))}</td>"
                f"<td>{_esc(item.get('state', ''))}</td>"
                f"<td>{int(item.get('seg_idx', 0)) + 1}</td>"
                f"<td>{_esc(item.get('code', ''))}</td></tr>"
            )
        parts.append("</tbody></table>")

    if warnings:
        parts.append("<h2>Avisos</h2><div class='notice'><ul>")
        for warning in warnings:
            parts.append(f"<li>{_esc(warning)}</li>")
        parts.append("</ul></div>")

    if profile.get("description"):
        parts.append("<h2>Descrição do processo</h2>")
        parts.append(
            f"<p>{_esc(profile.get('description')).replace(chr(10), '<br>')}</p>"
        )

    parts.append(
        f"<div class='footer'>{_esc(report.get('methodology', REPORT_METHODOLOGY_PT))}</div>"
    )
    parts.append("</main></body></html>")
    return "\n".join(parts) + "\n"


def render_ramp_report_markdown(report: Mapping[str, Any]) -> str:
    """Renderiza o relatório de rampas em Markdown (pt-BR)."""
    profile = report.get("profile", {}) or {}
    summary = report.get("summary", {}) or {}
    segments = list(report.get("segments", []) or [])
    states = list(report.get("states", []) or [])
    faults = list(report.get("faults", []) or [])
    warnings = list(report.get("warnings", []) or [])
    status = str(summary.get("status", "incompleto"))

    lines: list[str] = []
    lines.append("# Relatório de rampas pós-tratamento")
    lines.append("")
    subtitle = " · ".join(
        item for item in (str(profile.get("name", "")), str(profile.get("material", ""))) if item
    )
    if subtitle:
        lines.append(f"**{subtitle}**")
        lines.append("")
    meta = [f"Gerado em {report.get('generated_at', '')}"]
    meta.append(
        f"Ciclo {int(report.get('cycle_number', 1))} de {int(report.get('cycle_count', 1))}"
    )
    if report.get("source_name"):
        meta.append(f"Arquivo: {report.get('source_name')}")
    lines.append(" · ".join(meta))
    lines.append("")
    if profile.get("workpiece_summary"):
        lines.append(f"**Peça:** {profile.get('workpiece_summary')}")
        lines.append("")
    _task = report.get("task") or {}
    lines.append(f"- **ID do lote/peça:** {_task.get('task_id') or 'não informado'}")
    lines.append(f"- **Executante:** {_task.get('operator') or 'não informado'}")
    lines.append(f"- **Revisor:** {_task.get('reviewer') or 'não informado'}")
    lines.append(f"- **Supervisor:** {_task.get('supervisor') or 'não informado'}")
    lines.append("")
    if report.get("invalid_rows_skipped"):
        lines.append(
            f"_{int(report.get('invalid_rows_skipped', 0))} linha(s) inválida(s) ignorada(s) na leitura do CSV._"
        )
        lines.append("")

    lines.append(f"## Status geral: {summary.get('status_label', status)}")
    lines.append("")
    if summary.get("reasons"):
        for reason in summary.get("reasons") or []:
            lines.append(f"- {reason}")
    lines.append("")

    lines.append("## Resumo do ciclo")
    lines.append("")
    lines.append(f"- **Duração real:** {summary.get('duration_label', '—')}")
    lines.append(
        f"- **Duração planejada (fases controladas):** {summary.get('planned_duration_label', '—')}"
    )
    lines.append(
        f"- **Razão de duração:** {_fmt(summary.get('duration_ratio_pct'), 0)}% "
        f"(delta {_fmt(summary.get('duration_delta_s'), 1)} s)"
    )
    lines.append(
        f"- **Amostras:** {int(summary.get('sample_count', 0))} · "
        f"**Estado final:** {summary.get('final_state', '—')} ({summary.get('final_state_label', '')})"
    )
    lines.append(
        f"- **PV:** mín {_fmt(summary.get('pv_min_c'), 1)} °C · méd {_fmt(summary.get('pv_mean_c'), 1)} °C · "
        f"máx {_fmt(summary.get('pv_max_c'), 1)} °C"
    )
    lines.append(
        f"- **Desvio máximo |SP−PV|:** {_fmt(summary.get('max_abs_dev_c'), 2)} °C em "
        f"{_fmt(summary.get('max_abs_dev_elapsed_s'), 1)} s "
        f"({summary.get('max_abs_dev_state') or '—'})"
    )
    lines.append(
        f"- **Duty:** médio {_fmt(summary.get('mean_duty_pct'), 1)}% · máx {_fmt(summary.get('max_duty_pct'), 1)}%"
    )
    _counts = {}
    for _seg in segments:
        _key = str(_seg.get("status", "ok"))
        _counts[_key] = _counts.get(_key, 0) + 1
    lines.append(
        f"- **Segmentos:** {_counts.get('ok', 0)} OK · {_counts.get('atencao', 0)} atenção · "
        f"{_counts.get('falha', 0)} falha (total {len(segments)})"
        + (f" · {_counts.get('incompleto', 0)} incompleto" if _counts.get("incompleto") else "")
    )
    lines.append(
        f"- **Falhas:** {int(summary.get('faults_count', 0))} "
        f"({', '.join(summary.get('fault_codes') or []) or 'nenhuma'})"
    )
    lines.append("")

    _end = report.get("telemetry_end") or {}
    if _end:
        lines.append("## Encerramento da telemetria")
        lines.append("")
        lines.append(f"- **Desfecho:** {_end.get('outcome_label') or 'Sem encerramento registrado'}")
        lines.append(
            f"- **Última amostra:** {_end.get('last_timestamp_iso') or '—'} · "
            f"t={_fmt(_end.get('final_elapsed_s'), 1)} s · estado {_end.get('final_state') or '—'}"
        )
        lines.append(
            f"- **Na última amostra:** PV {_fmt(_end.get('last_pv_c'), 1)} °C · "
            f"SP {_fmt(_end.get('last_sp_c'), 1)} °C · Duty {_fmt(_end.get('last_duty_pct'), 0)}%"
        )
        if _end.get("truncated"):
            lines.append(
                f"- ⚠ **Telemetria truncada:** metadados indicam encerramento em "
                f"{_fmt(_end.get('metadata_final_elapsed_s'), 1)} s, mas o CSV termina em "
                f"{_fmt(_end.get('final_elapsed_s'), 1)} s."
            )
        lines.append("")

    lines.append("## O que ocorreu no ciclo")
    lines.append("")
    _timeline = _cycle_timeline(report)
    if _timeline:
        for _item in _timeline:
            lines.append(f"- {_item}")
    else:
        lines.append("Sem eventos registrados.")
    lines.append("")

    lines.append("## Tempo por estado")
    lines.append("")
    lines.append("| Estado | Amostras | Tempo | % da duração |")
    lines.append("|---|---:|---|---:|")
    for item in states:
        lines.append(
            f"| {_md_cell(item.get('label', item.get('state', '')))} ({_md_cell(item.get('state', ''))}) "
            f"| {int(item.get('samples', 0))} "
            f"| {_md_cell(format_duration_pt(item.get('duration_s', 0.0)))} "
            f"| {_fmt(item.get('pct'), 1)}% |"
        )
    lines.append("")

    lines.append("## Resumo por segmento")
    lines.append("")
    if not segments:
        lines.append("Nenhum segmento observado na telemetria.")
    else:
        lines.append(
            "| Seg | Etapa / alvo | Status | Rampa real / plan. (°C/h) | Rampa dur. real / plan. | "
            "Patamar real / plan. | Banda % | Resfr. real / plan. (°C/h) | Pausa | Desvio máx | Observações |"
        )
        lines.append("|---:|---|---|---|---|---|---:|---|---|---|---|")
        for seg in segments:
            cool_planned = seg.get("cool_planned_rate_c_h")
            cool_text = (
                _rate_pair(seg.get("cool_pv_rate_c_h"), cool_planned)
                if cool_planned is not None
                else (
                    f"{_fmt(seg.get('cool_pv_rate_c_h'), 1)} °C/h (natural/sem taxa planejada)"
                    if _finite(seg.get("cool_pv_rate_c_h"))
                    else "—"
                )
            )
            lines.append(
                "| "
                + " | ".join(
                    [
                        str(int(seg.get("index", 0))),
                        _md_cell(f"{seg.get('name', '')} ({_fmt(seg.get('target_c'), 1)} °C)"),
                        _md_cell(str(seg.get("status_label", seg.get("status", "")))),
                        _md_cell(_rate_pair(seg.get("ramp_pv_rate_c_h"), seg.get("ramp_planned_rate_c_h"))),
                        _md_cell(_dur_pair(seg.get("ramp_duration_s"), seg.get("planned_ramp_s"))),
                        _md_cell(_dur_pair(seg.get("soak_duration_s"), seg.get("planned_soak_s"))),
                        _md_cell(f"{_fmt(seg.get('soak_in_band_pct'), 0)}%"),
                        _md_cell(cool_text),
                        _md_cell(format_duration_pt(seg.get("hold_duration_s", 0.0))),
                        _md_cell(f"{_fmt(seg.get('max_abs_dev_c'), 1)} °C"),
                        _md_cell(_segment_observations(seg)),
                    ]
                )
                + " |"
            )
    lines.append("")

    lines.append("## Detalhamento por segmento")
    lines.append("")
    for seg in segments:
        lines.append(
            f"### Segmento {int(seg.get('index', 0))} — {seg.get('name', '')} "
            f"({seg.get('status_label', seg.get('status', ''))})"
        )
        lines.append("")
        lines.append(
            f"- **Alvo / estados:** {_fmt(seg.get('target_c'), 1)} °C · {_state_sequence(seg)}"
        )
        lines.append(
            f"- **Amostras / tempo observado:** {int(seg.get('samples', 0))} · "
            f"{format_duration_pt(seg.get('duration_s', 0.0))}"
        )
        lines.append(
            f"- **Rampa:** real {_rate_pair(seg.get('ramp_pv_rate_c_h'), seg.get('ramp_planned_rate_c_h'))} · "
            f"SP {_fmt(seg.get('ramp_sp_rate_c_h'), 1)} °C/h · "
            f"razão {_fmt(seg.get('ramp_rate_ratio_pct'), 0)}% · "
            f"duração {_dur_pair(seg.get('ramp_duration_s'), seg.get('planned_ramp_s'))}"
        )
        lines.append(
            f"- **Patamar:** alvo {_fmt(seg.get('soak_target_c'), 1)} °C ± "
            f"{_fmt(seg.get('soak_tolerance_c'), 1)} °C · "
            f"duração {_dur_pair(seg.get('soak_duration_s'), seg.get('planned_soak_s'))} · "
            f"banda {_fmt(seg.get('soak_in_band_pct'), 1)}% · "
            f"PV méd {_fmt(seg.get('soak_mean_pv_c'), 1)} / mín {_fmt(seg.get('soak_min_pv_c'), 1)} / "
            f"máx {_fmt(seg.get('soak_max_pv_c'), 1)} °C · "
            f"desvio máx {_fmt(seg.get('soak_max_abs_dev_c'), 1)} °C"
            + (f" · {seg.get('soak_strategy')}" if seg.get("soak_strategy") else "")
        )
        cool_kind = (
            "controlado"
            if seg.get("cooling_controlled")
            else ("natural final" if seg.get("cooling_natural_final") else "natural")
        )
        lines.append(
            f"- **Resfriamento:** {cool_kind} · "
            f"real {_rate_pair(seg.get('cool_pv_rate_c_h'), seg.get('cool_planned_rate_c_h'))} · "
            f"SP {_fmt(seg.get('cool_sp_rate_c_h'), 1)} °C/h · "
            f"razão {_fmt(seg.get('cool_rate_ratio_pct'), 0)}% · "
            f"duração {_dur_pair(seg.get('cool_duration_s'), seg.get('planned_cool_s'))}"
        )
        lines.append(
            f"- **Desvio máximo |SP−PV|:** {_fmt(seg.get('max_abs_dev_c'), 2)} °C em "
            f"{_fmt(seg.get('max_abs_dev_elapsed_s'), 1)} s ({seg.get('max_abs_dev_state') or '—'})"
        )
        lines.append(
            f"- **Duty / pausa:** méd {_fmt(seg.get('mean_duty_pct'), 1)}% · "
            f"máx {_fmt(seg.get('max_duty_pct'), 1)}% · pausa/HOLD "
            f"{format_duration_pt(seg.get('hold_duration_s', 0.0))}"
        )
        lines.append(f"- **Falhas:** {', '.join(seg.get('fault_codes') or []) or 'nenhuma'}")
        lines.append(f"- **Observações:** {_segment_observations(seg)}")
        lines.append("")

    if faults:
        lines.append("## Eventos de falha")
        lines.append("")
        lines.append("| Elapsed (s) | Timestamp | Estado | Segmento | Código |")
        lines.append("|---:|---|---|---:|---|")
        for item in faults:
            lines.append(
                f"| {_fmt(item.get('elapsed_s'), 1)} | {_md_cell(item.get('timestamp_iso', ''))} "
                f"| {_md_cell(item.get('state', ''))} | {int(item.get('seg_idx', 0)) + 1} "
                f"| {_md_cell(item.get('code', ''))} |"
            )
        lines.append("")

    if warnings:
        lines.append("## Avisos")
        lines.append("")
        for warning in warnings:
            lines.append(f"- {warning}")
        lines.append("")

    if profile.get("description"):
        lines.append("## Descrição do processo")
        lines.append("")
        lines.append(str(profile.get("description")))
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append(f"_{report.get('methodology', REPORT_METHODOLOGY_PT)}_")
    lines.append("")
    return "\n".join(lines)
