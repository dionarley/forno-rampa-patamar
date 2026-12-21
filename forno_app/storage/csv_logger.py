"""Logger CSV append-only de telemetria.

Colunas (ordem fixa):
  timestamp_iso, elapsed_s, state, seg_idx, sp_c, pv_c, duty_pct, fault_code

O arquivo é aberto em modo append (nunca sobrescreve um log existente). O
buffer é descarregado (``flush``) a cada ``flush_interval_s`` e sincronizado
com ``os.fsync`` a cada ``fsync_interval_s``, limitando perda de dados em
queda de energia. ``close()`` força flush + fsync.
"""

from __future__ import annotations

import csv
import math
import os
import time
from datetime import datetime
from pathlib import Path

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
    ) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        if filename is None:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"forno_{stamp}.csv"
        self.path = self.directory / filename
        self.flush_interval_s = float(flush_interval_s)
        self.fsync_interval_s = float(fsync_interval_s)
        self._rows_written = 0
        self._closed = False
        file_existed = self.path.exists() and self.path.stat().st_size > 0
        self._file = open(self.path, "a", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        if not file_existed:
            self._writer.writerow(CSV_HEADER)
            self._file.flush()
            os.fsync(self._file.fileno())
        now = time.monotonic()
        self._last_flush = now
        self._last_fsync = now

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def rows_written(self) -> int:
        return self._rows_written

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
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        if now - self._last_flush >= self.flush_interval_s:
            self._flush(now)
        elif now - self._last_fsync >= self.fsync_interval_s:
            self._flush(now, fsync=True)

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

    def __enter__(self) -> "CsvLogger":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
