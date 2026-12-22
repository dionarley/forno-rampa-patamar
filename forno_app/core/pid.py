"""Controlador PID com anti-windup e derivada na medição (derivative-on-measurement).

Unidades: erro em °C, tempo em segundos, saída em % (0..100).
  Kp: %/°C
  Ki: %/(°C·s)
  Kd: %·s/°C
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class PIDGains:
    # Ganhos sintonizados no SimulatedFurnace (ver docs/arquitetura.md).
    # Ajuste em bancada para o forno real antes de operar acima de 200 °C.
    kp: float = 3.0
    ki: float = 0.04
    kd: float = 400.0

    def validate(self) -> None:
        for name in ("kp", "ki", "kd"):
            v = getattr(self, name)
            if not math.isfinite(v) or v < 0.0:
                raise ValueError(f"ganho {name} deve ser finito e >= 0 (recebido {v!r})")


class PIDController:
    """PID posicional com:
    - derivada filtrada na medição (evita kick no degrau de setpoint);
    - integral limitado à faixa de saída e integração condicional (anti-windup);
    - saída saturada em [out_min, out_max].
    """

    def __init__(
        self,
        gains: PIDGains | None = None,
        out_min: float = 0.0,
        out_max: float = 100.0,
        deriv_filter_tau_s: float = 10.0,
    ) -> None:
        self.gains = gains or PIDGains()
        self.out_min = float(out_min)
        self.out_max = float(out_max)
        self.deriv_filter_tau_s = max(0.0, float(deriv_filter_tau_s))
        self._integral = 0.0
        self._prev_measurement: float | None = None
        self._deriv_filtered = 0.0  # °C/s
        self._output = 0.0

    def configure(self, gains: PIDGains) -> None:
        gains.validate()
        self.gains = gains

    def reset(self, initial_measurement: float | None = None) -> None:
        self._integral = 0.0
        self._prev_measurement = initial_measurement
        self._deriv_filtered = 0.0
        self._output = 0.0

    @property
    def output(self) -> float:
        return self._output

    @property
    def integral(self) -> float:
        return self._integral

    @property
    def prev_measurement(self) -> float | None:
        return self._prev_measurement

    def restore(self, integral: float, prev_measurement: float | None = None) -> None:
        """Restaura o estado integral/filtro a partir de checkpoint (retomada)."""
        try:
            value = float(integral)
        except (TypeError, ValueError):
            value = 0.0
        self._integral = float(max(self.out_min, min(self.out_max, value))) if math.isfinite(value) else 0.0
        if prev_measurement is not None and math.isfinite(float(prev_measurement)):
            self._prev_measurement = float(prev_measurement)
        self._deriv_filtered = 0.0
        self._output = 0.0

    def update(self, setpoint_c: float, measurement_c: float, dt_s: float) -> float:
        if dt_s <= 0.0 or not math.isfinite(dt_s):
            return self._output
        if not (math.isfinite(setpoint_c) and math.isfinite(measurement_c)):
            return self._output

        # Derivada na medição, filtrada por passa-baixa de 1ª ordem.
        if self._prev_measurement is None:
            deriv_meas = 0.0
        else:
            raw_rate = (measurement_c - self._prev_measurement) / dt_s
            if self.deriv_filter_tau_s > 0.0:
                alpha = dt_s / (self.deriv_filter_tau_s + dt_s)
                self._deriv_filtered += alpha * (raw_rate - self._deriv_filtered)
            else:
                self._deriv_filtered = raw_rate
            deriv_meas = self._deriv_filtered
        self._prev_measurement = measurement_c

        error = setpoint_c - measurement_c
        p_term = self.gains.kp * error
        d_term = -self.gains.kd * deriv_meas

        def clamp(value: float) -> float:
            return max(self.out_min, min(self.out_max, value))

        i_candidate = clamp(self._integral + self.gains.ki * error * dt_s)
        unsaturated = p_term + i_candidate + d_term
        output = clamp(unsaturated)

        # Anti-windup condicional: só integra se não estiver saturando no
        # sentido do erro (ou se a saturação estiver sendo aliviada).
        saturated_high = unsaturated > self.out_max and error > 0.0
        saturated_low = unsaturated < self.out_min and error < 0.0
        if not (saturated_high or saturated_low):
            self._integral = i_candidate

        output = clamp(p_term + self._integral + d_term)
        self._output = output
        return output
