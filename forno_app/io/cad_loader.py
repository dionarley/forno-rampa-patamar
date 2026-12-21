"""Carregamento de arquivos CAD para a peça do forno (STL/STEP/DXF/SVG).

Este módulo isola todos os parsers e bibliotecas opcionais, mantendo
``forno_app/core/geometry.py`` livre de dependências de CAD.  O resultado é um
``WorkpieceSpec`` com volume, área superficial, bbox, seção crítica estimada e
massa já normalizados em mm / cm³ / cm² / kg — pronto para o escalonamento em
``core/profile_scaler.py``.

Formatos e dependências
-----------------------
* **STL** — ``trimesh`` + ``numpy`` (obrigatórias). Exige malha fechada
  (*watertight*) e normais consistentes; malha aberta ou invertida gera erro
  claro em vez de volume silenciosamente errado.
* **DXF** — ``ezdxf`` (obrigatória). Lê contornos fechados (``LWPOLYLINE``,
  ``POLYLINE``, ``CIRCLE``, ``ELLIPSE``, ``SPLINE`` fechada e cadeias de
  ``LINE``/``ARC``) e subtrai ilhas internas pelo critério par-ímpar. Exige
  ``extrusion_mm`` para calcular o volume.
* **SVG** — parser XML nativo (sem dependência extra). Suporta ``circle``,
  ``ellipse``, ``rect``, ``polygon``, ``polyline`` fechada, ``path`` (com curvas
  Bézier e arcos) e ``transform`` básicos; mesma regra de furos e extrusão.
* **STEP** — dependência opcional ``cadquery`` (extra ``step``) ou ``OCP`` /
  ``pythonocc-core``. Sem nenhum backend instalado, o app continua funcionando
  e o carregamento STEP retorna ``CadMissingDependencyError`` com instrução de
  instalação.

Todas as unidades de entrada são explícitas (``mm``, ``cm``, ``in``; ``px`` a
96 dpi apenas para SVG) e normalizadas internamente para mm.
"""

from __future__ import annotations

import hashlib
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..core.geometry import (
    CAD_SOURCE_LABELS_PT,
    CAD_UNITS,
    DEFAULT_DENSITY_KG_M3,
    DEFAULT_SHAPE_FACTOR,
    UNIT_LABELS_PT,
    UNIT_TO_MM,
    WorkpieceSpec,
)

EXTENSION_TO_SOURCE_TYPE: dict[str, str] = {
    ".stl": "stl",
    ".step": "step",
    ".stp": "step",
    ".dxf": "dxf",
    ".svg": "svg",
}
SOURCE_2D_TYPES: tuple[str, ...] = ("dxf", "svg")
CAD_FILE_FILTER = (
    "Arquivos CAD (*.step *.stp *.stl *.dxf *.svg);;"
    "STL (*.stl);;STEP (*.step *.stp);;DXF (*.dxf);;SVG (*.svg)"
)
CAD_EXTENSIONS_LABEL = ".step/.stp, .stl, .dxf, .svg"


class CadLoadError(ValueError):
    """Falha de leitura/validação de um arquivo CAD."""


class CadMissingDependencyError(CadLoadError):
    """Dependência opcional (ex.: backend STEP) não instalada."""


class CadMeshError(CadLoadError):
    """Malha STL inválida (aberta, degenerada ou com normais invertidas)."""


@dataclass
class CadBodyInfo:
    """Um corpo sólido extraído de um arquivo STEP (ou o único corpo STL)."""

    index: int
    name: str
    volume_mm3: float
    area_mm2: float
    bbox_min_mm: tuple[float, float, float]
    bbox_max_mm: tuple[float, float, float]

    @property
    def bbox_mm(self) -> tuple[float, float, float]:
        return tuple(
            max(0.0, self.bbox_max_mm[i] - self.bbox_min_mm[i]) for i in range(3)
        )  # type: ignore[return-value]

    @property
    def volume_cm3(self) -> float:
        return self.volume_mm3 / 1000.0

    @property
    def area_cm2(self) -> float:
        return self.area_mm2 / 100.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "volume_mm3": round(self.volume_mm3, 6),
            "volume_cm3": round(self.volume_cm3, 6),
            "area_mm2": round(self.area_mm2, 6),
            "area_cm2": round(self.area_cm2, 6),
            "bbox_mm": [round(v, 6) for v in self.bbox_mm],
            "bbox_min_mm": [round(v, 6) for v in self.bbox_min_mm],
            "bbox_max_mm": [round(v, 6) for v in self.bbox_max_mm],
        }


@dataclass
class CadPreview:
    """Projeção 2D leve (contornos/polilinha em mm) para desenho em QPainter."""

    loops: list[list[tuple[float, float]]] = field(default_factory=list)
    bbox_2d: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "bbox_2d": [round(v, 6) for v in self.bbox_2d],
            "loops": [
                [[round(x, 4), round(y, 4)] for x, y in loop] for loop in self.loops
            ],
        }


@dataclass
class CadInspection:
    """Resultado da inspeção de um arquivo CAD antes da extrusão (2D)."""

    source_type: str
    source_path: str
    hash_sha256: str
    unit: str
    is_2d: bool
    bbox_mm: tuple[float, float, float]
    area_2d_mm2: float | None = None
    perimeter_2d_mm: float | None = None
    bodies: list[CadBodyInfo] = field(default_factory=list)
    preview: CadPreview = field(default_factory=CadPreview)
    notes: list[str] = field(default_factory=list)

    @property
    def total_volume_mm3(self) -> float:
        return sum(b.volume_mm3 for b in self.bodies)

    @property
    def total_area_mm2(self) -> float:
        return sum(b.area_mm2 for b in self.bodies)

    @property
    def total_volume_cm3(self) -> float:
        return self.total_volume_mm3 / 1000.0

    @property
    def total_area_cm2(self) -> float:
        return self.total_area_mm2 / 100.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_type": self.source_type,
            "source_path": self.source_path,
            "hash_sha256": self.hash_sha256,
            "unit": self.unit,
            "is_2d": self.is_2d,
            "bbox_mm": [round(v, 6) for v in self.bbox_mm],
            "area_2d_mm2": round(self.area_2d_mm2, 6) if self.area_2d_mm2 is not None else None,
            "perimeter_2d_mm": (
                round(self.perimeter_2d_mm, 6) if self.perimeter_2d_mm is not None else None
            ),
            "bodies": [b.to_dict() for b in self.bodies],
            "preview": self.preview.to_dict(),
            "notes": list(self.notes),
        }


@dataclass
class CadLoadResult:
    """Resultado completo do carregamento de um CAD para a peça do forno."""

    workpiece: WorkpieceSpec
    inspection: CadInspection
    selected_body_index: int | None = None
    notes: list[str] = field(default_factory=list)
    preview_override: CadPreview | None = None

    @property
    def source_type(self) -> str:
        return self.workpiece.source_type

    @property
    def hash_sha256(self) -> str:
        return self.workpiece.hash_sha256 or ""

    @property
    def volume_mm3(self) -> float:
        return self.workpiece.volume_calculado_mm3()

    @property
    def volume_cm3(self) -> float:
        return self.workpiece.volume_cm3

    @property
    def area_superficial_cm2(self) -> float | None:
        return self.workpiece.area_superficial_cm2

    @property
    def bbox_mm(self) -> tuple[float, float, float] | None:
        return self.workpiece.bbox_mm

    @property
    def secao_critica_mm(self) -> float:
        return self.workpiece.secao_critica_mm

    @property
    def secao_critica_estimada_mm(self) -> float:
        return self.workpiece.secao_critica_estimada_mm

    @property
    def razao_sv_cm(self) -> float | None:
        return self.workpiece.razao_sv_cm

    @property
    def massa_kg(self) -> float:
        return self.workpiece.massa_efetiva_kg

    @property
    def preview(self) -> CadPreview:
        if self.preview_override is not None and self.preview_override.loops:
            return self.preview_override
        return self.inspection.preview

    @property
    def bodies(self) -> list[CadBodyInfo]:
        return self.inspection.bodies

    def summary_pt(self) -> str:
        spec = self.workpiece
        label = CAD_SOURCE_LABELS_PT.get(spec.source_type, spec.source_type.upper())
        file_name = Path(spec.source_path).name if spec.source_path else "(sem caminho)"
        sha = (spec.hash_sha256 or "")[:12]
        lines = [
            f"Origem: calculado via CAD ({label}) — {file_name}"
            + (f" • sha256 {sha}…" if sha else ""),
            spec.cad_metrics_summary_pt(),
        ]
        if spec.is_2d_cad:
            lines.append(
                f"Extrusão: {spec.extrusao_mm:g} mm • área 2D líquida: "
                f"{spec.area_2d_mm2:.2f} mm² • unidade de entrada: {spec.unidade_entrada}"
            )
        elif spec.bbox_mm is not None and self.inspection.bodies:
            if len(self.inspection.bodies) > 1:
                if self.selected_body_index is None:
                    lines.append(f"STEP: {len(self.inspection.bodies)} corpos somados")
                else:
                    lines.append(f"STEP: corpo {self.selected_body_index + 1} selecionado")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "workpiece": self.workpiece.to_dict(),
            "inspection": self.inspection.to_dict(),
            "selected_body_index": self.selected_body_index,
            "notes": list(self.notes),
            "preview": self.preview.to_dict(),
        }


# ---------------------------------------------------------------------------
# Utilitários gerais
# ---------------------------------------------------------------------------
def detect_source_type(path: str | Path) -> str:
    """Retorna ``stl|step|dxf|svg`` pela extensão ou levanta ``CadLoadError``."""
    ext = Path(path).suffix.lower()
    if ext not in EXTENSION_TO_SOURCE_TYPE:
        raise CadLoadError(
            f"extensão '{ext or '(sem extensão)'}' não suportada; use {CAD_EXTENSIONS_LABEL}"
        )
    return EXTENSION_TO_SOURCE_TYPE[ext]


def source_type_from_path(path: str | Path) -> str | None:
    """Como :func:`detect_source_type`, mas devolve ``None`` para extensão desconhecida."""
    try:
        return detect_source_type(path)
    except CadLoadError:
        return None


def is_2d_source(source_type: str) -> bool:
    return source_type in SOURCE_2D_TYPES


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _validate_unit(unit: str, source_type: str) -> None:
    if unit not in CAD_UNITS:
        raise CadLoadError(f"unidade '{unit}' inválida; use {', '.join(CAD_UNITS)}")
    if unit == "px" and source_type != "svg":
        raise CadLoadError("unidade 'px' só é aplicável a arquivos SVG (use mm, cm ou in)")


def _finite_positive(value: Any) -> bool:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v > 0.0


def _scale_tuple(values: Any, factor: float) -> tuple[float, float, float]:
    return tuple(float(v) * factor for v in values)  # type: ignore[return-value]


def _body_preview_rect(
    bmin: tuple[float, float, float],
    bmax: tuple[float, float, float],
    label: str,
) -> CadPreview:
    ext = [max(0.0, bmax[i] - bmin[i]) for i in range(3)]
    axes = sorted(range(3), key=lambda i: ext[i], reverse=True)[:2]
    w, h = ext[axes[0]], ext[axes[1]]
    w = max(w, 1e-6)
    h = max(h, 1e-6)
    loop = [(0.0, 0.0), (w, 0.0), (w, h), (0.0, h), (0.0, 0.0)]
    return CadPreview(loops=[loop], bbox_2d=(0.0, 0.0, w, h), label=label)


def _preview_from_points(
    vertices: Any,
    factor: float,
    label: str,
    bbox_min: tuple[float, float, float],
    bbox_max: tuple[float, float, float],
) -> CadPreview:
    # Escolhe os dois eixos de maior extensão para a projeção 2D.
    ext = [max(0.0, bbox_max[i] - bbox_min[i]) for i in range(3)]
    axes = sorted(range(3), key=lambda i: ext[i], reverse=True)[:2]
    pts_all = [(float(v[axes[0]]) * factor, float(v[axes[1]]) * factor) for v in vertices]
    if len(pts_all) > 30000:
        stride = max(1, len(pts_all) // 30000)
        sampled = pts_all[::stride]
        # Garante que os extremos absolutos participem do casco convexo.
        min_x = min(pts_all, key=lambda p: p[0])
        max_x = max(pts_all, key=lambda p: p[0])
        min_y = min(pts_all, key=lambda p: p[1])
        max_y = max(pts_all, key=lambda p: p[1])
        sampled.extend([min_x, max_x, min_y, max_y])
        pts_all = sampled
    hull = _convex_hull_2d(pts_all)
    if not hull:
        return CadPreview(loops=[], bbox_2d=(0.0, 0.0, 1.0, 1.0), label=label)
    xs = [p[0] for p in hull]
    ys = [p[1] for p in hull]
    bbox2d = (min(xs), min(ys), max(xs), max(ys))
    return CadPreview(loops=[hull], bbox_2d=bbox2d, label=label)


def _convex_hull_2d(points: list[tuple[float, float]]) -> list[list[float]]:
    pts = sorted(set((round(float(x), 6), round(float(y), 6)) for x, y in points))
    if len(pts) <= 1:
        return [[pts[0][0], pts[0][1]]] if pts else []

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0.0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0.0:
            upper.pop()
        upper.append(p)
    hull = lower[:-1] + upper[:-1]
    if not hull:
        hull = [pts[0]]
    closed = [[float(p[0]), float(p[1])] for p in hull]
    closed.append([closed[0][0], closed[0][1]])
    return closed


# ---------------------------------------------------------------------------
# STL
# ---------------------------------------------------------------------------
def _import_trimesh() -> Any:
    try:
        import trimesh  # type: ignore
    except Exception as exc:  # pragma: no cover - depende do ambiente
        raise CadMissingDependencyError(
            "leitura de STL requer as dependências obrigatórias 'trimesh' e 'numpy' "
            f"(instale com: uv sync). Detalhe: {exc}"
        ) from exc
    return trimesh


def _inspect_stl(path: Path, unit: str) -> CadInspection:
    trimesh = _import_trimesh()
    try:
        mesh = trimesh.load(str(path), file_type="stl", force="mesh", process=True)
    except Exception as exc:
        raise CadLoadError(f"não foi possível ler o arquivo STL '{path}': {exc}") from exc
    if mesh is None or not hasattr(mesh, "faces") or len(mesh.faces) == 0:
        raise CadMeshError(f"STL '{path.name}' não contém faces triangulares válidas")
    if not bool(mesh.is_watertight):
        raise CadMeshError(
            f"malha STL '{path.name}' não é fechada (watertight): há furos ou arestas abertas. "
            "O volume NÃO foi calculado; feche a malha no CAD antes de importar."
        )
    if not bool(mesh.is_winding_consistent):
        raise CadMeshError(
            f"malha STL '{path.name}' tem orientação/normais inconsistentes (faces invertidas). "
            "O volume NÃO foi calculado; corrija as normais no CAD antes de importar."
        )
    raw_volume = float(mesh.volume)
    if not math.isfinite(raw_volume) or raw_volume <= 0.0:
        raise CadMeshError(
            f"malha STL '{path.name}' resultou em volume não positivo ({raw_volume:g}): "
            "as normais provavelmente estão invertidas para dentro. "
            "O volume NÃO foi calculado; corrija a orientação no CAD."
        )
    raw_area = float(mesh.area)
    if not math.isfinite(raw_area) or raw_area <= 0.0:
        raise CadMeshError(f"malha STL '{path.name}' tem área superficial inválida ({raw_area:g})")

    bounds = mesh.bounds
    bmin_raw = tuple(float(v) for v in bounds[0])
    bmax_raw = tuple(float(v) for v in bounds[1])
    factor = UNIT_TO_MM[unit]
    bmin = _scale_tuple(bmin_raw, factor)
    bmax = _scale_tuple(bmax_raw, factor)
    volume_mm3 = raw_volume * (factor ** 3)
    area_mm2 = raw_area * (factor ** 2)
    body = CadBodyInfo(
        index=0,
        name=path.stem,
        volume_mm3=volume_mm3,
        area_mm2=area_mm2,
        bbox_min_mm=bmin,
        bbox_max_mm=bmax,
    )
    preview = _preview_from_points(
        mesh.vertices,
        factor,
        label=f"STL — {len(mesh.faces)} faces (projeção 2D)",
        bbox_min=bmin,
        bbox_max=bmax,
    )
    bbox = tuple(max(0.0, bmax[i] - bmin[i]) for i in range(3))
    notes = [
        f"malha STL fechada (watertight): {len(mesh.faces)} faces, "
        f"{len(mesh.vertices)} vértices",
    ]
    return CadInspection(
        source_type="stl",
        source_path=str(path),
        hash_sha256=file_sha256(path),
        unit=unit,
        is_2d=False,
        bbox_mm=bbox,  # type: ignore[arg-type]
        bodies=[body],
        preview=preview,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Relevo 2D: análise de contornos (par-ímpar, furos internos)
# ---------------------------------------------------------------------------
def _clean_loop(points: list[tuple[float, float]], tol: float = 1e-9) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for p in points:
        x, y = float(p[0]), float(p[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        if not out or math.hypot(x - out[-1][0], y - out[-1][1]) > tol:
            out.append((x, y))
    if len(out) >= 2 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= tol:
        out.pop()
    return out


def _polygon_signed_area(loop: list[tuple[float, float]]) -> float:
    total = 0.0
    n = len(loop)
    for i in range(n):
        x1, y1 = loop[i]
        x2, y2 = loop[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return total / 2.0


def _polygon_perimeter(loop: list[tuple[float, float]]) -> float:
    total = 0.0
    n = len(loop)
    for i in range(n):
        x1, y1 = loop[i]
        x2, y2 = loop[(i + 1) % n]
        total += math.hypot(x2 - x1, y2 - y1)
    return total


def _point_in_polygon(point: tuple[float, float], loop: list[tuple[float, float]]) -> bool:
    x, y = point
    inside = False
    n = len(loop)
    j = n - 1
    for i in range(n):
        xi, yi = loop[i]
        xj, yj = loop[j]
        if (yi > y) != (yj > y):
            x_cross = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def _interior_point(loop: list[tuple[float, float]]) -> tuple[float, float]:
    """Ponto seguro dentro do contorno, próximo à borda (evita centros de furos).

    Usar um ponto colado à aresta interna garante que o teste de contenção
    (par-ímpar) não confunda um contorno externo com um furo concêntrico que
    cobre o centroide.
    """
    n = len(loop)
    cx = sum(p[0] for p in loop) / n
    cy = sum(p[1] for p in loop) / n
    signed = _polygon_signed_area(loop)
    sign = 1.0 if signed >= 0.0 else -1.0
    xs = [p[0] for p in loop]
    ys = [p[1] for p in loop]
    scale = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    # Tenta arestas em ordem; escolhe a maior aresta para dar mais folga numérica.
    edges = []
    for i in range(n):
        x1, y1 = loop[i]
        x2, y2 = loop[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length > 0.0:
            edges.append((length, x1, y1, dx, dy))
    edges.sort(key=lambda item: item[0], reverse=True)
    for eps_rel in (1e-6, 1e-5, 1e-4, 1e-3):
        eps = scale * eps_rel
        for length, x1, y1, dx, dy in edges:
            nx = -dy / length * sign
            ny = dx / length * sign
            candidate = ((x1 + dx / 2.0) + nx * eps, (y1 + dy / 2.0) + ny * eps)
            if _point_in_polygon(candidate, loop):
                return candidate
    if _point_in_polygon((cx, cy), loop):
        return (cx, cy)
    return (cx, cy)


def _analyze_loops(
    raw_loops: list[list[tuple[float, float]]],
) -> tuple[list[list[tuple[float, float]]], float, float, tuple[float, float, float, float]]:
    loops: list[list[tuple[float, float]]] = []
    for raw in raw_loops:
        loop = _clean_loop(raw)
        if len(loop) >= 3 and abs(_polygon_signed_area(loop)) > 1e-9:
            loops.append(loop)
    if not loops:
        raise CadLoadError(
            "arquivo 2D não contém contornos fechados válidos (polígonos/círculos/elipses fechados)"
        )
    interior_pts = [_interior_point(loop) for loop in loops]
    depths: list[int] = []
    for i, loop in enumerate(loops):
        pt = interior_pts[i]
        depth = 0
        for j, other in enumerate(loops):
            if i == j:
                continue
            # Ignora contornos idênticos (não devem contar como furo).
            if len(other) == len(loop) and _same_loop(loop, other):
                continue
            if _point_in_polygon(pt, other):
                depth += 1
        depths.append(depth)
    net_area = 0.0
    for loop, depth in zip(loops, depths):
        area = abs(_polygon_signed_area(loop))
        net_area += area if depth % 2 == 0 else -area
    if not math.isfinite(net_area) or net_area <= 0.0:
        raise CadLoadError(
            "área líquida do perfil 2D resultou nula ou negativa; verifique contornos sobrepostos/invertidos"
        )
    perimeter = sum(_polygon_perimeter(loop) for loop in loops)
    outer = [loop for loop, depth in zip(loops, depths) if depth % 2 == 0] or loops
    xs = [p[0] for loop in outer for p in loop]
    ys = [p[1] for loop in outer for p in loop]
    bbox2 = (min(xs), min(ys), max(xs), max(ys))
    return loops, net_area, perimeter, bbox2


def _same_loop(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> bool:
    for i in range(len(a)):
        if all(abs(a[(i + k) % len(a)][0] - b[k][0]) < 1e-9 and abs(a[(i + k) % len(a)][1] - b[k][1]) < 1e-9 for k in range(len(a))):
            return True
    return False


def _loops_to_preview(
    loops: list[list[tuple[float, float]]],
    bbox2: tuple[float, float, float, float],
    label: str,
) -> CadPreview:
    return CadPreview(loops=loops, bbox_2d=bbox2, label=label)


# ---------------------------------------------------------------------------
# DXF
# ---------------------------------------------------------------------------
def _import_ezdxf() -> Any:
    try:
        import ezdxf  # type: ignore
    except Exception as exc:  # pragma: no cover - depende do ambiente
        raise CadMissingDependencyError(
            "leitura de DXF requer a dependência obrigatória 'ezdxf' "
            f"(instale com: uv sync). Detalhe: {exc}"
        ) from exc
    return ezdxf


def _sample_circle(cx: float, cy: float, r: float, n: int = 96) -> list[tuple[float, float]]:
    return [
        (cx + r * math.cos(2.0 * math.pi * k / n), cy + r * math.sin(2.0 * math.pi * k / n))
        for k in range(n)
    ]


def _sample_ellipse(
    cx: float,
    cy: float,
    mx: float,
    my: float,
    ratio: float,
    start: float = 0.0,
    end: float = 2.0 * math.pi,
    n: int = 96,
) -> list[tuple[float, float]]:
    # major_axis (mx, my); eixo menor = ratio * perpendicular.
    px, py = -my * ratio, mx * ratio
    return [
        (
            cx + mx * math.cos(start + (end - start) * k / n) + px * math.sin(start + (end - start) * k / n),
            cy + my * math.cos(start + (end - start) * k / n) + py * math.sin(start + (end - start) * k / n),
        )
        for k in range(n)
    ]


def _chain_segments_to_loops(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    tol: float = 1e-3,
) -> list[list[tuple[float, float]]]:
    remaining = list(segments)
    loops: list[list[tuple[float, float]]] = []
    guard = 0
    while remaining and guard < 2000:
        guard += 1
        start, nxt = remaining.pop(0)
        chain = [start, nxt]
        while math.hypot(chain[-1][0] - chain[0][0], chain[-1][1] - chain[0][1]) > tol:
            found = -1
            append_pt: tuple[float, float] | None = None
            for idx, (a, b) in enumerate(remaining):
                if math.hypot(a[0] - chain[-1][0], a[1] - chain[-1][1]) <= tol:
                    found = idx
                    append_pt = b
                    break
                if math.hypot(b[0] - chain[-1][0], b[1] - chain[-1][1]) <= tol:
                    found = idx
                    append_pt = a
                    break
            if found < 0 or append_pt is None:
                break
            remaining.pop(found)
            chain.append(append_pt)
            if len(chain) > 100000:
                break
        if len(chain) >= 4 and math.hypot(chain[-1][0] - chain[0][0], chain[-1][1] - chain[0][1]) <= tol:
            loops.append(chain[:-1])
    return loops


def _extract_dxf_loops(doc: Any) -> list[list[tuple[float, float]]]:
    loops: list[list[tuple[float, float]]] = []
    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []

    def collect(entities: Any, depth: int = 0) -> None:
        if depth > 8:
            return
        for e in entities:
            try:
                etype = e.dxftype()
                if etype == "LWPOLYLINE":
                    pts = [(float(x), float(y)) for x, y in e.get_points("xy")]
                    closed = bool(getattr(e, "closed", False))
                    if not closed and len(pts) >= 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-6:
                        closed = True
                    if closed:
                        loops.append(pts)
                elif etype == "POLYLINE":
                    pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in e.vertices]
                    closed = bool(getattr(e, "is_closed", False))
                    if not closed and len(pts) >= 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-6:
                        closed = True
                    if closed:
                        loops.append(pts)
                elif etype == "CIRCLE":
                    c = e.dxf.center
                    loops.append(_sample_circle(float(c.x), float(c.y), float(e.dxf.radius)))
                elif etype == "ELLIPSE":
                    c = e.dxf.center
                    major = e.dxf.major_axis
                    ratio = float(getattr(e.dxf, "ratio", 1.0))
                    start = float(getattr(e.dxf, "start_param", 0.0))
                    end = float(getattr(e.dxf, "end_param", 2.0 * math.pi))
                    if abs(abs(end - start) - 2.0 * math.pi) <= 1e-6:
                        loops.append(
                            _sample_ellipse(float(c.x), float(c.y), float(major.x), float(major.y), ratio)
                        )
                elif etype == "SPLINE":
                    pts: list[tuple[float, float]] = []
                    try:
                        pts = [(float(p.x), float(p.y)) for p in e.flattening(0.5)]
                    except Exception:
                        pts = [(float(p[0]), float(p[1])) for p in e.control_points]
                    closed = bool(getattr(e, "closed", False)) or (
                        len(pts) >= 3
                        and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-6
                    )
                    if closed and len(pts) >= 3:
                        loops.append(pts)
                elif etype == "INSERT":
                    collect(e.virtual_entities(), depth + 1)
                elif etype == "LINE":
                    a = e.dxf.start
                    b = e.dxf.end
                    segments.append(((float(a.x), float(a.y)), (float(b.x), float(b.y))))
                elif etype == "ARC":
                    c = e.dxf.center
                    r = float(e.dxf.radius)
                    a0 = math.radians(float(e.dxf.start_angle))
                    a1 = math.radians(float(e.dxf.end_angle))
                    if a1 <= a0:
                        a1 += 2.0 * math.pi
                    n = max(8, int(abs(a1 - a0) / (math.pi / 32)) + 1)
                    pts = [
                        (float(c.x) + r * math.cos(a0 + (a1 - a0) * k / n), float(c.y) + r * math.sin(a0 + (a1 - a0) * k / n))
                        for k in range(n + 1)
                    ]
                    for k in range(n):
                        segments.append((pts[k], pts[k + 1]))
            except Exception:
                continue

    collect(doc.modelspace())
    if segments and len(segments) <= 5000:
        loops.extend(_chain_segments_to_loops(segments))
    return loops


def _inspect_dxf(path: Path, unit: str) -> CadInspection:
    ezdxf = _import_ezdxf()
    try:
        doc = ezdxf.readfile(str(path))
    except Exception as exc:
        raise CadLoadError(f"não foi possível ler o DXF '{path}': {exc}") from exc
    raw_loops = _extract_dxf_loops(doc)
    factor = UNIT_TO_MM[unit]
    scaled_loops = [[(x * factor, y * factor) for x, y in loop] for loop in raw_loops]
    loops, net_area, perimeter, bbox2 = _analyze_loops(scaled_loops)
    bbox = (
        max(0.0, bbox2[2] - bbox2[0]),
        max(0.0, bbox2[3] - bbox2[1]),
        0.0,
    )
    notes = [f"DXF: {len(loops)} contorno(s) fechado(s); área líquida = externo − ilhas internas"]
    insunits = None
    try:
        insunits = int(doc.header.get("$INSUNITS", 0) or 0)
    except Exception:
        insunits = None
    if insunits:
        unit_names = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}
        header_unit = unit_names.get(insunits)
        if header_unit and header_unit in CAD_UNITS and header_unit != unit:
            notes.append(
                f"aviso: cabeçalho DXF indica unidade {header_unit}, mas a unidade explícita "
                f"selecionada foi {unit}; coordenadas foram escaladas por {unit}"
            )
    preview = _loops_to_preview(loops, bbox2, label=f"DXF — {len(loops)} contorno(s)")
    return CadInspection(
        source_type="dxf",
        source_path=str(path),
        hash_sha256=file_sha256(path),
        unit=unit,
        is_2d=True,
        bbox_mm=bbox,
        area_2d_mm2=net_area,
        perimeter_2d_mm=perimeter,
        bodies=[],
        preview=preview,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# SVG (parser XML nativo, sem dependências extras)
# ---------------------------------------------------------------------------
_SVG_NUM_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")
_SVG_PATH_TOKEN_RE = re.compile(
    r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?"
)
_SVG_TRANSFORM_RE = re.compile(r"([a-zA-Z]+)\s*\(([^)]*)\)")
_SVG_SKIP_TAGS = {"defs", "clipPath", "mask", "symbol", "metadata", "title", "desc", "style", "script"}


def _svg_float(text: Any, default: float = 0.0) -> float:
    if text is None:
        return default
    match = _SVG_NUM_RE.search(str(text))
    if not match:
        return default
    try:
        value = float(match.group(0))
    except ValueError:
        return default
    return value if math.isfinite(value) else default


def _mat_identity() -> tuple[float, float, float, float, float, float]:
    return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mat_mul(
    m1: tuple[float, float, float, float, float, float],
    m2: tuple[float, float, float, float, float, float],
) -> tuple[float, float, float, float, float, float]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _mat_apply(
    m: tuple[float, float, float, float, float, float], p: tuple[float, float]
) -> tuple[float, float]:
    a, b, c, d, e, f = m
    x, y = p
    return (a * x + c * y + e, b * x + d * y + f)


def _parse_svg_transform(text: str | None) -> tuple[float, float, float, float, float, float]:
    matrix = _mat_identity()
    if not text:
        return matrix
    for name, args_text in _SVG_TRANSFORM_RE.findall(text):
        nums = [float(v) for v in _SVG_NUM_RE.findall(args_text)]
        name = name.lower()
        op = _mat_identity()
        try:
            if name == "translate" and nums:
                tx = nums[0]
                ty = nums[1] if len(nums) > 1 else 0.0
                op = (1.0, 0.0, 0.0, 1.0, tx, ty)
            elif name == "scale" and nums:
                sx = nums[0]
                sy = nums[1] if len(nums) > 1 else sx
                op = (sx, 0.0, 0.0, sy, 0.0, 0.0)
            elif name == "rotate" and nums:
                ang = math.radians(nums[0])
                ca, sa = math.cos(ang), math.sin(ang)
                rot = (ca, sa, -sa, ca, 0.0, 0.0)
                if len(nums) >= 3:
                    cx, cy = nums[1], nums[2]
                    op = _mat_mul(
                        _mat_mul((1.0, 0.0, 0.0, 1.0, cx, cy), rot),
                        (1.0, 0.0, 0.0, 1.0, -cx, -cy),
                    )
                else:
                    op = rot
            elif name == "matrix" and len(nums) >= 6:
                op = (nums[0], nums[1], nums[2], nums[3], nums[4], nums[5])
            elif name == "skewx" and nums:
                op = (1.0, 0.0, math.tan(math.radians(nums[0])), 1.0, 0.0, 0.0)
            elif name == "skewy" and nums:
                op = (1.0, math.tan(math.radians(nums[0])), 0.0, 1.0, 0.0, 0.0)
        except Exception:
            continue
        matrix = _mat_mul(matrix, op)
    return matrix


def _svg_arc_points(
    p0: tuple[float, float],
    rx: float,
    ry: float,
    phi_deg: float,
    large_arc: bool,
    sweep: bool,
    p1: tuple[float, float],
) -> list[tuple[float, float]]:
    if rx == 0.0 or ry == 0.0:
        return [p1]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(phi_deg)
    cos_phi, sin_phi = math.cos(phi), math.sin(phi)
    dx = (p0[0] - p1[0]) / 2.0
    dy = (p0[1] - p1[1]) / 2.0
    x1p = cos_phi * dx + sin_phi * dy
    y1p = -sin_phi * dx + cos_phi * dy
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        scale = math.sqrt(lam)
        rx *= scale
        ry *= scale
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    coef = math.sqrt(max(0.0, num / den)) if den > 0.0 else 0.0
    if bool(large_arc) == bool(sweep):
        coef = -coef
    cxp = coef * (rx * y1p / ry)
    cyp = coef * (-ry * x1p / rx)
    cx = cos_phi * cxp - sin_phi * cyp + (p0[0] + p1[0]) / 2.0
    cy = sin_phi * cxp + cos_phi * cyp + (p0[1] + p1[1]) / 2.0

    def angle(ux: float, uy: float, vx: float, vy: float) -> float:
        dot = ux * vx + uy * vy
        cross = ux * vy - uy * vx
        return math.atan2(cross, dot)

    ux = (x1p - cxp) / rx
    uy = (y1p - cyp) / ry
    vx = (-x1p - cxp) / rx
    vy = (-y1p - cyp) / ry
    start_ang = angle(1.0, 0.0, ux, uy)
    delta = angle(ux, uy, vx, vy)
    if not sweep and delta > 0.0:
        delta -= 2.0 * math.pi
    elif sweep and delta < 0.0:
        delta += 2.0 * math.pi
    steps = max(4, min(128, int(abs(delta) / (math.pi / 24.0)) + 1))
    out: list[tuple[float, float]] = []
    for k in range(1, steps + 1):
        t = start_ang + delta * k / steps
        x = cos_phi * rx * math.cos(t) - sin_phi * ry * math.sin(t) + cx
        y = sin_phi * rx * math.cos(t) + cos_phi * ry * math.sin(t) + cy
        out.append((x, y))
    return out


def _cubic_points(
    p0: tuple[float, float],
    c1: tuple[float, float],
    c2: tuple[float, float],
    p1: tuple[float, float],
    steps: int = 24,
) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for k in range(1, steps + 1):
        t = k / steps
        mt = 1.0 - t
        x = mt ** 3 * p0[0] + 3 * mt ** 2 * t * c1[0] + 3 * mt * t ** 2 * c2[0] + t ** 3 * p1[0]
        y = mt ** 3 * p0[1] + 3 * mt ** 2 * t * c1[1] + 3 * mt * t ** 2 * c2[1] + t ** 3 * p1[1]
        out.append((x, y))
    return out


def _quad_points(
    p0: tuple[float, float],
    c: tuple[float, float],
    p1: tuple[float, float],
    steps: int = 20,
) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for k in range(1, steps + 1):
        t = k / steps
        mt = 1.0 - t
        x = mt * mt * p0[0] + 2.0 * mt * t * c[0] + t * t * p1[0]
        y = mt * mt * p0[1] + 2.0 * mt * t * c[1] + t * t * p1[1]
        out.append((x, y))
    return out


def _parse_svg_path(d: str) -> list[list[tuple[float, float]]]:
    tokens = _SVG_PATH_TOKEN_RE.findall(d or "")
    if not tokens:
        return []
    loops: list[list[tuple[float, float]]] = []
    i = 0
    cmd: str | None = None
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    prev_cmd: str | None = None
    prev_ctrl: tuple[float, float] | None = None
    sub_pts: list[tuple[float, float]] = []
    closed = False

    def is_command(tok: str) -> bool:
        return len(tok) == 1 and tok.isalpha()

    def flush() -> None:
        nonlocal sub_pts, closed
        if len(sub_pts) >= 3:
            pts = _clean_loop(sub_pts)
            if len(pts) >= 3 and (closed or math.hypot(sub_pts[0][0] - sub_pts[-1][0], sub_pts[0][1] - sub_pts[-1][1]) <= 1e-6):
                loops.append(pts)
        sub_pts = []
        closed = False

    def take(n: int) -> list[float] | None:
        nonlocal i
        if i + n > len(tokens):
            return None
        vals: list[float] = []
        for tok in tokens[i : i + n]:
            if is_command(tok):
                return None
            try:
                vals.append(float(tok))
            except ValueError:
                return None
        i += n
        return vals

    def ensure_subpath() -> None:
        nonlocal sub_pts, start, closed
        if not sub_pts:
            sub_pts = [cur]
            start = cur
            closed = False

    while i < len(tokens):
        if is_command(tokens[i]):
            cmd = tokens[i]
            i += 1
            if cmd in "Zz":
                if sub_pts:
                    if math.hypot(sub_pts[-1][0] - sub_pts[0][0], sub_pts[-1][1] - sub_pts[0][1]) > 1e-9:
                        sub_pts.append(sub_pts[0])
                    closed = True
                flush()
                cur = start
                prev_cmd = cmd
                prev_ctrl = None
                continue
        if cmd is None:
            break
        if cmd in "Mm":
            vals = take(2)
            if vals is None:
                break
            flush()
            if cmd == "M":
                cur = (vals[0], vals[1])
            else:
                cur = (cur[0] + vals[0], cur[1] + vals[1])
            start = cur
            sub_pts = [cur]
            closed = False
            prev_cmd = "M" if cmd == "M" else "m"
            prev_ctrl = None
            # Pares adicionais após M/m são tratados como L/l.
            cmd = "L" if cmd == "M" else "l"
        elif cmd in "Ll":
            vals = take(2)
            if vals is None:
                break
            ensure_subpath()
            if cmd == "L":
                cur = (vals[0], vals[1])
            else:
                cur = (cur[0] + vals[0], cur[1] + vals[1])
            sub_pts.append(cur)
            prev_cmd, prev_ctrl = cmd, None
        elif cmd in "Hh":
            vals = take(1)
            if vals is None:
                break
            ensure_subpath()
            cur = (vals[0] if cmd == "H" else cur[0] + vals[0], cur[1])
            sub_pts.append(cur)
            prev_cmd, prev_ctrl = cmd, None
        elif cmd in "Vv":
            vals = take(1)
            if vals is None:
                break
            ensure_subpath()
            cur = (cur[0], vals[0] if cmd == "V" else cur[1] + vals[0])
            sub_pts.append(cur)
            prev_cmd, prev_ctrl = cmd, None
        elif cmd in "CcSsQqTt":
            if cmd in "CcSs":
                n_vals = 6 if cmd in "Cc" else 4
                vals = take(n_vals)
                if vals is None:
                    break
                ensure_subpath()
                rel = cmd.islower()
                if cmd in "Cc":
                    c1 = (vals[0] + (cur[0] if rel else 0.0), vals[1] + (cur[1] if rel else 0.0))
                    c2 = (vals[2] + (cur[0] if rel else 0.0), vals[3] + (cur[1] if rel else 0.0))
                    end = (vals[4] + (cur[0] if rel else 0.0), vals[5] + (cur[1] if rel else 0.0))
                else:
                    if prev_ctrl is not None and prev_cmd is not None and prev_cmd.upper() in ("C", "S"):
                        c1 = (2.0 * cur[0] - prev_ctrl[0], 2.0 * cur[1] - prev_ctrl[1])
                    else:
                        c1 = cur
                    c2 = (vals[0] + (cur[0] if rel else 0.0), vals[1] + (cur[1] if rel else 0.0))
                    end = (vals[2] + (cur[0] if rel else 0.0), vals[3] + (cur[1] if rel else 0.0))
                sub_pts.extend(_cubic_points(cur, c1, c2, end))
                cur = end
                prev_ctrl = c2
                prev_cmd = cmd
            else:
                n_vals = 4 if cmd in "Qq" else 2
                vals = take(n_vals)
                if vals is None:
                    break
                ensure_subpath()
                rel = cmd.islower()
                if cmd in "Qq":
                    ctrl = (vals[0] + (cur[0] if rel else 0.0), vals[1] + (cur[1] if rel else 0.0))
                    end = (vals[2] + (cur[0] if rel else 0.0), vals[3] + (cur[1] if rel else 0.0))
                else:
                    if prev_ctrl is not None and prev_cmd is not None and prev_cmd.upper() in ("Q", "T"):
                        ctrl = (2.0 * cur[0] - prev_ctrl[0], 2.0 * cur[1] - prev_ctrl[1])
                    else:
                        ctrl = cur
                    end = (vals[0] + (cur[0] if rel else 0.0), vals[1] + (cur[1] if rel else 0.0))
                sub_pts.extend(_quad_points(cur, ctrl, end))
                cur = end
                prev_ctrl = ctrl
                prev_cmd = cmd
        elif cmd in "Aa":
            vals = take(7)
            if vals is None:
                break
            ensure_subpath()
            rel = cmd == "a"
            end = (vals[5] + (cur[0] if rel else 0.0), vals[6] + (cur[1] if rel else 0.0))
            sub_pts.extend(
                _svg_arc_points(
                    cur, vals[0], vals[1], vals[2], vals[3] != 0.0, vals[4] != 0.0, end
                )
            )
            cur = end
            prev_cmd, prev_ctrl = cmd, None
        else:
            # Comando desconhecido: avança para evitar loop infinito.
            i += 1
    flush()
    return loops


def _svg_points_attr(text: str | None) -> list[tuple[float, float]]:
    nums = [float(v) for v in _SVG_NUM_RE.findall(text or "")]
    return [(nums[k], nums[k + 1]) for k in range(0, len(nums) - 1, 2)]


def _extract_svg_loops(root: ET.Element) -> list[list[tuple[float, float]]]:
    loops: list[list[tuple[float, float]]] = []

    def walk(elem: ET.Element, parent_matrix: tuple[float, float, float, float, float, float]) -> None:
        tag = elem.tag.split("}", 1)[-1]
        if tag in _SVG_SKIP_TAGS:
            return
        style = (elem.attrib.get("style") or "").replace(" ", "").lower()
        if elem.attrib.get("display", "").lower() == "none" or elem.attrib.get("visibility", "").lower() == "hidden":
            return
        if "display:none" in style or "visibility:hidden" in style:
            return
        matrix = _mat_mul(parent_matrix, _parse_svg_transform(elem.attrib.get("transform")))
        raw_loops: list[list[tuple[float, float]]] = []
        try:
            if tag == "circle":
                cx = _svg_float(elem.attrib.get("cx"))
                cy = _svg_float(elem.attrib.get("cy"))
                r = _svg_float(elem.attrib.get("r"))
                if r > 0.0:
                    raw_loops.append(_sample_circle(cx, cy, r))
            elif tag == "ellipse":
                cx = _svg_float(elem.attrib.get("cx"))
                cy = _svg_float(elem.attrib.get("cy"))
                rx = _svg_float(elem.attrib.get("rx"))
                ry = _svg_float(elem.attrib.get("ry"))
                if rx > 0.0 and ry > 0.0:
                    raw_loops.append(
                        [(cx + rx * math.cos(2 * math.pi * k / 96), cy + ry * math.sin(2 * math.pi * k / 96)) for k in range(96)]
                    )
            elif tag == "rect":
                x = _svg_float(elem.attrib.get("x"))
                y = _svg_float(elem.attrib.get("y"))
                w = _svg_float(elem.attrib.get("width"))
                h = _svg_float(elem.attrib.get("height"))
                if w > 0.0 and h > 0.0:
                    raw_loops.append([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])
            elif tag == "polygon":
                pts = _svg_points_attr(elem.attrib.get("points"))
                if len(pts) >= 3:
                    raw_loops.append(pts)
            elif tag == "polyline":
                pts = _svg_points_attr(elem.attrib.get("points"))
                if len(pts) >= 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-6:
                    raw_loops.append(pts)
            elif tag == "path":
                raw_loops.extend(_parse_svg_path(elem.attrib.get("d", "")))
        except Exception:
            raw_loops = []
        for loop in raw_loops:
            transformed = [_mat_apply(matrix, p) for p in loop]
            if len(transformed) >= 3:
                loops.append(transformed)
        for child in list(elem):
            walk(child, matrix)

    walk(root, _mat_identity())
    return loops


def _inspect_svg(path: Path, unit: str) -> CadInspection:
    try:
        tree = ET.parse(str(path))
    except Exception as exc:
        raise CadLoadError(f"não foi possível ler o SVG '{path}': {exc}") from exc
    raw_loops = _extract_svg_loops(tree.getroot())
    factor = UNIT_TO_MM[unit]
    scaled_loops = [[(x * factor, y * factor) for x, y in loop] for loop in raw_loops]
    loops, net_area, perimeter, bbox2 = _analyze_loops(scaled_loops)
    bbox = (
        max(0.0, bbox2[2] - bbox2[0]),
        max(0.0, bbox2[3] - bbox2[1]),
        0.0,
    )
    notes = [
        f"SVG: {len(loops)} contorno(s) fechado(s); área líquida = externo − ilhas internas; "
        f"escala explícita {unit}"
    ]
    preview = _loops_to_preview(loops, bbox2, label=f"SVG — {len(loops)} contorno(s)")
    return CadInspection(
        source_type="svg",
        source_path=str(path),
        hash_sha256=file_sha256(path),
        unit=unit,
        is_2d=True,
        bbox_mm=bbox,
        area_2d_mm2=net_area,
        perimeter_2d_mm=perimeter,
        bodies=[],
        preview=preview,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# STEP (opcional: cadquery ou OCP/pythonocc-core)
# ---------------------------------------------------------------------------
def _get_cadquery() -> Any:
    import cadquery as cq  # type: ignore

    return cq


def _get_ocp_step_reader() -> Any:
    from OCP.STEPControl import STEPControl_Reader  # type: ignore

    return STEPControl_Reader


def step_backend_status() -> tuple[bool, str]:
    """Informa se há backend STEP instalado e qual será usado."""
    try:
        _get_cadquery()
        return True, "cadquery"
    except Exception:
        pass
    try:
        _get_ocp_step_reader()
        return True, "OCP/pythonocc-core"
    except Exception:
        pass
    return False, "ausente (instale o extra opcional 'step': uv sync --extra step)"


def _step_solids_cadquery(cq: Any, path: Path, factor: float) -> list[CadBodyInfo]:
    from cadquery import importers  # type: ignore

    imported = importers.importStep(str(path))
    shape = imported.val() if hasattr(imported, "val") else imported
    solids = list(shape.Solids()) if hasattr(shape, "Solids") else []
    if not solids and hasattr(shape, "Volume"):
        solids = [shape]
    if not solids:
        raise CadLoadError("arquivo STEP não contém sólidos")
    bodies: list[CadBodyInfo] = []
    for i, solid in enumerate(solids):
        vol = float(solid.Volume()) * (factor ** 3)
        area = float(solid.Area()) * (factor ** 2)
        bb = solid.BoundingBox()
        bmin = (float(bb.xmin) * factor, float(bb.ymin) * factor, float(bb.zmin) * factor)
        bmax = (float(bb.xmax) * factor, float(bb.ymax) * factor, float(bb.zmax) * factor)
        if not (_finite_positive(vol) and _finite_positive(area)):
            continue
        bodies.append(
            CadBodyInfo(
                index=len(bodies),
                name=f"Corpo {len(bodies) + 1}",
                volume_mm3=vol,
                area_mm2=area,
                bbox_min_mm=bmin,
                bbox_max_mm=bmax,
            )
        )
    if not bodies:
        raise CadLoadError("arquivo STEP não contém sólidos com volume/área positivos")
    return bodies


def _step_solids_ocp(reader_cls: Any, path: Path, factor: float) -> list[CadBodyInfo]:
    from OCP.IFSelect import IFSelect_RetDone  # type: ignore
    from OCP.TopExp import TopExp_Explorer  # type: ignore
    from OCP.TopAbs import TopAbs_SOLID  # type: ignore
    from OCP.TopoDS import TopoDS  # type: ignore
    from OCP.GProp import GProp_GProps  # type: ignore
    from OCP.BRepGProp import BRepGProp  # type: ignore
    from OCP.Bnd import Bnd_Box  # type: ignore
    from OCP.BRepBndLib import BRepBndLib  # type: ignore

    reader = reader_cls()
    status = reader.ReadFile(str(path))
    if status != IFSelect_RetDone:
        raise CadLoadError(f"STEPControl_Reader retornou status {status}")
    reader.TransferRoots()
    shape = reader.OneShape()
    exp = TopExp_Explorer(shape, TopAbs_SOLID)
    solids = []
    while exp.More():
        try:
            solids.append(TopoDS.Solid_s(exp.Current()))
        except Exception:
            solids.append(exp.Current())
        exp.Next()
    if not solids:
        raise CadLoadError("arquivo STEP não contém sólidos")
    bodies: list[CadBodyInfo] = []
    for solid in solids:
        vprops = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid, vprops)
        vol = float(vprops.Mass()) * (factor ** 3)
        sprops = GProp_GProps()
        BRepGProp.SurfaceProperties_s(solid, sprops)
        area = float(sprops.Mass()) * (factor ** 2)
        box = Bnd_Box()
        BRepBndLib.Add_s(solid, box)
        try:
            xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
        except Exception:
            cmin = box.CornerMin()
            cmax = box.CornerMax()
            xmin, ymin, zmin = cmin.X(), cmin.Y(), cmin.Z()
            xmax, ymax, zmax = cmax.X(), cmax.Y(), cmax.Z()
        if not (_finite_positive(vol) and _finite_positive(area)):
            continue
        bodies.append(
            CadBodyInfo(
                index=len(bodies),
                name=f"Corpo {len(bodies) + 1}",
                volume_mm3=vol,
                area_mm2=area,
                bbox_min_mm=(float(xmin) * factor, float(ymin) * factor, float(zmin) * factor),
                bbox_max_mm=(float(xmax) * factor, float(ymax) * factor, float(zmax) * factor),
            )
        )
    if not bodies:
        raise CadLoadError("arquivo STEP não contém sólidos com volume/área positivos")
    return bodies


def _load_step_bodies(path: Path, factor: float) -> tuple[list[CadBodyInfo], list[str]]:
    attempts: list[tuple[str, Callable[[], list[CadBodyInfo]]]] = []
    import_errors: list[str] = []
    try:
        cq = _get_cadquery()
        attempts.append(("cadquery", lambda: _step_solids_cadquery(cq, path, factor)))
    except Exception as exc:
        import_errors.append(f"cadquery: {exc}")
    try:
        reader_cls = _get_ocp_step_reader()
        attempts.append(("OCP/pythonocc-core", lambda: _step_solids_ocp(reader_cls, path, factor)))
    except Exception as exc:
        import_errors.append(f"OCP/pythonocc-core: {exc}")
    if not attempts:
        raise CadMissingDependencyError(
            "leitura de STEP requer a dependência opcional 'cadquery' (extra 'step') ou "
            "'OCP/pythonocc-core'. O restante do aplicativo continua funcionando com STL/DXF/SVG. "
            "Instale com: uv sync --extra step  (ou pip install 'forno-rampa-patamar[step]'). "
            "Detalhes: " + "; ".join(import_errors)
        )
    load_errors: list[str] = []
    for name, fn in attempts:
        try:
            bodies = fn()
            return bodies, [f"STEP lido via {name}"]
        except Exception as exc:
            load_errors.append(f"{name}: {exc}")
    raise CadLoadError(
        f"não foi possível ler o arquivo STEP '{path.name}': " + "; ".join(load_errors)
    )


def _inspect_step(path: Path, unit: str) -> CadInspection:
    factor = UNIT_TO_MM[unit]
    bodies, notes = _load_step_bodies(path, factor)
    bmin = tuple(min(b.bbox_min_mm[i] for b in bodies) for i in range(3))
    bmax = tuple(max(b.bbox_max_mm[i] for b in bodies) for i in range(3))
    bbox = tuple(max(0.0, bmax[i] - bmin[i]) for i in range(3))
    preview = _body_preview_rect(bmin, bmax, label=f"STEP — {len(bodies)} corpo(s) (bbox)")
    if len(bodies) > 1:
        notes.append("múltiplos corpos: selecione um corpo alvo ou some todos")
    return CadInspection(
        source_type="step",
        source_path=str(path),
        hash_sha256=file_sha256(path),
        unit=unit,
        is_2d=False,
        bbox_mm=bbox,  # type: ignore[arg-type]
        bodies=bodies,
        preview=preview,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------
def inspect_cad(path: str | Path, unit: str = "mm") -> CadInspection:
    """Inspeciona um arquivo CAD sem exigir extrusão (útil para DXF/SVG e STEP multi-corpo)."""
    file_path = Path(path)
    if not file_path.is_file():
        raise CadLoadError(f"arquivo CAD não encontrado: '{file_path}'")
    source_type = detect_source_type(file_path)
    _validate_unit(unit, source_type)
    if source_type == "stl":
        return _inspect_stl(file_path, unit)
    if source_type == "dxf":
        return _inspect_dxf(file_path, unit)
    if source_type == "svg":
        return _inspect_svg(file_path, unit)
    if source_type == "step":
        return _inspect_step(file_path, unit)
    raise CadLoadError(f"formato CAD não suportado: {source_type}")


def workpiece_from_inspection(
    inspection: CadInspection,
    *,
    extrusion_mm: float | None = None,
    body_index: int | None = None,
    densidade_kg_m3: float = DEFAULT_DENSITY_KG_M3,
    material_liga: str = "SAE_4140",
    fator_forma_secao: float = DEFAULT_SHAPE_FACTOR,
    secao_override_mm: float | None = None,
    gain_profile: str | None = None,
) -> CadLoadResult:
    """Constrói o ``WorkpieceSpec`` a partir de uma inspeção já carregada.

    Útil para a UI recalcular o volume ao mudar a extrusão, o corpo STEP ou o
    fator de forma sem reler o arquivo do disco.
    """
    notes = list(inspection.notes)
    source_type = inspection.source_type
    selected_body_index: int | None = None
    preview = inspection.preview
    if not _finite_positive(fator_forma_secao):
        raise CadLoadError("fator_forma_secao deve ser finito e > 0")
    if densidade_kg_m3 is not None and not _finite_positive(densidade_kg_m3):
        raise CadLoadError("densidade_kg_m3 deve ser finita e > 0")

    if inspection.is_2d:
        if extrusion_mm is None or not _finite_positive(extrusion_mm):
            raise CadLoadError(
                f"arquivo 2D ({source_type.upper()}) exige profundidade/comprimento de extrusão "
                "em mm (extrusao_mm > 0) antes de calcular o volume"
            )
        extrusion = float(extrusion_mm)
        area_2d = float(inspection.area_2d_mm2 or 0.0)
        perimeter = float(inspection.perimeter_2d_mm or 0.0)
        if not (_finite_positive(area_2d) and area_2d > 0.0):
            raise CadLoadError("área líquida do perfil 2D inválida")
        volume_mm3 = area_2d * extrusion
        area_mm2 = 2.0 * area_2d + perimeter * extrusion
        bw, bh, _ = inspection.bbox_mm
        bbox_mm = (bw, bh, extrusion)
        extrusao_mm: float | None = extrusion
        area_2d_mm2: float | None = area_2d
    else:
        bodies = inspection.bodies
        if not bodies:
            raise CadLoadError(f"arquivo {source_type.upper()} não contém corpos sólidos")
        if body_index is None:
            selected = bodies
        else:
            if not isinstance(body_index, int) or not (0 <= body_index < len(bodies)):
                raise CadLoadError(
                    f"corpo STEP inválido ({body_index!r}); há {len(bodies)} corpo(s) (índices 0..{len(bodies) - 1})"
                )
            selected = [bodies[body_index]]
            selected_body_index = body_index
            b = selected[0]
            preview = _body_preview_rect(
                b.bbox_min_mm, b.bbox_max_mm, label=f"STEP — corpo {body_index + 1} (bbox)"
            )
        volume_mm3 = sum(b.volume_mm3 for b in selected)
        area_mm2 = sum(b.area_mm2 for b in selected)
        bmin = tuple(min(b.bbox_min_mm[i] for b in selected) for i in range(3))
        bmax = tuple(max(b.bbox_max_mm[i] for b in selected) for i in range(3))
        bbox_mm = tuple(max(0.0, bmax[i] - bmin[i]) for i in range(3))
        if not preview.loops:
            preview = _body_preview_rect(
                bmin, bmax, label=f"{source_type.upper()} — {len(selected)} corpo(s) (bbox)"
            )
        extrusao_mm = None
        area_2d_mm2 = None
        if len(bodies) > 1:
            if selected_body_index is None:
                notes.append(f"{len(bodies)} corpos somados (volume e área totais)")
            else:
                notes.append(f"corpo {selected_body_index + 1} de {len(bodies)} selecionado")

    override = None
    if secao_override_mm is not None and _finite_positive(secao_override_mm):
        override = float(secao_override_mm)

    spec = WorkpieceSpec(
        material_liga=material_liga,
        geometria="custom",
        densidade_kg_m3=densidade_kg_m3,
        volume_mm3=volume_mm3,
        espessura_secao_mm=override,
        gain_profile=gain_profile,
        source_type=source_type,
        source_path=inspection.source_path,
        hash_sha256=inspection.hash_sha256,
        unidade_entrada=inspection.unit,
        extrusao_mm=extrusao_mm,
        area_2d_mm2=area_2d_mm2,
        area_superficial_cm2=area_mm2 / 100.0,
        bbox_mm=bbox_mm,  # type: ignore[arg-type]
        fator_forma_secao=float(fator_forma_secao),
    )
    spec.validated()
    return CadLoadResult(
        workpiece=spec,
        inspection=inspection,
        selected_body_index=selected_body_index,
        notes=notes,
        preview_override=preview if preview is not inspection.preview else None,
    )


def load_cad_workpiece(
    path: str | Path,
    *,
    unit: str = "mm",
    extrusion_mm: float | None = None,
    body_index: int | None = None,
    densidade_kg_m3: float = DEFAULT_DENSITY_KG_M3,
    material_liga: str = "SAE_4140",
    fator_forma_secao: float = DEFAULT_SHAPE_FACTOR,
    secao_override_mm: float | None = None,
    gain_profile: str | None = None,
) -> CadLoadResult:
    """Carrega um CAD e devolve ``WorkpieceSpec`` normalizado + preview.

    Para arquivos 2D (DXF/SVG), ``extrusion_mm`` é obrigatório e deve ser > 0.
    Para STEP com vários corpos, ``body_index=None`` soma todos; um índice
    0-based seleciona apenas aquele corpo.
    """
    file_path = Path(path)
    inspection = inspect_cad(file_path, unit=unit)
    return workpiece_from_inspection(
        inspection,
        extrusion_mm=extrusion_mm,
        body_index=body_index,
        densidade_kg_m3=densidade_kg_m3,
        material_liga=material_liga,
        fator_forma_secao=fator_forma_secao,
        secao_override_mm=secao_override_mm,
        gain_profile=gain_profile,
    )


def format_cad_preview_hint(unit: str) -> str:
    return f"Unidade de entrada: {UNIT_LABELS_PT.get(unit, unit)}"


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Carrega CAD (STL/STEP/DXF/SVG) e imprime métricas da peça")
    parser.add_argument("file", help="arquivo .stl/.step/.stp/.dxf/.svg")
    parser.add_argument("--unit", choices=CAD_UNITS, default="mm")
    parser.add_argument("--extrusion", type=float, default=None, help="extrusão em mm (obrigatória para DXF/SVG)")
    parser.add_argument("--body", type=int, default=None, help="índice 0-based do corpo STEP (padrão: somar todos)")
    parser.add_argument("--factor", type=float, default=DEFAULT_SHAPE_FACTOR)
    parser.add_argument("--density", type=float, default=DEFAULT_DENSITY_KG_M3)
    parser.add_argument("--alloy", default="SAE_4140")
    parser.add_argument("--json", action="store_true", help="imprime também o workpiece em JSON")
    args = parser.parse_args(argv)
    try:
        result = load_cad_workpiece(
            args.file,
            unit=args.unit,
            extrusion_mm=args.extrusion,
            body_index=args.body,
            densidade_kg_m3=args.density,
            material_liga=args.alloy,
            fator_forma_secao=args.factor,
        )
    except CadLoadError as exc:
        print(f"ERRO: {exc}")
        return 2
    print(result.summary_pt())
    if args.json:
        print(json.dumps(result.workpiece.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
