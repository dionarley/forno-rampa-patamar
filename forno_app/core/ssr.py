"""Time-proportioning para SSR zero-crossing.

Converte um duty cycle (0..100 %) em comando liga/desliga do SSR com janela
``window_s`` (tipicamente 1..5 s). Dentro de cada janela o SSR fica ligado
pelos primeiros ``duty% * window`` segundos.

Para não perder resolução quando o período de amostragem do controle é uma
fração grosseira da janela, o tempo de ligação é quantizado ao passo de
amostragem com transporte do erro (Bresenham/delta-sigma): o duty médio de
longo prazo converge para o duty comandado.
"""

from __future__ import annotations

import math


class TimeProportioner:
    MIN_WINDOW_S = 1.0
    MAX_WINDOW_S = 5.0

    def __init__(self, window_s: float = 2.0, allow_out_of_range: bool = False) -> None:
        self._window_s = 2.0
        self.set_window(window_s, allow_out_of_range=allow_out_of_range)
        self.reset()

    @property
    def window_s(self) -> float:
        return self._window_s

    def set_window(self, window_s: float, allow_out_of_range: bool = False) -> None:
        window_s = float(window_s)
        if not math.isfinite(window_s) or window_s <= 0.0:
            raise ValueError("janela SSR deve ser finita e > 0")
        if not allow_out_of_range and not (self.MIN_WINDOW_S <= window_s <= self.MAX_WINDOW_S):
            raise ValueError(
                f"janela SSR deve estar entre {self.MIN_WINDOW_S:g} e {self.MAX_WINDOW_S:g} s "
                f"(recebido {window_s:g} s)"
            )
        self._window_s = window_s

    def reset(self) -> None:
        self._last_elapsed: float | None = None
        self._window_index: int | None = None
        self._carry_s = 0.0
        self._on_time_s = 0.0

    def command(self, duty_pct: float, elapsed_s: float, enabled: bool = True) -> bool:
        """Retorna True se o SSR deve estar ligado neste instante."""
        if elapsed_s is None or not math.isfinite(elapsed_s) or elapsed_s < 0.0:
            elapsed_s = 0.0

        if not enabled or not math.isfinite(duty_pct) or duty_pct <= 0.0:
            if enabled is False or (math.isfinite(duty_pct) and duty_pct <= 0.0):
                self._last_elapsed = elapsed_s
                self._window_index = None
                self._carry_s = 0.0
                self._on_time_s = 0.0
            return False

        if duty_pct >= 100.0:
            self._last_elapsed = elapsed_s
            self._window_index = None
            self._carry_s = 0.0
            self._on_time_s = self._window_s
            return True

        tick_dt: float | None = None
        if self._last_elapsed is not None and elapsed_s > self._last_elapsed:
            tick_dt = elapsed_s - self._last_elapsed
        self._last_elapsed = elapsed_s

        w = self._window_s
        window_idx = int(elapsed_s // w)
        offset = elapsed_s - window_idx * w

        if self._window_index != window_idx:
            self._window_index = window_idx
            exact_on = (duty_pct / 100.0) * w + self._carry_s
            if tick_dt is not None and tick_dt > 0.0:
                quantized = round(exact_on / tick_dt) * tick_dt
            else:
                quantized = exact_on
            quantized = max(0.0, min(w, quantized))
            self._carry_s = exact_on - quantized
            self._on_time_s = quantized

        return offset < self._on_time_s - 1e-12
