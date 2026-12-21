"""Recuperação de estado após queda de energia/reinício.

Grava um snapshot JSON de forma atômica (arquivo temporário + fsync +
``os.replace``). O snapshot guarda o perfil em execução, estado da máquina,
segmento, tempo decorrido, ganhos e janela SSR. Na inicialização a UI apenas
oferece restaurar o perfil/configuração — o forno nunca é religado
automaticamente.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..core.state_machine import FurnaceState

ACTIVE_STATES = {
    FurnaceState.RAMP.value,
    FurnaceState.SOAK.value,
    FurnaceState.COOL.value,
    FurnaceState.HOLD.value,
    FurnaceState.FAULT.value,
}


class StateStore:
    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def save(self, snapshot: dict[str, Any]) -> None:
        text = json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n"
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def load(self) -> dict[str, Any] | None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError:
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def load_interrupted(self) -> dict[str, Any] | None:
        """Retorna o snapshot se a última sessão estava ativa/em falha."""
        snap = self.load()
        if not snap:
            return None
        if snap.get("state") in ACTIVE_STATES and snap.get("profile"):
            return snap
        return None
