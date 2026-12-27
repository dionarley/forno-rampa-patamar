"""Modelos de tarefa reutilizáveis (JSON): revisar em vez de redigitar tudo.

Um modelo reúne o registro de identificação (`TaskRecord`), o perfil, a peça
e o preset/valores de escalonamento de uma tarefa típica. É tolerante como o
registro: seções ausentes significam “não aplicar aquela parte”; o perfil é
conferido na aplicação (arquivo pode não existir nesta instalação), sem
derrubar o restante.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .geometry import WorkpieceSpec
from .task_record import TaskRecord

TASK_TEMPLATE_DOCUMENT = "modelo_tarefa"
TASK_TEMPLATE_SCHEMA_VERSION = 1
_SCALING_KEYS = (
    "preset",
    "soak_base_min",
    "soak_min_per_mm",
    "soak_min_per_in",
    "soak_delay_per_in_min",
    "ramp_cap_base_c_h",
    "cooling_cap_base_c_h",
)
_PRESET_KEYS = ("padrao", "conservador", "rapido", "personalizado")


def _clean(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.strip()


@dataclass
class TaskTemplate:
    name: str = ""
    task: TaskRecord = field(default_factory=TaskRecord)
    profile_file: str = ""
    workpiece: dict[str, Any] | None = None
    scaling: dict[str, Any] = field(default_factory=dict)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "document": TASK_TEMPLATE_DOCUMENT,
            "schema_version": TASK_TEMPLATE_SCHEMA_VERSION,
            "name": self.name,
            "task": self.task.to_dict(),
            "profile_file": self.profile_file,
            "workpiece": self.workpiece,
            "scaling": dict(self.scaling),
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "TaskTemplate":
        if not isinstance(data, dict):
            return cls()
        task_raw = data.get("task") if isinstance(data.get("task"), dict) else data
        scaling_raw = data.get("scaling") if isinstance(data.get("scaling"), dict) else {}
        scaling = {key: scaling_raw[key] for key in _SCALING_KEYS if key in scaling_raw}
        workpiece = data.get("workpiece") if isinstance(data.get("workpiece"), dict) else None
        return cls(
            name=_clean(data.get("name")),
            task=TaskRecord.from_dict(task_raw),
            profile_file=_clean(data.get("profile_file") or data.get("profile")),
            workpiece=workpiece,
            scaling=scaling,
            notes=_clean(data.get("notes")),
        )

    def problems(self, profiles_dir: Path | None = None) -> list[str]:
        """Problemas estruturais (e de perfil ausente, se ``profiles_dir`` dado)."""
        problems: list[str] = []
        if not self.name:
            problems.append("Modelo sem nome.")
        if self.profile_file:
            file_name = Path(self.profile_file).name
            if file_name != self.profile_file or not file_name.endswith(".json"):
                problems.append(f"profile_file inválido: {self.profile_file!r} (use só o nome do arquivo).")
            elif profiles_dir is not None and not (Path(profiles_dir) / file_name).is_file():
                problems.append(f"Perfil não encontrado nesta instalação: {file_name}")
        preset = str(self.scaling.get("preset") or "")
        if preset and preset not in _PRESET_KEYS:
            problems.append(f"Preset de escalonamento desconhecido: {preset!r}")
        if self.workpiece is not None:
            try:
                WorkpieceSpec.from_dict(dict(self.workpiece)).validated()
            except Exception as exc:  # tolerante: vira aviso, não erro fatal
                problems.append(f"Peça do modelo inválida: {exc}")
        return problems

    def workpiece_spec(self) -> WorkpieceSpec | None:
        if self.workpiece is None:
            return None
        try:
            return WorkpieceSpec.from_dict(dict(self.workpiece))
        except Exception:
            return None


def load_task_template(path: str | Path) -> TaskTemplate:
    target = Path(path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"não foi possível ler o modelo: {exc}") from exc
    except ValueError as exc:
        raise ValueError(f"modelo JSON inválido: {exc}") from exc
    template = TaskTemplate.from_dict(data)
    if template.task.is_empty() and not template.profile_file and template.workpiece is None:
        raise ValueError("arquivo sem modelo de tarefa reconhecível")
    return template


def save_task_template(template: TaskTemplate, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(template.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return target
