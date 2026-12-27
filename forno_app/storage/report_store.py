"""Armazenamento e geração de documentos opcionais do ciclo (ficha e relatório).

Este módulo concentra o que envolve arquivos para os documentos opcionais:

- localizar/ler o CSV de telemetria (arquivo ativo + rotações ``.rotNNNN.csv``
  mais antigas, em ordem cronológica) e o sidecar ``.meta.json``;
- montar o relatório de rampas a partir do CSV lido;
- gravar a ficha de processo e o relatório de rampas em HTML ou Markdown com
  escrita atômica (temporário no mesmo diretório + ``fsync`` + ``os.replace``).

Nada é gerado automaticamente: o usuário aciona a geração na UI (ou chama
estas funções).  O diretório padrão de saída é ``<pai de logs_dir>/reports``.
"""

from __future__ import annotations

import csv
import json
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from ..core.process_report import (
    analyze_telemetry,
    render_ramp_report_html,
    render_ramp_report_markdown,
)
from ..core.process_sheet import (
    build_process_sheet,
    render_process_sheet_html,
    render_process_sheet_markdown,
)
from ..core.profile import Profile
from ..core.profile_scaler import ScaledProfileResult
from .csv_logger import CSV_HEADER

REPORT_FORMATS: tuple[str, ...] = ("html", "md")

SUPPORTED_FORMATS_PT: dict[str, str] = {
    "html": "HTML (imprimir/PDF)",
    "md": "Markdown (.md)",
}

FORMAT_FILE_FILTERS: dict[str, str] = {
    "html": "Documento HTML (*.html *.htm)",
    "md": "Documento Markdown (*.md)",
}

_ROTATED_RE = re.compile(r"^(?P<stem>.+)\.rot(?P<index>\d{4})$", re.IGNORECASE)


def normalize_format(fmt: str | None) -> str:
    """Normaliza o formato para ``html`` ou ``md`` (aceita ``markdown``)."""
    text = str(fmt or "html").strip().lower().lstrip(".")
    if text in ("html", "htm"):
        return "html"
    if text in ("md", "markdown"):
        return "md"
    raise ValueError(f"formato de documento não suportado: {fmt!r} (use html ou md)")


def format_from_path(path: str | os.PathLike[str], default: str = "html") -> str:
    suffix = Path(path).suffix.lower()
    if suffix in (".html", ".htm"):
        return "html"
    if suffix in (".md", ".markdown"):
        return "md"
    return normalize_format(default)


def default_reports_dir(logs_dir: str | os.PathLike[str]) -> Path:
    """Diretório padrão de documentos: irmão ``reports`` do diretório de logs."""
    logs = Path(logs_dir).expanduser()
    return logs.parent / "reports"


def slugify(text: Any, *, max_len: int = 48) -> str:
    """Slug ASCII-safe para nomes de arquivo (remove acentos e espaços)."""
    raw = unicodedata.normalize("NFKD", str(text or ""))
    ascii_text = "".join(ch for ch in raw if not unicodedata.combining(ch))
    lowered = ascii_text.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "_", lowered).strip("_")
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip("_")
    return slug or "processo"


def _timestamp_tag(stamp: datetime | None = None) -> str:
    moment = stamp or datetime.now()
    return moment.strftime("%Y%m%d_%H%M%S")


def default_process_sheet_path(
    profile: Profile | str,
    *,
    fmt: str = "html",
    reports_dir: str | os.PathLike[str],
    stamp: datetime | None = None,
) -> Path:
    name = profile.name if isinstance(profile, Profile) else str(profile)
    extension = "md" if normalize_format(fmt) == "md" else "html"
    filename = f"ficha_processo_{slugify(name)}_{_timestamp_tag(stamp)}.{extension}"
    return Path(reports_dir).expanduser() / filename


def default_ramp_report_path(
    csv_path: str | os.PathLike[str],
    *,
    fmt: str = "html",
    reports_dir: str | os.PathLike[str],
    stamp: datetime | None = None,
) -> Path:
    source = Path(csv_path)
    stem = source.stem
    match = _ROTATED_RE.match(stem)
    if match:
        stem = match.group("stem")
    extension = "md" if normalize_format(fmt) == "md" else "html"
    filename = f"relatorio_rampas_{slugify(stem)}_{_timestamp_tag(stamp)}.{extension}"
    return Path(reports_dir).expanduser() / filename


def write_text_atomic(path: str | os.PathLike[str], text: str) -> Path:
    """Grava ``text`` (UTF-8) de forma atômica: tmp + fsync + ``os.replace``."""
    target = Path(path).expanduser()
    if target.exists() and target.is_dir():
        raise IsADirectoryError(f"destino é um diretório: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def render_sheet(sheet: Mapping[str, Any], fmt: str = "html") -> str:
    normalized = normalize_format(fmt)
    if normalized == "md":
        return render_process_sheet_markdown(dict(sheet))
    return render_process_sheet_html(dict(sheet))


def render_report(report: Mapping[str, Any], fmt: str = "html") -> str:
    normalized = normalize_format(fmt)
    if normalized == "md":
        return render_ramp_report_markdown(dict(report))
    return render_ramp_report_html(dict(report))


def save_process_sheet(
    sheet: Mapping[str, Any],
    path: str | os.PathLike[str],
    *,
    fmt: str | None = None,
) -> Path:
    """Renderiza e grava a ficha de processo (HTML ou Markdown) atomicamente."""
    chosen = normalize_format(fmt) if fmt is not None else format_from_path(path)
    return write_text_atomic(path, render_sheet(sheet, chosen))


def save_ramp_report(
    report: Mapping[str, Any],
    path: str | os.PathLike[str],
    *,
    fmt: str | None = None,
) -> Path:
    """Renderiza e grava o relatório de rampas (HTML ou Markdown) atomicamente."""
    chosen = normalize_format(fmt) if fmt is not None else format_from_path(path)
    return write_text_atomic(path, render_report(report, chosen))


@dataclass
class TelemetryLog:
    """Conteúdo lido de um CSV de telemetria (incluindo rotações anteriores)."""

    source: Path
    rows: list[dict[str, str]] = field(default_factory=list)
    metadata: dict[str, Any] | None = None
    files: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def rotated_siblings(csv_path: str | os.PathLike[str]) -> list[Path]:
    """Arquivos ``<stem>.rotNNNN.csv`` irmãos do CSV ativo, do mais antigo ao mais novo."""
    base = Path(csv_path)
    if _ROTATED_RE.match(base.stem):
        return []
    found: list[tuple[int, Path]] = []
    try:
        candidates = list(base.parent.glob(f"{base.stem}.rot*.csv"))
    except OSError:
        return []
    for candidate in candidates:
        match = _ROTATED_RE.match(candidate.stem)
        if match and match.group("stem") == base.stem and candidate.suffix.lower() == ".csv":
            found.append((int(match.group("index")), candidate))
    found.sort(key=lambda item: item[0])
    return [path for _, path in found]


def _read_csv_rows(csv_path: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header: list[str] | None = None
        for raw in reader:
            if header is None:
                if not raw or all(not str(cell).strip() for cell in raw):
                    continue
                header = [str(cell).strip() for cell in raw]
                missing = [column for column in CSV_HEADER if column not in header]
                if missing:
                    raise ValueError(
                        f"CSV de telemetria '{csv_path.name}' sem coluna(s) obrigatória(s): "
                        + ", ".join(missing)
                    )
                index = {column: header.index(column) for column in CSV_HEADER}
                continue
            if not raw or all(not str(cell).strip() for cell in raw):
                continue
            row: dict[str, str] = {}
            for column in CSV_HEADER:
                pos = index[column]
                row[column] = str(raw[pos]).strip() if pos < len(raw) else ""
            rows.append(row)
    if header is None:
        raise ValueError(f"CSV de telemetria '{csv_path.name}' está vazio (sem cabeçalho)")
    return rows


def _read_metadata(meta_path: Path, warnings: list[str]) -> dict[str, Any] | None:
    if not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warnings.append(f"Metadados laterais '{meta_path.name}' ignorados: {exc}")
        return None
    if not isinstance(data, dict):
        warnings.append(f"Metadados laterais '{meta_path.name}' ignorados: formato inválido")
        return None
    return data


def load_telemetry_csv(
    csv_path: str | os.PathLike[str],
    *,
    include_rotations: bool = True,
) -> TelemetryLog:
    """Lê um CSV de telemetria (base + rotações anteriores) e seu sidecar JSON.

    Se ``csv_path`` for o arquivo ativo ``<stem>.csv`` e existirem rotações
    ``<stem>.rotNNNN.csv``, elas são lidas primeiro, em ordem de índice, para
    que os ciclos antigos precedam os atuais.  Um arquivo rotacionado
    escolhido diretamente é lido sozinho.  Levanta ``FileNotFoundError`` se o
    arquivo não existir e ``ValueError`` para CSV vazio, sem cabeçalho válido
    ou sem as 8 colunas obrigatórias.
    """
    source = Path(csv_path).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"CSV de telemetria não encontrado: {source}")

    files: list[Path] = []
    if include_rotations:
        files.extend(rotated_siblings(source))
    files.append(source)

    rows: list[dict[str, str]] = []
    for item in files:
        rows.extend(_read_csv_rows(item))
    if not rows:
        raise ValueError("CSV de telemetria não contém linhas de dados")

    warnings: list[str] = []
    metadata: dict[str, Any] | None = None
    # O sidecar do arquivo ativo é o mais completo; para um rotacionado, usa o
    # próprio sidecar e, se ausente, tenta o último sidecar encontrado.
    candidates = [source.with_suffix(".meta.json")]
    if include_rotations:
        for item in reversed(files[:-1]):
            candidates.append(item.with_suffix(".meta.json"))
    for candidate in candidates:
        metadata = _read_metadata(candidate, warnings)
        if metadata is not None:
            break

    return TelemetryLog(
        source=source,
        rows=rows,
        metadata=metadata,
        files=files,
        warnings=warnings,
    )


def build_ramp_report_from_csv(
    csv_path: str | os.PathLike[str],
    *,
    profile: Profile | None = None,
    cycle_index: int | None = None,
    tolerance_c: float | None = None,
    start_temp_c: float = 25.0,
    include_rotations: bool = True,
    task_record=None,
) -> dict[str, Any]:
    """Lê o CSV (+ rotações/sidecar) e devolve o relatório estruturado.

    Sem amostras válidas ou com CSV inválido levanta ``ValueError``/
    ``FileNotFoundError`` sem gravar nenhum arquivo.
    """
    log = load_telemetry_csv(csv_path, include_rotations=include_rotations)
    report = analyze_telemetry(
        log.rows,
        profile=profile,
        metadata=log.metadata,
        tolerance_c=tolerance_c,
        start_temp_c=start_temp_c,
        cycle_index=cycle_index,
        source_name=log.source.name,
        task_record=task_record,
    )
    if log.warnings:
        report["warnings"] = list(log.warnings) + list(report.get("warnings", []))
    report["source_files"] = [item.name for item in log.files]
    return report


def generate_process_sheet_document(
    profile: Profile,
    path: str | os.PathLike[str],
    *,
    result: ScaledProfileResult | None = None,
    fmt: str | None = None,
    start_temp_c: float = 25.0,
    operator: str = "",
    lot: str = "",
    notes: str = "",
    task_record=None,
) -> Path:
    """Atalho: monta a ficha e grava em ``path`` (HTML/Markdown)."""
    sheet = build_process_sheet(
        profile,
        result=result,
        start_temp_c=start_temp_c,
        operator=operator,
        lot=lot,
        notes=notes,
        task_record=task_record,
    )
    return save_process_sheet(sheet, path, fmt=fmt)
