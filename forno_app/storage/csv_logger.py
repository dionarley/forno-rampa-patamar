"""Logger CSV append-only de telemetria.

Colunas (ordem fixa):
  timestamp_iso, elapsed_s, state, seg_idx, sp_c, pv_c, duty_pct, fault_code

O arquivo é aberto em modo append (nunca sobrescreve um log existente). O
buffer é descarregado (``flush``) a cada ``flush_interval_s`` e sincronizado
com ``os.fsync`` a cada ``fsync_interval_s``, limitando perda de dados em
queda de energia. ``close()`` força flush + fsync.

Os metadados iniciais de cada ciclo (geometria/massa da peça, seção crítica,
política de escalonamento, diffs e ganhos/limites efetivos) são gravados em um
arquivo lateral ``<stem>.meta.json`` ao lado do CSV, preservando exatamente as
8 colunas obrigatórias do arquivo de telemetria.
"""

from __future__ import annotations

import csv
import json
import math
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.engine import TelemetrySample

CSV_HEADER = [
    "timestamp_iso",
    "elapsed_s",
    "state",
    "seg_idx",
    "sp_c",
    "pv_c",
    "duty_pct",
    "fault_code",
]


def _fmt(value: float, decimals: int) -> str:
    if value is None or not math.isfinite(float(value)):
        return "nan"
    return f"{float(value):.{decimals}f}"


class CsvLogger:
    def __init__(
        self,
        directory: str | os.PathLike[str] = "logs",
        filename: str | None = None,
        flush_interval_s: float = 1.0,
        fsync_interval_s: float = 5.0,
        metadata: dict[str, Any] | None = None,
        max_bytes: int | None = None,
        retention_files: int = 0,
    ) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        if filename is None:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"forno_{stamp}.csv"
        self.path = self.directory / filename
        self.metadata_path = self.path.with_suffix(".meta.json")
        self.flush_interval_s = float(flush_interval_s)
        self.fsync_interval_s = float(fsync_interval_s)
        # Rotação por tamanho: o arquivo ativo é fechado (flush + fsync),
        # renomeado para ``<stem>.rotNNNN.csv`` e um novo arquivo com cabeçalho
        # é aberto. A retenção/apagamento dos antigos roda em thread daemon,
        # fora do laço de controle. Nenhuma linha é descartada na rotação.
        self.max_bytes = int(max_bytes) if max_bytes is not None and int(max_bytes) > 0 else None
        self.retention_files = max(0, int(retention_files or 0))
        self._rows_written = 0
        self._closed = False
        self._approx_bytes = 0
        self._rotation_index = 0
        self._rotated_files: list[Path] = []
        self._rotation_threads: list[threading.Thread] = []
        file_existed = self.path.exists() and self.path.stat().st_size > 0
        self._file = open(self.path, "a", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        if not file_existed:
            self._writer.writerow(CSV_HEADER)
            self._file.flush()
            os.fsync(self._file.fileno())
            self._approx_bytes = len(",".join(CSV_HEADER)) + 2
        else:
            try:
                self._approx_bytes = self.path.stat().st_size
            except OSError:
                self._approx_bytes = 0
        now = time.monotonic()
        self._last_flush = now
        self._last_fsync = now
        self._cycles: list[dict[str, Any]] = []
        if metadata is not None:
            self.write_metadata(metadata)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def rows_written(self) -> int:
        return self._rows_written

    @property
    def rotated_files(self) -> list[Path]:
        return list(self._rotated_files)

    @staticmethod
    def disk_free_bytes(directory: str | os.PathLike[str]) -> int:
        try:
            return int(shutil.disk_usage(str(directory)).free)
        except OSError:
            return 0

    def write_metadata(self, metadata: dict[str, Any]) -> Path:
        """Grava/atualiza o arquivo lateral de metadados do ciclo.

        Cada chamada acrescenta um ciclo à lista ``cycles`` do arquivo
        ``<stem>.meta.json`` (escrita atômica via arquivo temporário + rename).
        """
        if not isinstance(metadata, dict):
            raise ValueError("metadados do ciclo devem ser um objeto")
        payload = dict(metadata)
        payload.setdefault("csv_file", self.path.name)
        self._cycles.append(payload)
        self._write_document()
        return self.metadata_path

    def finalize_cycle(self, updates: dict[str, Any], *, index: int = -1) -> Path | None:
        """Acrescenta o encerramento (resultado/estado final) a um ciclo existente.

        Atualiza a entrada ``index`` (padrão: último ciclo) sem criar outra
        entrada em ``cycles``, mantendo o alinhamento com os ciclos do CSV.
        Escrita atômica via temporário + ``os.replace``. Retorna ``None`` se
        nenhum ciclo tiver sido aberto ainda.
        """
        if not isinstance(updates, dict):
            raise ValueError("dados de encerramento do ciclo devem ser um objeto")
        if not self._cycles:
            return None
        idx = int(index)
        if idx < 0:
            idx += len(self._cycles)
        if not (0 <= idx < len(self._cycles)):
            raise IndexError("índice de ciclo fora da faixa dos metadados")
        self._cycles[idx].update(updates)
        self._write_document()
        return self.metadata_path

    def _write_document(self) -> None:
        last_cycle = self._cycles[-1] if self._cycles else {}
        document: dict[str, Any] = {
            "schema_version": 1,
            "csv_file": self.path.name,
        }
        # Cabeçalho da sessão: ecoa os identificadores de rastreabilidade do
        # ciclo mais recente (perfis legados/sem catálogo ficam sem as chaves).
        for key in ("profile_id", "source_ref", "catalog_version"):
            if isinstance(last_cycle, dict) and last_cycle.get(key) is not None:
                document[key] = last_cycle[key]
        document["cycles"] = self._cycles
        tmp = self.metadata_path.with_name(self.metadata_path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(document, ensure_ascii=False, indent=2))
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp, self.metadata_path)

    def log(self, sample: TelemetrySample, now_monotonic: float | None = None) -> None:
        if self._closed:
            raise RuntimeError("CsvLogger já foi fechado")
        row = [
            sample.timestamp_iso,
            _fmt(sample.elapsed_s, 3),
            sample.state,
            int(sample.seg_idx),
            _fmt(sample.sp_c, 2),
            _fmt(sample.pv_c, 2),
            _fmt(sample.duty_pct, 2),
            sample.fault_code or "",
        ]
        self._writer.writerow(row)
        self._rows_written += 1
        self._approx_bytes += len(",".join(str(v) for v in row)) + 2
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        if self.max_bytes is not None and self._approx_bytes >= self.max_bytes:
            self._rotate(now)
            return
        if now - self._last_flush >= self.flush_interval_s:
            self._flush(now)
        elif now - self._last_fsync >= self.fsync_interval_s:
            self._flush(now, fsync=True)

    def _next_rotated_path(self) -> Path:
        while True:
            self._rotation_index += 1
            candidate = self.path.with_name(
                f"{self.path.stem}.rot{self._rotation_index:04d}{self.path.suffix}"
            )
            if not candidate.exists():
                return candidate

    def _rotate(self, now: float) -> None:
        if self._closed:
            return
        old_path = self.path
        try:
            self._file.flush()
            try:
                os.fsync(self._file.fileno())
            except OSError:
                pass
            self._file.close()
        except OSError:
            pass
        rotated = self._next_rotated_path()
        try:
            os.replace(old_path, rotated)
        except OSError:
            # Se não foi possível rotacionar, reabre o arquivo antigo em append
            # para não perder linhas.
            self._file = open(old_path, "a", newline="", encoding="utf-8")
            self._writer = csv.writer(self._file)
            self._last_flush = now
            return
        self._rotated_files.append(rotated)
        try:
            self._file = open(self.path, "w", newline="", encoding="utf-8")
            self._writer = csv.writer(self._file)
            self._writer.writerow(CSV_HEADER)
            self._file.flush()
            try:
                os.fsync(self._file.fileno())
            except OSError:
                pass
            self._approx_bytes = len(",".join(CSV_HEADER)) + 2
        except OSError:
            # Fallback: tenta reabrir o rotacionado em append para continuar.
            self._file = open(rotated, "a", newline="", encoding="utf-8")
            self._writer = csv.writer(self._file)
            self.path = rotated
            self.metadata_path = rotated.with_suffix(".meta.json")
            self._approx_bytes = 0
        self._last_flush = now
        self._last_fsync = now
        if self.retention_files > 0:
            worker = threading.Thread(
                target=self._post_rotation_retention,
                args=(rotated,),
                name="csv-rotation-retention",
                daemon=True,
            )
            self._rotation_threads = [t for t in self._rotation_threads if t.is_alive()]
            self._rotation_threads.append(worker)
            worker.start()

    def _post_rotation_retention(self, rotated: Path) -> None:
        """Copia metadados para a parte rotacionada e aplica retenção (thread)."""
        try:
            if self.metadata_path.is_file():
                meta_dst = rotated.with_suffix(".meta.json")
                try:
                    meta_dst.write_bytes(self.metadata_path.read_bytes())
                except OSError:
                    pass
        except OSError:
            pass
        try:
            pattern = f"{self.path.stem}.rot*{self.path.suffix}"
            parts = sorted(
                (p for p in self.directory.glob(pattern) if p.is_file()),
                key=lambda p: (p.stat().st_mtime_ns, p.name),
            )
            excess = len(parts) - self.retention_files
            for old in parts[: max(0, excess)]:
                try:
                    old.unlink()
                except OSError:
                    pass
                try:
                    meta_old = old.with_suffix(".meta.json")
                    if meta_old.exists():
                        meta_old.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    def _flush(self, now: float, fsync: bool = False) -> None:
        if self._closed:
            return
        self._file.flush()
        self._last_flush = now
        if fsync or (now - self._last_fsync >= self.fsync_interval_s):
            os.fsync(self._file.fileno())
            self._last_fsync = now

    def flush(self, fsync: bool = False) -> None:
        if not self._closed:
            self._flush(time.monotonic(), fsync=fsync)

    def close(self) -> None:
        if self._closed:
            return
        try:
            self._file.flush()
            os.fsync(self._file.fileno())
        finally:
            self._file.close()
            self._closed = True
        for worker in list(self._rotation_threads):
            if worker.is_alive():
                worker.join(timeout=2.0)
        self._rotation_threads.clear()

    def __enter__(self) -> "CsvLogger":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
