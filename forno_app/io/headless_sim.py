"""Simulação headless de um perfil (sem Qt), útil para testes e ajuste de PID.

Uso:
    python -m forno_app.io.headless_sim profiles/sae4140_normalizacao.json \
        --log-dir logs --max-hours 24
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from ..core.engine import ControlEngine, EngineConfig
from ..core.pid import PIDGains
from ..core.profile import Profile
from ..core.profile_scaler import format_duration_pt
from ..core.safety import SensorReading
from ..storage.csv_logger import CsvLogger
from .simulator import SimulatedBackend, SimulatedFurnace


def run_simulation(
    profile: Profile,
    *,
    dt_s: float = 1.0,
    max_hours: float = 24.0,
    gains: PIDGains | None = None,
    ssr_window_s: float = 2.0,
    log_dir: str | None = None,
    furnace: SimulatedFurnace | None = None,
    quiet: bool = False,
) -> dict:
    cfg = EngineConfig(pid_gains=gains or PIDGains(), ssr_window_s=ssr_window_s)
    engine = ControlEngine(cfg)
    backend = SimulatedBackend(furnace or SimulatedFurnace())
    backend.open()
    pv0 = engine.last_pv_c
    start_reading = backend.read_temperature()
    engine.start(profile, start_reading.temp_c)
    logger = CsvLogger(log_dir, filename="headless_sim.csv") if log_dir else None
    if logger is not None:
        logger.write_metadata(engine.cycle_metadata())
    max_steps = int(max_hours * 3600.0 / dt_s)
    max_temp = start_reading.temp_c
    energy_wh = 0.0
    t_wall0 = time.monotonic()
    sample = None
    try:
        for _ in range(max_steps):
            backend.tick(dt_s)
            try:
                reading = backend.read_temperature()
            except Exception as exc:
                reading = SensorReading(temp_c=math.nan, fault="comm")
                _ = exc
            sample = engine.step(reading, dt_s)
            if getattr(backend, "supports_average_duty", False):
                backend.write_duty(sample.duty_pct)
            else:
                backend.write_heater(sample.heater_on)
            if math.isfinite(sample.pv_c):
                max_temp = max(max_temp, sample.pv_c)
            energy_wh += (sample.duty_pct / 100.0) * backend.furnace.power_max_w * (dt_s / 3600.0)
            if logger is not None:
                logger.log(sample)
            if sample.state in ("DONE", "FAULT"):
                break
    finally:
        if logger is not None:
            engine_state = engine.state.value
            if engine_state == "DONE":
                outcome = "completed"
            elif engine_state == "FAULT":
                outcome = "fault"
            else:
                outcome = "incomplete"
            final_pv = engine.last_pv_c
            final_sp = engine.last_sp_c
            try:
                logger.finalize_cycle(
                    {
                        "finished_at": (
                            datetime.now(timezone.utc)
                            .astimezone()
                            .isoformat(timespec="milliseconds")
                        ),
                        "outcome": outcome,
                        "final_state": engine_state,
                        "final_elapsed_s": float(engine.elapsed_s),
                        "final_pv_c": final_pv if math.isfinite(final_pv) else None,
                        "final_sp_c": final_sp if math.isfinite(final_sp) else None,
                        "fault_code": engine.fault_code.value if engine.fault_code is not None else "",
                    }
                )
            except (OSError, ValueError, TypeError, IndexError):
                pass
            logger.close()
        backend.close()
    wall = time.monotonic() - t_wall0
    result = {
        "state": sample.state if sample else "IDLE",
        "fault_code": sample.fault_code if sample else "",
        "sim_time_s": sample.elapsed_s if sample else 0.0,
        "max_temp_c": max_temp,
        "final_pv_c": sample.pv_c if sample else float("nan"),
        "energy_kwh": energy_wh / 1000.0,
        "wall_s": wall,
        "log_path": str(logger.path) if logger is not None else None,
        "metadata_path": str(logger.metadata_path) if logger is not None else None,
        "samples": logger.rows_written if logger is not None else 0,
        "workpiece": (
            profile_workpiece.to_dict()
            if (profile_workpiece := engine.profile.workpiece if engine.profile else None) is not None
            else None
        ),
        "scaling": engine.scaling_result.to_dict() if engine.scaling_result else None,
        "effective_config": engine.effective_config_dict(),
    }
    if not quiet:
        print(
            f"Perfil: {profile.name}\n"
            f"Estado final: {result['state']} {result['fault_code']}\n"
            f"Tempo simulado: {format_duration_pt(result['sim_time_s'])} ({result['samples']} amostras)\n"
            f"Temperatura máxima: {result['max_temp_c']:.1f} °C | PV final: {result['final_pv_c']:.1f} °C\n"
            f"Energia: {result['energy_kwh']:.2f} kWh | Tempo de parede: {result['wall_s']:.2f} s"
        )
        if result["log_path"]:
            print(f"CSV: {result['log_path']}")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Simulação headless de perfil de forno")
    parser.add_argument("profile", help="arquivo JSON do perfil")
    parser.add_argument("--log-dir", default="logs", help="diretório do CSV (padrão: logs)")
    parser.add_argument("--dt", type=float, default=1.0, help="passo de simulação em s (padrão: 1.0)")
    parser.add_argument("--max-hours", type=float, default=24.0, help="tempo máximo simulado em horas")
    parser.add_argument("--ssr-window", type=float, default=2.0, help="janela SSR em s (1..5)")
    parser.add_argument("--gains", default=None, help="ganhos Kp,Ki,Kd (ex.: 2.0,0.015,90)")
    parser.add_argument("--order", type=int, choices=(1, 2), default=2, help="ordem do modelo térmico")
    args = parser.parse_args(argv)
    profile = Profile.from_json(Path(args.profile).read_text(encoding="utf-8"))
    gains = None
    if args.gains:
        parts = [float(x) for x in args.gains.split(",")]
        if len(parts) != 3:
            parser.error("--gains espera três números: Kp,Ki,Kd")
        gains = PIDGains(*parts)
        gains.validate()
    log_dir = args.log_dir if args.log_dir else None
    result = run_simulation(
        profile,
        dt_s=args.dt,
        max_hours=args.max_hours,
        gains=gains,
        ssr_window_s=args.ssr_window,
        log_dir=log_dir,
        furnace=SimulatedFurnace(order=args.order),
    )
    if result["state"] == "DONE":
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
