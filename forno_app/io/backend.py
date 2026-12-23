"""Abstração de hardware (backend de E/S) para o controlador de forno.

O núcleo de controle (``forno_app.core``) não conhece hardware: ele recebe
``SensorReading`` e devolve o comando liga/desliga do SSR. Este módulo define
o contrato implementado pelos backends concreto (simulado ou serial/Modbus).
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..core.safety import SensorReading
from ..core.signaling import SignalCommand


class BackendError(RuntimeError):
    """Erro de E/S (porta fechada, timeout, CRC inválido, resposta inválida...)."""


class HardwareBackend(ABC):
    name: str = "abstrato"

    @abstractmethod
    def open(self) -> None:
        """Abre a comunicação com o hardware."""

    @abstractmethod
    def close(self) -> None:
        """Fecha a comunicação."""

    @property
    @abstractmethod
    def connected(self) -> bool:
        ...

    @abstractmethod
    def read_temperature(self) -> SensorReading:
        """Lê o termopar. Em falha de comunicação, pode levantar BackendError."""

    @abstractmethod
    def write_heater(self, on: bool) -> None:
        """Comanda o SSR (True = ligado). Em falha, pode levantar BackendError."""

    def write_signaling(self, command: SignalCommand) -> None:
        """Comanda sinalizadores físicos (opcional)."""
        raise BackendError("backend não suporta saída de sinalização física")

    def tick(self, dt_s: float) -> None:
        """Avança o tempo interno de backends simulados (no-op para hardware real)."""
        return None
