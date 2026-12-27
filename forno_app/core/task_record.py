"""Identificação rastreável da tarefa (peça/lote) e responsáveis da operação.

Registro único e tolerante: todos os campos são opcionais (a ausência vira
aviso, nunca erro de validação), carimbado nos metadados do ciclo, na ficha
de processo e no relatório de rampas. Não pertence ao JSON do perfil (molde
reutilizável): vive no rascunho da tarefa e, após o início, no sidecar
``.meta.json`` do CSV.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

_MAX_FIELD_LEN = 200


def _clean(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.strip()[:_MAX_FIELD_LEN]


@dataclass
class TaskRecord:
    task_id: str = ""
    operator: str = ""
    reviewer: str = ""
    supervisor: str = ""
    source: str = "manual"

    def __post_init__(self) -> None:
        self.task_id = _clean(self.task_id)
        self.operator = _clean(self.operator)
        self.reviewer = _clean(self.reviewer)
        self.supervisor = _clean(self.supervisor)
        self.source = _clean(self.source) or "manual"

    @property
    def has_id(self) -> bool:
        return bool(self.task_id)

    def is_empty(self) -> bool:
        return not (self.task_id or self.operator or self.reviewer or self.supervisor)

    def warnings_pt(self) -> list[str]:
        warnings: list[str] = []
        if not self.task_id:
            warnings.append(
                "ID do lote/peça não informado — rastreabilidade incompleta neste registro."
            )
        if not self.operator:
            warnings.append("Executante não informado.")
        if not self.reviewer:
            warnings.append("Revisor não informado.")
        if not self.supervisor:
            warnings.append("Supervisor não informado.")
        return warnings

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "operator": self.operator,
            "reviewer": self.reviewer,
            "supervisor": self.supervisor,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "TaskRecord":
        if not isinstance(data, dict):
            return cls()
        return cls(
            task_id=_clean(data.get("task_id") or data.get("lot") or data.get("id")),
            operator=_clean(data.get("operator") or data.get("executor")),
            reviewer=_clean(data.get("reviewer") or data.get("revisor")),
            supervisor=_clean(data.get("supervisor")),
            source=_clean(data.get("source")) or "manual",
        )

    def filled_from(self, other: "TaskRecord") -> "TaskRecord":
        """Cópia preenchendo só os campos vazios a partir de ``other`` (importação)."""
        return TaskRecord(
            task_id=self.task_id or other.task_id,
            operator=self.operator or other.operator,
            reviewer=self.reviewer or other.reviewer,
            supervisor=self.supervisor or other.supervisor,
            source=other.source if (other.source and other.source != "manual") else self.source,
        )
