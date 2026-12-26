"""Catálogo aberto e versionado de ligas e processos (dados locais, sem rede).

O dataset fica em ``data/alloys_open/catalog.json`` (versionado no repositório)
e declara proveniência explícita por liga: ``source_name``, ``standard_ref``,
``license``, ``nominal_density_kg_m3``, ``typical_temp_range_c``, ``notes``,
``is_indicative`` e ``requires_user_validation``. Nenhum dado aqui é
certificado: o dataset inicial marca tudo como indicativo, exigindo validação do
usuário e das normas aplicáveis.

Os IDs/aliases preservam os nomes já usados pelos perfis e pela UI
(``AA_2024``, ``SAE_1020``, ``SAE_4140``, ``AISI_D2``, ``AISI_H13``,
``AISI_O1`` etc.), e :meth:`OpenCatalog.resolve_material` normaliza nomes
(maiúsculas, espaços e pontuação são ignorados).
"""

from __future__ import annotations

import json
import math
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

CATALOG_SCHEMA_VERSION = 1
SUPPORTED_CATALOG_SCHEMA_VERSIONS = (1,)
DEFAULT_CATALOG_VERSION = "2026.12-open.8"
DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "alloys_open"
DEFAULT_CATALOG_PATH = DATA_DIR / "catalog.json"
DEFAULT_SCHEMA_PATH = DATA_DIR / "schema.json"
DEFAULT_PROFILES_DIR = Path(__file__).resolve().parents[2] / "profiles"

MATERIAL_FAMILY_FERROUS = "ferrous"
MATERIAL_FAMILY_NONFERROUS = "nonferrous"
MATERIAL_FAMILY_NONMETAL = "nonmetal"
MATERIAL_FAMILIES: tuple[str, ...] = (
    MATERIAL_FAMILY_FERROUS,
    MATERIAL_FAMILY_NONFERROUS,
    MATERIAL_FAMILY_NONMETAL,
)
MATERIAL_FAMILY_ORDER: tuple[str, ...] = MATERIAL_FAMILIES
MATERIAL_FAMILY_LABELS_PT: dict[str, str] = {
    MATERIAL_FAMILY_FERROUS: "Ferrosos",
    MATERIAL_FAMILY_NONFERROUS: "Não ferrosos",
    MATERIAL_FAMILY_NONMETAL: "Outros / não metais",
}

REQUIRED_PROVENANCE_KEYS: tuple[str, ...] = (
    "source_name",
    "standard_ref",
    "license",
    "nominal_density_kg_m3",
    "typical_temp_range_c",
    "notes",
    "is_indicative",
)
REQUIRED_MATERIAL_KEYS: tuple[str, ...] = (
    "id",
    "canonical_name",
    "aliases",
    "application_group",
    "material_family",
    *REQUIRED_PROVENANCE_KEYS,
    "requires_user_validation",
)
REQUIRED_ENTRY_KEYS: tuple[str, ...] = (
    "entry_id",
    "profile_id",
    "profile_file",
    "material_id",
    "process_id",
    "purpose_id",
    "is_indicative",
    "requires_user_validation",
    "notes",
)


class CatalogError(ValueError):
    """Dataset/arquivo de catálogo ausente, inválido ou inconsistente."""


def normalize_key(value: Any) -> str:
    """Normaliza liga/alias para comparação sem acentos, espaços ou pontuação."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return "".join(ch for ch in text.upper() if ch.isalnum())


@dataclass(frozen=True)
class CatalogSource:
    source_id: str
    source_name: str
    standard_ref: str
    license: str
    notes: str = ""


@dataclass(frozen=True)
class PurposeEntry:
    id: str
    name: str


@dataclass(frozen=True)
class ProcessEntry:
    id: str
    name: str
    purpose_ids: tuple[str, ...] = ()
    notes: str = ""
    is_indicative: bool = True
    requires_user_validation: bool = True
    source_id: str = ""


@dataclass(frozen=True)
class MaterialEntry:
    id: str
    canonical_name: str
    aliases: tuple[str, ...]
    application_group: str
    material_family: str
    nominal_density_kg_m3: float
    typical_temp_range_c: tuple[float, float]
    source_name: str
    standard_ref: str
    license: str
    notes: str
    is_indicative: bool
    requires_user_validation: bool
    source_id: str = ""
    safety_warnings: tuple[str, ...] = ()

    @property
    def material_family_label_pt(self) -> str:
        return MATERIAL_FAMILY_LABELS_PT.get(self.material_family, self.material_family)

    @property
    def temp_min_c(self) -> float:
        return float(self.typical_temp_range_c[0])

    @property
    def temp_max_c(self) -> float:
        return float(self.typical_temp_range_c[1])

    @property
    def provenance_badge_pt(self) -> str:
        status = "indicativo — requer validação" if self.is_indicative else "verificado"
        if self.requires_user_validation and not self.is_indicative:
            status += " — requer validação do usuário"
        return f"Catálogo aberto · {self.license} · {status}"

    def provenance_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "source_name": self.source_name,
            "standard_ref": self.standard_ref,
            "license": self.license,
            "nominal_density_kg_m3": self.nominal_density_kg_m3,
            "typical_temp_range_c": list(self.typical_temp_range_c),
            "notes": self.notes,
            "is_indicative": self.is_indicative,
            "requires_user_validation": self.requires_user_validation,
            "safety_warnings": list(self.safety_warnings),
        }

    def __getitem__(self, key: str) -> Any:
        """Acesso por chave no formato do JSON (compatibilidade/diagnóstico)."""
        return getattr(self, key)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and hasattr(self, key)


@dataclass(frozen=True)
class CatalogEntry:
    entry_id: str
    profile_id: str
    profile_file: str
    material_id: str
    process_id: str
    purpose_id: str
    profile_name: str = ""
    source_id: str = ""
    is_indicative: bool = True
    requires_user_validation: bool = True
    notes: str = ""
    data_source_ref: str = ""
    taxonomy_path: str = ""
    catalog_version: str = ""


@dataclass(frozen=True)
class OpenCatalog:
    schema_version: int
    catalog_version: str
    title: str
    description: str
    license: str
    data_source_ref: str
    sources: tuple[CatalogSource, ...]
    purposes: tuple[PurposeEntry, ...]
    processes: tuple[ProcessEntry, ...]
    materials: tuple[MaterialEntry, ...]
    entries: tuple[CatalogEntry, ...]
    _material_by_id: dict[str, MaterialEntry] = field(init=False, repr=False, compare=False)
    _material_alias_index: dict[str, MaterialEntry] = field(init=False, repr=False, compare=False)
    _purpose_by_id: dict[str, PurposeEntry] = field(init=False, repr=False, compare=False)
    _process_by_id: dict[str, ProcessEntry] = field(init=False, repr=False, compare=False)
    _entry_by_profile_file: dict[str, CatalogEntry] = field(init=False, repr=False, compare=False)
    _entry_by_profile_id: dict[str, CatalogEntry] = field(init=False, repr=False, compare=False)
    _entry_by_profile_name: dict[str, CatalogEntry] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_material_by_id", {m.id: m for m in self.materials})
        alias_index: dict[str, MaterialEntry] = {}
        for material in self.materials:
            for key in (material.id, material.canonical_name, *material.aliases):
                norm = normalize_key(key)
                if norm:
                    alias_index[norm] = material
        object.__setattr__(self, "_material_alias_index", alias_index)
        object.__setattr__(self, "_purpose_by_id", {p.id: p for p in self.purposes})
        object.__setattr__(self, "_process_by_id", {p.id: p for p in self.processes})
        object.__setattr__(self, "_entry_by_profile_file", {e.profile_file: e for e in self.entries})
        object.__setattr__(self, "_entry_by_profile_id", {e.profile_id: e for e in self.entries})
        object.__setattr__(
            self,
            "_entry_by_profile_name",
            {normalize_key(e.profile_name): e for e in self.entries if e.profile_name},
        )

    # ---- consultas básicas -------------------------------------------------
    @property
    def material_count(self) -> int:
        return len(self.materials)

    @property
    def entry_count(self) -> int:
        return len(self.entries)

    def material(self, material_id: str) -> MaterialEntry | None:
        return self._material_by_id.get(str(material_id))

    def resolve_material(self, name_or_alias: Any) -> MaterialEntry | None:
        return self._material_alias_index.get(normalize_key(name_or_alias))

    def process(self, process_id: str) -> ProcessEntry | None:
        return self._process_by_id.get(str(process_id))

    def process_name(self, process_id: str) -> str:
        item = self.process(process_id)
        return item.name if item is not None else str(process_id)

    def purpose(self, purpose_id: str) -> PurposeEntry | None:
        return self._purpose_by_id.get(str(purpose_id))

    def purpose_name(self, purpose_id: str) -> str:
        item = self.purpose(purpose_id)
        return item.name if item is not None else str(purpose_id)

    def application_group_for(self, name_or_alias: Any) -> str | None:
        material = self.resolve_material(name_or_alias)
        return material.application_group if material is not None else None

    def material_family_for(self, name_or_alias: Any) -> str | None:
        material = self.resolve_material(name_or_alias)
        return material.material_family if material is not None else None

    def entry_for_profile_file(self, filename: str) -> CatalogEntry | None:
        return self._entry_by_profile_file.get(Path(str(filename)).name)

    def entry_for_profile_id(self, profile_id: str) -> CatalogEntry | None:
        return self._entry_by_profile_id.get(str(profile_id))

    def entry_for_profile_name(self, name: str) -> CatalogEntry | None:
        return self._entry_by_profile_name.get(normalize_key(name))

    def entries_for(
        self,
        *,
        purpose_id: str | None = None,
        process_id: str | None = None,
        material_id: str | None = None,
    ) -> list[CatalogEntry]:
        result: list[CatalogEntry] = []
        wanted_material = str(material_id) if material_id else None
        for entry in self.entries:
            if purpose_id and entry.purpose_id != purpose_id:
                continue
            if process_id and entry.process_id != process_id:
                continue
            if wanted_material and entry.material_id != wanted_material:
                continue
            result.append(entry)
        return result

    def processes_for_purpose(self, purpose_id: str) -> list[ProcessEntry]:
        return [p for p in self.processes if not p.purpose_ids or purpose_id in p.purpose_ids]

    def purposes_for_process(self, process_id: str) -> list[PurposeEntry]:
        process = self.process(process_id)
        if process is None:
            return []
        if not process.purpose_ids:
            return list(self.purposes)
        return [p for p in self.purposes if p.id in process.purpose_ids]

    def materials_for(self, *, purpose_id: str | None = None, process_id: str | None = None) -> list[MaterialEntry]:
        seen: dict[str, MaterialEntry] = {}
        for entry in self.entries_for(purpose_id=purpose_id, process_id=process_id):
            material = self.material(entry.material_id)
            if material is not None:
                seen[material.id] = material
        return sorted(seen.values(), key=lambda m: (m.canonical_name.lower(), m.id))

    def taxonomy_path_for(self, entry: CatalogEntry) -> str:
        material = self.material(entry.material_id)
        material_label = (
            f"{material.canonical_name} ({material.id})" if material is not None else entry.material_id
        )
        return (
            f"{self.process_name(entry.process_id)} > "
            f"{self.purpose_name(entry.purpose_id)} > {material_label}"
        )

    def source(self, source_id: str) -> CatalogSource | None:
        for item in self.sources:
            if item.source_id == source_id:
                return item
        return None

    def source_ref_for_entry(self, entry: CatalogEntry) -> str:
        return f"{self.data_source_ref}#{entry.entry_id}"


# ---- validação ---------------------------------------------------------------

def _is_nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def validate_catalog_data(
    data: Any,
    *,
    profiles_dir: str | Path | None = None,
    require_all_profiles: bool = False,
) -> list[str]:
    """Valida estrutura, proveniência, referências e cobertura do dataset.

    Retorna uma lista de mensagens de erro (vazia = válido). Não depende de
    ``jsonschema`` nem de rede.
    """
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["catálogo deve ser um objeto JSON"]

    if data.get("schema_version") not in SUPPORTED_CATALOG_SCHEMA_VERSIONS:
        errors.append(
            f"schema_version {data.get('schema_version')!r} não suportado "
            f"(esperado {SUPPORTED_CATALOG_SCHEMA_VERSIONS})"
        )
    for key in ("catalog_version", "title", "license", "data_source_ref"):
        if not _is_nonempty_str(data.get(key)):
            errors.append(f"'{key}' obrigatório e não pode ser vazio")
    if not isinstance(data.get("description", ""), str):
        errors.append("'description' deve ser string")

    # ---- fontes -------------------------------------------------------------
    source_ids: set[str] = set()
    sources_raw = data.get("sources")
    if not isinstance(sources_raw, list) or not sources_raw:
        errors.append("'sources' deve ser uma lista não vazia")
        sources_raw = []
    for i, src in enumerate(sources_raw):
        tag = f"sources[{i}]"
        if not isinstance(src, dict):
            errors.append(f"{tag}: deve ser objeto")
            continue
        for key in ("source_id", "source_name", "standard_ref", "license"):
            if not _is_nonempty_str(src.get(key)):
                errors.append(f"{tag}: '{key}' obrigatório")
        if not isinstance(src.get("notes", ""), str):
            errors.append(f"{tag}: 'notes' deve ser string")
        sid = src.get("source_id")
        if _is_nonempty_str(sid):
            if sid in source_ids:
                errors.append(f"{tag}: source_id duplicado {sid!r}")
            source_ids.add(str(sid))

    # ---- finalidades --------------------------------------------------------
    purpose_ids: set[str] = set()
    purposes_raw = data.get("purposes")
    if not isinstance(purposes_raw, list) or not purposes_raw:
        errors.append("'purposes' deve ser uma lista não vazia")
        purposes_raw = []
    for i, purpose in enumerate(purposes_raw):
        tag = f"purposes[{i}]"
        if not isinstance(purpose, dict):
            errors.append(f"{tag}: deve ser objeto")
            continue
        for key in ("id", "name"):
            if not _is_nonempty_str(purpose.get(key)):
                errors.append(f"{tag}: '{key}' obrigatório")
        pid = purpose.get("id")
        if _is_nonempty_str(pid):
            if pid in purpose_ids:
                errors.append(f"{tag}: id de finalidade duplicado {pid!r}")
            purpose_ids.add(str(pid))

    # ---- processos ----------------------------------------------------------
    process_ids: set[str] = set()
    process_purpose_map: dict[str, set[str]] = {}
    processes_raw = data.get("processes")
    if not isinstance(processes_raw, list) or not processes_raw:
        errors.append("'processes' deve ser uma lista não vazia")
        processes_raw = []
    for i, proc in enumerate(processes_raw):
        tag = f"processes[{i}]"
        if not isinstance(proc, dict):
            errors.append(f"{tag}: deve ser objeto")
            continue
        for key in ("id", "name"):
            if not _is_nonempty_str(proc.get(key)):
                errors.append(f"{tag}: '{key}' obrigatório")
        for key in ("is_indicative", "requires_user_validation"):
            if not isinstance(proc.get(key), bool):
                errors.append(f"{tag}: '{key}' deve ser booleano")
        if proc.get("is_indicative") is True and proc.get("requires_user_validation") is not True:
            errors.append(f"{tag}: is_indicative=true exige requires_user_validation=true")
        pids = proc.get("purpose_ids")
        if not isinstance(pids, list) or not all(isinstance(x, str) for x in pids):
            errors.append(f"{tag}: 'purpose_ids' deve ser lista de strings")
            pids = []
        for purpose_id in pids:
            if purpose_id not in purpose_ids:
                errors.append(f"{tag}: purpose_id desconhecido {purpose_id!r}")
        sid = proc.get("source_id", "")
        if sid and sid not in source_ids:
            errors.append(f"{tag}: source_id desconhecido {sid!r}")
        pid = proc.get("id")
        if _is_nonempty_str(pid):
            if pid in process_ids:
                errors.append(f"{tag}: id de processo duplicado {pid!r}")
            process_ids.add(str(pid))
            process_purpose_map[str(pid)] = set(pids)

    # ---- ligas --------------------------------------------------------------
    material_ids: set[str] = set()
    alias_owner: dict[str, str] = {}
    materials_raw = data.get("materials")
    if not isinstance(materials_raw, list) or not materials_raw:
        errors.append("'materials' deve ser uma lista não vazia")
        materials_raw = []
    for i, mat in enumerate(materials_raw):
        tag = f"materials[{i}]"
        if not isinstance(mat, dict):
            errors.append(f"{tag}: deve ser objeto")
            continue
        for key in REQUIRED_MATERIAL_KEYS:
            if key not in mat:
                errors.append(f"{tag}: campo obrigatório ausente '{key}'")
        for key in ("id", "canonical_name", "application_group", "notes"):
            if key in mat and not _is_nonempty_str(mat.get(key)):
                errors.append(f"{tag}: '{key}' deve ser string não vazia")
        if "material_family" in mat and mat.get("material_family") not in MATERIAL_FAMILIES:
            errors.append(
                f"{tag}: material_family inválida ({mat.get('material_family')!r}; "
                f"esperado um de {MATERIAL_FAMILIES})"
            )
        for key in ("source_name", "standard_ref", "license"):
            if key in mat and not _is_nonempty_str(mat.get(key)):
                errors.append(f"{tag}: '{key}' obrigatório (proveniência)")
        for key in ("is_indicative", "requires_user_validation"):
            if key in mat and not isinstance(mat.get(key), bool):
                errors.append(f"{tag}: '{key}' deve ser booleano")
        if mat.get("is_indicative") is True and mat.get("requires_user_validation") is not True:
            errors.append(f"{tag}: is_indicative=true exige requires_user_validation=true")
        density = mat.get("nominal_density_kg_m3")
        if not _is_number(density) or float(density) <= 0.0 or float(density) > 25000.0:
            errors.append(f"{tag}: nominal_density_kg_m3 inválida ({density!r})")
        trange = mat.get("typical_temp_range_c")
        if (
            not isinstance(trange, list)
            or len(trange) != 2
            or not all(_is_number(x) for x in trange)
            or float(trange[0]) >= float(trange[1])
        ):
            errors.append(f"{tag}: typical_temp_range_c deve ser [min, max] com min < max")
        aliases = mat.get("aliases")
        if not isinstance(aliases, list) or not aliases or not all(_is_nonempty_str(a) for a in aliases):
            errors.append(f"{tag}: aliases deve ser lista não vazia de strings")
            aliases = []
        warnings = mat.get("safety_warnings", [])
        if not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings):
            errors.append(f"{tag}: safety_warnings deve ser lista de strings")
        sid = mat.get("source_id", "")
        if sid and sid not in source_ids:
            errors.append(f"{tag}: source_id desconhecido {sid!r}")
        mid = mat.get("id")
        if _is_nonempty_str(mid):
            if mid in material_ids:
                errors.append(f"{tag}: id de liga duplicado {mid!r}")
            material_ids.add(str(mid))
            for alias in [mid, mat.get("canonical_name"), *aliases]:
                norm = normalize_key(alias)
                if not norm:
                    continue
                owner = alias_owner.get(norm)
                if owner is not None and owner != mid:
                    errors.append(
                        f"{tag}: alias {alias!r} colide com a liga {owner!r} (normalizado {norm!r})"
                    )
                alias_owner[norm] = str(mid)

    # ---- entradas/perfis ----------------------------------------------------
    entry_ids: set[str] = set()
    profile_files_seen: set[str] = set()
    profile_ids_seen: set[str] = set()
    entries_raw = data.get("entries")
    if not isinstance(entries_raw, list) or not entries_raw:
        errors.append("'entries' deve ser uma lista não vazia")
        entries_raw = []
    profiles_path = Path(profiles_dir) if profiles_dir is not None else None
    mapped_files: set[str] = set()
    for i, entry in enumerate(entries_raw):
        tag = f"entries[{i}]"
        if not isinstance(entry, dict):
            errors.append(f"{tag}: deve ser objeto")
            continue
        for key in REQUIRED_ENTRY_KEYS:
            if key not in entry:
                errors.append(f"{tag}: campo obrigatório ausente '{key}'")
        for key in ("entry_id", "profile_id", "profile_file", "material_id", "process_id", "purpose_id"):
            if key in entry and not _is_nonempty_str(entry.get(key)):
                errors.append(f"{tag}: '{key}' obrigatório")
        if "notes" in entry and not isinstance(entry.get("notes"), str):
            errors.append(f"{tag}: 'notes' deve ser string")
        for key in ("is_indicative", "requires_user_validation"):
            if key in entry and not isinstance(entry.get(key), bool):
                errors.append(f"{tag}: '{key}' deve ser booleano")
        if entry.get("is_indicative") is True and entry.get("requires_user_validation") is not True:
            errors.append(f"{tag}: is_indicative=true exige requires_user_validation=true")
        eid = entry.get("entry_id")
        if _is_nonempty_str(eid):
            if eid in entry_ids:
                errors.append(f"{tag}: entry_id duplicado {eid!r}")
            entry_ids.add(str(eid))
        mid = entry.get("material_id")
        if mid not in material_ids:
            errors.append(f"{tag}: material_id desconhecido {mid!r}")
        proc = entry.get("process_id")
        if proc not in process_ids:
            errors.append(f"{tag}: process_id desconhecido {proc!r}")
        purpose = entry.get("purpose_id")
        if purpose not in purpose_ids:
            errors.append(f"{tag}: purpose_id desconhecido {purpose!r}")
        if proc in process_purpose_map:
            allowed = process_purpose_map[str(proc)]
            if allowed and purpose not in allowed:
                errors.append(
                    f"{tag}: purpose_id {purpose!r} não pertence ao processo {proc!r}"
                )
        pfile = entry.get("profile_file")
        if _is_nonempty_str(pfile):
            pfile_s = str(pfile)
            if Path(pfile_s).name != pfile_s or not pfile_s.endswith(".json"):
                errors.append(f"{tag}: profile_file deve ser um basename .json ({pfile_s!r})")
            if pfile_s in profile_files_seen:
                errors.append(f"{tag}: profile_file duplicado {pfile_s!r}")
            profile_files_seen.add(pfile_s)
            mapped_files.add(pfile_s)
        pid = entry.get("profile_id")
        if _is_nonempty_str(pid):
            if pid in profile_ids_seen:
                errors.append(f"{tag}: profile_id duplicado {pid!r}")
            profile_ids_seen.add(str(pid))
        sid = entry.get("source_id", "")
        if sid and sid not in source_ids:
            errors.append(f"{tag}: source_id desconhecido {sid!r}")
        if profiles_path is not None and _is_nonempty_str(pfile):
            if not (profiles_path / str(pfile)).is_file():
                errors.append(f"{tag}: arquivo de perfil não encontrado: {pfile}")

    if profiles_path is not None and require_all_profiles and profiles_path.is_dir():
        disk_profiles = {p.name for p in profiles_path.glob("*.json") if p.is_file()}
        for missing in sorted(disk_profiles - mapped_files):
            errors.append(f"perfil sem entrada no catálogo: {missing}")
    return errors


def _parse_catalog(data: dict[str, Any]) -> OpenCatalog:
    catalog = OpenCatalog(
        schema_version=int(data["schema_version"]),
        catalog_version=str(data["catalog_version"]),
        title=str(data["title"]),
        description=str(data.get("description", "")),
        license=str(data["license"]),
        data_source_ref=str(data["data_source_ref"]),
        sources=tuple(
            CatalogSource(
                source_id=str(s["source_id"]),
                source_name=str(s["source_name"]),
                standard_ref=str(s["standard_ref"]),
                license=str(s["license"]),
                notes=str(s.get("notes", "")),
            )
            for s in data["sources"]
        ),
        purposes=tuple(PurposeEntry(id=str(p["id"]), name=str(p["name"])) for p in data["purposes"]),
        processes=tuple(
            ProcessEntry(
                id=str(p["id"]),
                name=str(p["name"]),
                purpose_ids=tuple(str(x) for x in p.get("purpose_ids", [])),
                notes=str(p.get("notes", "")),
                is_indicative=bool(p.get("is_indicative", True)),
                requires_user_validation=bool(p.get("requires_user_validation", True)),
                source_id=str(p.get("source_id", "")),
            )
            for p in data["processes"]
        ),
        materials=tuple(
            MaterialEntry(
                id=str(m["id"]),
                canonical_name=str(m["canonical_name"]),
                aliases=tuple(str(a) for a in m.get("aliases", [])),
                application_group=str(m["application_group"]),
                material_family=str(m["material_family"]),
                nominal_density_kg_m3=float(m["nominal_density_kg_m3"]),
                typical_temp_range_c=(
                    float(m["typical_temp_range_c"][0]),
                    float(m["typical_temp_range_c"][1]),
                ),
                source_name=str(m["source_name"]),
                standard_ref=str(m["standard_ref"]),
                license=str(m["license"]),
                notes=str(m["notes"]),
                is_indicative=bool(m["is_indicative"]),
                requires_user_validation=bool(m["requires_user_validation"]),
                source_id=str(m.get("source_id", "")),
                safety_warnings=tuple(str(w) for w in m.get("safety_warnings", [])),
            )
            for m in data["materials"]
        ),
        entries=(),
    )
    entries: list[CatalogEntry] = []
    for raw in data["entries"]:
        entry_base = CatalogEntry(
            entry_id=str(raw["entry_id"]),
            profile_id=str(raw["profile_id"]),
            profile_file=str(raw["profile_file"]),
            material_id=str(raw["material_id"]),
            process_id=str(raw["process_id"]),
            purpose_id=str(raw["purpose_id"]),
            profile_name=str(raw.get("profile_name", "")),
            source_id=str(raw.get("source_id", "")),
            is_indicative=bool(raw.get("is_indicative", True)),
            requires_user_validation=bool(raw.get("requires_user_validation", True)),
            notes=str(raw.get("notes", "")),
            data_source_ref=f"{catalog.data_source_ref}#{raw['entry_id']}",
            taxonomy_path="",
            catalog_version=catalog.catalog_version,
        )
        path = catalog.taxonomy_path_for(entry_base)
        entries.append(
            CatalogEntry(
                **{**entry_base.__dict__, "taxonomy_path": path, "data_source_ref": entry_base.data_source_ref}
            )
        )
    return OpenCatalog(
        schema_version=catalog.schema_version,
        catalog_version=catalog.catalog_version,
        title=catalog.title,
        description=catalog.description,
        license=catalog.license,
        data_source_ref=catalog.data_source_ref,
        sources=catalog.sources,
        purposes=catalog.purposes,
        processes=catalog.processes,
        materials=catalog.materials,
        entries=tuple(entries),
    )


def load_catalog(
    path: str | Path | None = None,
    *,
    profiles_dir: str | Path | None = None,
    require_all_profiles: bool = False,
) -> OpenCatalog:
    """Carrega e valida o catálogo JSON local (sem rede)."""
    file_path = Path(path) if path is not None else DEFAULT_CATALOG_PATH
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CatalogError(f"não foi possível ler o catálogo '{file_path}': {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CatalogError(f"JSON de catálogo inválido em '{file_path}': {exc}") from exc
    errors = validate_catalog_data(
        data,
        profiles_dir=profiles_dir,
        require_all_profiles=require_all_profiles,
    )
    if errors:
        raise CatalogError("catálogo inválido:\n- " + "\n- ".join(errors))
    if not isinstance(data, dict):
        raise CatalogError("catálogo deve ser um objeto JSON")
    return _parse_catalog(data)


def validate_catalog_dataset(
    catalog_dir: str | Path | None = None,
    *,
    profiles_dir: str | Path | None = None,
    require_all_profiles: bool = True,
) -> list[str]:
    """Valida o dataset em disco (catalog.json + schema + perfis referenciados)."""
    directory = Path(catalog_dir) if catalog_dir is not None else DATA_DIR
    catalog_path = directory / "catalog.json"
    schema_path = directory / "schema.json"
    profiles = Path(profiles_dir) if profiles_dir is not None else DEFAULT_PROFILES_DIR
    errors: list[str] = []
    if not catalog_path.is_file():
        return [f"catálogo não encontrado: {catalog_path}"]
    if not schema_path.is_file():
        errors.append(f"schema não encontrado: {schema_path}")
    else:
        try:
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            if not isinstance(schema, dict) or "$schema" not in schema:
                errors.append(f"schema inválido: {schema_path}")
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"schema inválido: {exc}")
    try:
        data = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"catálogo ilegível: {exc}"]
    errors.extend(
        validate_catalog_data(
            data,
            profiles_dir=profiles,
            require_all_profiles=require_all_profiles,
        )
    )
    return errors


@lru_cache(maxsize=1)
def default_catalog() -> OpenCatalog:
    """Catálogo padrão em cache (dataset local versionado)."""
    return load_catalog(DEFAULT_CATALOG_PATH)


def clear_catalog_cache() -> None:
    default_catalog.cache_clear()


def provenance_fields(material: MaterialEntry) -> tuple[str, ...]:
    """Nomes dos campos de proveniência expostos por uma liga."""
    return tuple(sorted(material.provenance_dict().keys()))


def materials_by_application(catalog: OpenCatalog) -> dict[str, list[MaterialEntry]]:
    """Agrupa os materiais do catálogo por ``application_group``."""
    groups: dict[str, list[MaterialEntry]] = {}
    for material in catalog.materials:
        groups.setdefault(material.application_group, []).append(material)
    for items in groups.values():
        items.sort(key=lambda m: (m.canonical_name.lower(), m.id))
    return groups


def materials_by_family(catalog: OpenCatalog) -> dict[str, list[MaterialEntry]]:
    """Agrupa os materiais do catálogo pela família ampla (ferrosos/não ferrosos/não metais)."""
    groups: dict[str, list[MaterialEntry]] = {family: [] for family in MATERIAL_FAMILY_ORDER}
    for material in catalog.materials:
        groups.setdefault(material.material_family, []).append(material)
    for items in groups.values():
        items.sort(key=lambda m: (m.canonical_name.lower(), m.id))
    return groups


def material_family_label_pt(family: str) -> str:
    """Rótulo em português da família ampla (com fallback para o próprio valor)."""
    return MATERIAL_FAMILY_LABELS_PT.get(str(family), str(family))


def profile_id_from_filename(filename: str) -> str:
    return Path(str(filename)).stem


def profile_slug(name: str) -> str:
    normalized = unicodedata.normalize("NFKD", str(name or ""))
    ascii_text = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    out: list[str] = []
    for ch in ascii_text.strip().lower():
        if ch.isalnum():
            out.append(ch)
        elif ch in " -_/":
            out.append("_")
    return "".join(out).strip("_") or "perfil"


def iter_alias_pairs(catalog: OpenCatalog) -> Iterable[tuple[str, MaterialEntry]]:
    for material in catalog.materials:
        yield material.id, material
        yield material.canonical_name, material
        for alias in material.aliases:
            yield alias, material
