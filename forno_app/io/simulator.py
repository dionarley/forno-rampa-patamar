"""Forno elétrico simulado (offline): modelo térmico de 1ª/2ª ordem com atraso
de transporte, ruído de medição e injeção de falhas para testes.

Modelo de 2ª ordem (padrão): duas massas térmicas — câmara/aquecedor (T1) e
carga/sensor (T2) — acopladas por condutância k12, com perdas para o ambiente.

    C1 dT1/dt = P - h1 (T1 - Tamb) - k12 (T1 - T2)
    C2 dT2/dt =      k12 (T1 - T2) - h2 (T2 - Tamb)

Modelo de 1ª ordem: C dT/dt = P - h (T - Tamb).

A leitura do sensor é T2 atrasada por ``transport_delay_s`` e com ruído
gaussiano (``noise_sigma_c``).
"""

from __future__ import annotations

import math
import random
from collections import deque

from ..core.safety import SensorReading
from .backend import HardwareBackend


class SimulatedFurnace:
    def __init__(
        self,
        *,
        order: int = 2,
        t_ambient_c: float = 25.0,
        t_initial_c: float = 25.0,
        power_max_w: float = 3500.0,
        c1_j_per_k: float = 2500.0,
        c2_j_per_k: float = 16000.0,
        h1_w_per_k: float = 0.8,
        h2_w_per_k: float = 0.5,
        k12_w_per_k: float = 250.0,
        c_j_per_k: float = 20000.0,
        h_w_per_k: float = 1.3,
        transport_delay_s: float = 4.0,
        noise_sigma_c: float = 0.2,
        seed: int = 12345,
    ) -> None:
        if order not in (1, 2):
            raise ValueError("order deve ser 1 ou 2")
        self.order = order
        self.t_ambient_c = float(t_ambient_c)
        self.power_max_w = float(power_max_w)
        self.c1_j_per_k = float(c1_j_per_k)
        self.c2_j_per_k = float(c2_j_per_k)
        self.h1_w_per_k = float(h1_w_per_k)
        self.h2_w_per_k = float(h2_w_per_k)
        self.k12_w_per_k = float(k12_w_per_k)
        self.c_j_per_k = float(c_j_per_k)
        self.h_w_per_k = float(h_w_per_k)
        self.transport_delay_s = max(0.0, float(transport_delay_s))
        self.noise_sigma_c = max(0.0, float(noise_sigma_c))
        self._rng = random.Random(seed)

        self.t1_c = float(t_initial_c)  # câmara (ou temperatura única no modelo 1ª ordem)
        self.t2_c = float(t_initial_c)  # carga
        self._delay: deque[tuple[float, float]] = deque()
        self._delay.append((0.0, self.t2_c))
        self._delay_time_s = 0.0
        self._internal_time_s = 0.0

        # Falhas injetáveis
        self.sensor_fault: str | None = None  # None | "open" | "short" | "comm"
        self.frozen = False
        self._frozen_value: float | None = None
        self.heater_stuck_on = False

    @property
    def true_temp_c(self) -> float:
        return self.t2_c if self.order == 2 else self.t1_c

    def reset(self, t_initial_c: float | None = None) -> None:
        if t_initial_c is not None:
            self.t1_c = float(t_initial_c)
            self.t2_c = float(t_initial_c)
        self._delay.clear()
        self._delay.append((0.0, self.true_temp_c))
        self._delay_time_s = 0.0
        self._internal_time_s = 0.0
        self._frozen_value = None

    def step(self, dt_s: float, heater_on: bool) -> None:
        """Integra o modelo por dt_s com o comando binário de aquecedor dado."""
        fraction = 1.0 if (heater_on or self.heater_stuck_on) else 0.0
        self.step_power_fraction(dt_s, fraction)

    def step_power_fraction(self, dt_s: float, fraction: float) -> None:
        """Integra o modelo por dt_s com uma fração de potência (0..1).

        Útil para simulação acelerada: o backend usa o duty médio do SSR em vez
        de amostrar o chaveamento binário em passos de tempo grandes.
        """
        if dt_s <= 0.0 or not math.isfinite(dt_s):
            return
        if self.heater_stuck_on:
            fraction = 1.0
        fraction = max(0.0, min(1.0, float(fraction))) if math.isfinite(fraction) else 0.0
        power = self.power_max_w * fraction
        # Subpassos de no máximo 0.5 s para estabilidade em qualquer dt.
        remaining = float(dt_s)
        while remaining > 1e-12:
            h = min(remaining, 0.5)
            remaining -= h
            self._integrate(h, power)
            self._internal_time_s += h
            self._update_delay(h)

    def _integrate(self, h: float, power_w: float) -> None:
        tamb = self.t_ambient_c
        if self.order == 1:
            q = power_w - self.h_w_per_k * (self.t1_c - tamb)
            self.t1_c += (q / self.c_j_per_k) * h
            self.t2_c = self.t1_c
        else:
            q1 = (
                power_w
                - self.h1_w_per_k * (self.t1_c - tamb)
                - self.k12_w_per_k * (self.t1_c - self.t2_c)
            )
            q2 = self.k12_w_per_k * (self.t1_c - self.t2_c) - self.h2_w_per_k * (self.t2_c - tamb)
            self.t1_c += (q1 / self.c1_j_per_k) * h
            self.t2_c += (q2 / self.c2_j_per_k) * h

    def _update_delay(self, h: float) -> None:
        self._delay_time_s += h
        while self._delay and self._delay_time_s - self._delay[0][0] >= self.transport_delay_s:
            self._delay.popleft()
        self._delay.append((self._delay_time_s, self.true_temp_c))

    def delayed_temp_c(self) -> float:
        if not self._delay or self.transport_delay_s <= 0.0:
            return self.true_temp_c
        target_t = self._delay_time_s - self.transport_delay_s
        # Buffer guarda (t, T) em ordem; procura o ponto mais próximo <= target_t.
        result = self._delay[0][1]
        for t, temp in self._delay:
            if t <= target_t + 1e-9:
                result = temp
            else:
                break
        return result

    def read_sensor(self) -> SensorReading:
        if self.sensor_fault:
            return SensorReading(temp_c=math.nan, fault=self.sensor_fault)
        if self.frozen and self._frozen_value is not None:
            return SensorReading(temp_c=self._frozen_value, fault=None)
        temp = self.delayed_temp_c()
        if self.noise_sigma_c > 0.0:
            temp += self._rng.gauss(0.0, self.noise_sigma_c)
        if self.frozen:
            self._frozen_value = temp
        return SensorReading(temp_c=temp, fault=None)


class SimulatedBackend(HardwareBackend):
    """Backend de hardware simulado, com a mesma interface do backend serial."""

    name = "simulado"
    is_simulated = True
    supports_average_duty = True

    def __init__(self, furnace: SimulatedFurnace | None = None) -> None:
        self.furnace = furnace or SimulatedFurnace()
        self._connected = False
        self._heater_cmd = False
        self._duty_pct = 0.0

    def write_duty(self, duty_pct: float) -> None:
        """Comando de duty médio (0..100 %), usado na simulação acelerada."""
        if not self._connected:
            raise RuntimeError("backend simulado não está aberto")
        self._duty_pct = max(0.0, min(100.0, float(duty_pct)))

    def open(self) -> None:
        self._connected = True

    def close(self) -> None:
        self._connected = False
        self._heater_cmd = False

    @property
    def connected(self) -> bool:
        return self._connected

    def tick(self, dt_s: float) -> None:
        if not self._connected:
            return
        self.furnace.step_power_fraction(dt_s, self._duty_pct / 100.0)

    def read_temperature(self) -> SensorReading:
        if not self._connected:
            raise RuntimeError("backend simulado não está aberto")
        return self.furnace.read_sensor()

    def write_heater(self, on: bool) -> None:
        if not self._connected:
            raise RuntimeError("backend simulado não está aberto")
        self._heater_cmd = bool(on)
        self._duty_pct = 100.0 if on else 0.0
