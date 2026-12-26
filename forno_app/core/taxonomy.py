"""Taxonomia navegável Processo/Tratamento → Finalidade → Material/Perfil.

A árvore é derivada do catálogo aberto (``core/catalog.py``) e dos perfis JSON
carregados, sem duplicar metadados. Também expõe o estado da peça ao filtro
cruzado (:class:`PieceState`), que **sinaliza** incompatibilidades sem bloquear
a inspeção, e as opções encadeadas da seleção guiada da UI.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Collection, Iterable, Mapping

from .catalog import (
    CatalogEntry,
    MaterialEntry,
    OpenCatalog,
    ProcessEntry,
    PurposeEntry,
    normalize_key,
)
from .geometry import INCH_MM, WorkpieceSpec
from .profile import Profile

SEVERITY_OK = "ok"
SEVERITY_WARNING = "atencao"
SEVERITY_INCOMPATIBLE = "incompativel"

SEVERITY_LABELS_PT: dict[str, str] = {
    SEVERITY_OK: "OK",
    SEVERITY_WARNING: "⚠ atenção",
    SEVERITY_INCOMPATIBLE: "⛔ incompatível",
}

UNCLASSIFIED_PROCESS_ID = "outros"
UNCLASSIFIED_PURPOSE_ID = "nao_classificado"


def _fold(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.lower().split())


@dataclass(frozen=True)
class PieceState:
    """Estado atual da peça/hardware usado nos filtros cruzados (só sinaliza)."""

    massa_kg: float | None = None
    secao_critica_mm: float | None = None
    t_max_c: float | None = None
    material_liga: str | None = None

    # Aliases de leitura (nomes usados em relatórios/chamadas externas).
    @property
    def mass_kg(self) -> float | None:
        return self.massa_kg

    @property
    def T_max(self) -> float | None:  # noqa: N802 - notação física solicitada
        return self.t_max_c

    @classmethod
    def from_workpiece(
        cls,
        spec: WorkpieceSpec | None,
        *,
        t_max_c: float | None = None,
    ) -> "PieceState":
        if spec is None:
            return cls(t_max_c=t_max_c)
        return cls(
            massa_kg=float(spec.massa_efetiva_kg),
            secao_critica_mm=float(spec.espessura_secao_efetiva_mm),
            t_max_c=t_max_c,
            material_liga=str(spec.material_liga),
        )


@dataclass(frozen=True)
class Compatibility:
    severity: str
    flags: tuple[str, ...]
    messages: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return self.severity != SEVERITY_INCOMPATIBLE

    @property
    def label_pt(self) -> str:
        return SEVERITY_LABELS_PT.get(self.severity, self.severity)

    @property
    def has_alerts(self) -> bool:
        return bool(self.messages)

    def summary_pt(self) -> str:
        if not self.messages:
            return self.label_pt
        return f"{self.label_pt}: " + " | ".join(self.messages)


def check_compatibility(
    profile: Profile | None,
    material: MaterialEntry | None,
    piece: PieceState | None,
    *,
    process_id: str | None = None,
) -> Compatibility:
    """Sinaliza incompatibilidades entre perfil, liga e peça/hardware.

    Regras (todas indicativas, nunca bloqueiam a inspeção):
      - ``t_max_c`` do hardware < ``profile.max_temp_c`` → incompatível;
      - liga atual da peça diferente da liga do perfil → atenção;
      - maior temperatura-alvo do perfil acima da faixa típica da liga → atenção
        (compara ``profile.max_target_c``, não o teto de segurança do forno);
      - patamar de revenido na faixa 250–350 °C → atenção (fragilidade ao revenido);
      - seção crítica ≥ limiar de têmpera em óleo da política → atenção;
      - massa fora das faixas de ganhos PID do perfil → atenção;
      - massa muito distante (>2× ou <0,5×) da massa de referência do perfil → atenção.
    """
    if piece is None and material is None and profile is None:
        return Compatibility(SEVERITY_OK, (), ())

    flags: list[str] = []
    messages: list[str] = []
    incompatible = False
    state = piece or PieceState()

    if profile is not None and state.t_max_c is not None:
        if float(profile.max_temp_c) > float(state.t_max_c) + 1e-9:
            incompatible = True
            flags.append("t_max_hardware")
            messages.append(
                f"T_máx do perfil {float(profile.max_temp_c):g} °C excede o T_max do hardware "
                f"{float(state.t_max_c):g} °C"
            )

    if state.material_liga and material is not None:
        if normalize_key(state.material_liga) != normalize_key(material.id):
            # Aceita aliases da mesma liga.
            if normalize_key(state.material_liga) not in {
                normalize_key(a) for a in (material.id, material.canonical_name, *material.aliases)
            }:
                flags.append("liga_diferente")
                messages.append(
                    f"liga da peça {state.material_liga!r} difere da liga do perfil {material.id!r}"
                )

    if profile is not None and material is not None:
        max_target_c = float(profile.max_target_c)
        if max_target_c > float(material.temp_max_c) + 1e-9:
            flags.append("fora_faixa_tipica_liga")
            messages.append(
                f"temperatura-alvo máxima do perfil {max_target_c:g} °C acima da faixa típica indicativa "
                f"da liga ({material.temp_min_c:g}–{material.temp_max_c:g} °C)"
            )

    if profile is not None and process_id == "tempera_revenimento":
        for seg in profile.segments:
            target = float(seg.target_c)
            if 250.0 <= target <= 350.0:
                flags.append("revenido_fragilizacao")
                messages.append(
                    f"patamar de revenido em {target:g} °C na faixa de fragilidade ao revenido "
                    "(250–350 °C): preferir ≤200 °C ou ≥360–400 °C conforme dureza/tenacidade alvo"
                )
                break

    if piece is not None and piece.secao_critica_mm is not None and profile is not None:
        policy = profile.scaling_policy
        threshold_in = float(getattr(policy, "quench_oil_threshold_in", 0.60)) if policy is not None else 0.60
        threshold_mm = threshold_in * INCH_MM
        if float(piece.secao_critica_mm) >= threshold_mm:
            flags.append("secao_exige_oleo")
            messages.append(
                f"seção crítica {float(piece.secao_critica_mm):.2f} mm ≥ limiar de têmpera em óleo "
                f"({threshold_mm:.2f} mm / {threshold_in:g} in): usar óleo aquecido/agitado e revisar escalonamento"
            )

    if piece is not None and piece.massa_kg is not None:
        mass = float(piece.massa_kg)
        if profile is not None and profile.gain_profiles:
            matched = False
            for band in profile.gain_profiles:
                if mass < float(band.min_mass_kg) - 1e-9:
                    continue
                if band.max_mass_kg is not None and mass >= float(band.max_mass_kg) - 1e-9:
                    continue
                matched = True
                break
            if not matched:
                flags.append("massa_fora_faixas_ganhos")
                messages.append(
                    f"massa {mass:.3f} kg fora das faixas de ganhos PID/SSR do perfil"
                )
        if profile is not None and profile.workpiece is not None:
            ref_mass = float(profile.workpiece.massa_efetiva_kg)
            if ref_mass > 0.0 and (mass > 2.0 * ref_mass or mass < 0.5 * ref_mass):
                flags.append("massa_distante_referencia")
                messages.append(
                    f"massa {mass:.3f} kg distante da referência do perfil ({ref_mass:.3f} kg); "
                    "escalonamento será recalculado"
                )

    if incompatible:
        severity = SEVERITY_INCOMPATIBLE
    elif messages:
        severity = SEVERITY_WARNING
    else:
        severity = SEVERITY_OK
    return Compatibility(severity, tuple(flags), tuple(messages))


@dataclass(frozen=True)
class ProfileLeaf:
    label: str
    profile_file: str
    profile_id: str
    profile_name: str
    material_id: str
    material_name: str
    process_id: str
    purpose_id: str
    taxonomy_path: str
    catalog_version: str
    data_source_ref: str
    provenance_badge: str
    compatibility: Compatibility
    is_catalog_entry: bool = True
    selected: bool = False
    material: MaterialEntry | None = None
    profile: Profile | None = None

    @property
    def severity(self) -> str:
        return self.compatibility.severity


@dataclass(frozen=True)
class PurposeNode:
    id: str
    name: str
    leaves: tuple[ProfileLeaf, ...]

    @property
    def leaf_count(self) -> int:
        return len(self.leaves)


@dataclass(frozen=True)
class ProcessNode:
    id: str
    name: str
    purposes: tuple[PurposeNode, ...]

    @property
    def leaf_count(self) -> int:
        return sum(p.leaf_count for p in self.purposes)


@dataclass(frozen=True)
class TaxonomyTree:
    catalog_version: str
    catalog_license: str
    catalog_data_source_ref: str
    nodes: tuple[ProcessNode, ...]
    query: str = ""
    include_empty: bool = True

    @property
    def total_leaves(self) -> int:
        return sum(node.leaf_count for node in self.nodes)

    def all_leaves(self) -> list[ProfileLeaf]:
        return [leaf for node in self.nodes for purpose in node.purposes for leaf in purpose.leaves]

    def find_leaf(
        self,
        *,
        profile_file: str | None = None,
        profile_id: str | None = None,
        profile_name: str | None = None,
    ) -> ProfileLeaf | None:
        wanted_file = Path(profile_file).name if profile_file else None
        wanted_id = profile_id
        wanted_name = normalize_key(profile_name) if profile_name else None
        for leaf in self.all_leaves():
            if wanted_file and leaf.profile_file == wanted_file:
                return leaf
            if wanted_id and leaf.profile_id == wanted_id:
                return leaf
            if wanted_name and normalize_key(leaf.profile_name) == wanted_name:
                return leaf
        return None


def _iter_profiles_with_names(
    profiles: Mapping[str, Profile] | Iterable[Profile] | None,
) -> list[tuple[str, Profile]]:
    if profiles is None:
        return []
    if isinstance(profiles, Mapping):
        return [(Path(str(name)).name, profile) for name, profile in profiles.items() if profile is not None]
    return [("", profile) for profile in profiles if profile is not None]


def _matches_query(
    query_folded: str,
    *,
    process_name: str,
    purpose_name: str,
    material_name: str,
    leaf_label: str,
    aliases: Iterable[str] = (),
) -> bool:
    if not query_folded:
        return True
    haystack = " ".join(
        [
            _fold(process_name),
            _fold(purpose_name),
            _fold(material_name),
            _fold(leaf_label),
            *(_fold(a) for a in aliases),
        ]
    )
    return all(token in haystack for token in query_folded.split())


def build_taxonomy_tree(
    catalog: OpenCatalog,
    profiles: Mapping[str, Profile] | Iterable[Profile] | None = None,
    *,
    piece: PieceState | None = None,
    query: str = "",
    selected_profile_file: str | None = None,
    selected_profile_name: str | None = None,
    include_empty: bool = True,
    exclude_profile_files: Collection[str] | None = None,
) -> TaxonomyTree:
    """Monta a árvore de 3 níveis (Processo → Finalidade → Liga/Perfil).

    ``profiles`` pode ser um mapeamento ``{nome_arquivo: Profile}`` (preferido,
    para casar com ``profile_file`` do catálogo) ou um iterável de perfis.
    Perfis carregados que não estão no catálogo aparecem em
    ``Outros / não classificados``; processos sem perfis no dataset aparecem
    com contagem 0 quando ``include_empty=True``.

    ``exclude_profile_files`` remove da árvore os perfis ocultos na lista
    principal (preferência de apresentação; os arquivos não são alterados).
    """
    excluded = {
        Path(str(name)).name
        for name in (exclude_profile_files or ())
        if str(name).strip()
    }
    profile_pairs = _iter_profiles_with_names(profiles)
    profiles_by_file: dict[str, Profile] = {}
    profiles_by_name: dict[str, Profile] = {}
    known_files: set[str] = {entry.profile_file for entry in catalog.entries}
    for filename, profile in profile_pairs:
        if filename:
            profiles_by_file[filename] = profile
        if profile.name:
            profiles_by_name[normalize_key(profile.name)] = profile
    selected_file = Path(selected_profile_file).name if selected_profile_file else None
    selected_norm_name = normalize_key(selected_profile_name) if selected_profile_name else None
    query_folded = _fold(query)
    filtered = bool(query_folded)

    leaves_by_key: dict[tuple[str, str], list[ProfileLeaf]] = {}
    leaf_file_seen: set[str] = set()
    leaf_profile_ids_seen: set[str] = set()

    for entry in catalog.entries:
        if Path(entry.profile_file).name in excluded:
            continue
        profile = profiles_by_file.get(entry.profile_file)
        if profile is None:
            profile = profiles_by_name.get(normalize_key(entry.profile_name))
        if profile is None and not profiles_by_file and not profiles_by_name and profiles is not None:
            # Lista de perfis sem nome de arquivo: casa pelo nome do catálogo.
            profile = profiles_by_name.get(normalize_key(entry.profile_name))
        material = catalog.material(entry.material_id)
        process = catalog.process(entry.process_id)
        purpose = catalog.purpose(entry.purpose_id)
        process_name = process.name if process is not None else entry.process_id
        purpose_name = purpose.name if purpose is not None else entry.purpose_id
        material_name = material.canonical_name if material is not None else entry.material_id
        profile_name = profile.name if profile is not None else (entry.profile_name or entry.profile_file)
        label = f"{entry.material_id} — {profile_name}"
        aliases = material.aliases if material is not None else ()
        if not _matches_query(
            query_folded,
            process_name=process_name,
            purpose_name=purpose_name,
            material_name=material_name,
            leaf_label=label,
            aliases=aliases,
        ):
            continue
        compatibility = check_compatibility(
            profile,
            material,
            piece,
            process_id=entry.process_id,
        )
        is_selected = bool(
            (selected_file and entry.profile_file == selected_file)
            or (selected_norm_name and normalize_key(profile_name) == selected_norm_name)
        )
        badge = (
            f"Catálogo aberto {catalog.catalog_version} · {catalog.license} · "
            + ("indicativo — requer validação" if entry.is_indicative else "verificado")
        )
        leaf = ProfileLeaf(
            label=label,
            profile_file=entry.profile_file,
            profile_id=entry.profile_id,
            profile_name=profile_name,
            material_id=entry.material_id,
            material_name=material_name,
            process_id=entry.process_id,
            purpose_id=entry.purpose_id,
            taxonomy_path=catalog.taxonomy_path_for(entry),
            catalog_version=catalog.catalog_version,
            data_source_ref=catalog.source_ref_for_entry(entry),
            provenance_badge=badge,
            compatibility=compatibility,
            is_catalog_entry=True,
            selected=is_selected,
            material=material,
            profile=profile,
        )
        leaves_by_key.setdefault((entry.process_id, entry.purpose_id), []).append(leaf)
        leaf_file_seen.add(entry.profile_file)
        leaf_profile_ids_seen.add(entry.profile_id)

    # Perfis carregados fora do catálogo continuam navegáveis (outros/não classificados).
    for filename, profile in profile_pairs:
        if filename and (filename in known_files or filename in excluded):
            continue
        if filename and filename in leaf_file_seen:
            continue
        if not filename and normalize_key(profile.name) in profiles_by_name:
            # Já coberto por entrada de catálogo pelo nome?
            covered = any(
                normalize_key(leaf.profile_name) == normalize_key(profile.name)
                for leaves in leaves_by_key.values()
                for leaf in leaves
            )
            if covered:
                continue
        if not _matches_query(
            query_folded,
            process_name="Outros / não classificados",
            purpose_name="Não classificado",
            material_name=profile.material or profile.name,
            leaf_label=f"{profile.material or '—'} — {profile.name}",
        ):
            continue
        material = catalog.resolve_material(profile.material)
        compatibility = check_compatibility(profile, material, piece)
        leaf = ProfileLeaf(
            label=f"{profile.material or '—'} — {profile.name}",
            profile_file=filename,
            profile_id=Path(filename).stem if filename else "",
            profile_name=profile.name,
            material_id=material.id if material is not None else (profile.material or "").replace(" ", "_"),
            material_name=material.canonical_name if material is not None else (profile.material or "—"),
            process_id=UNCLASSIFIED_PROCESS_ID,
            purpose_id=UNCLASSIFIED_PURPOSE_ID,
            taxonomy_path=f"Outros / não classificados > Não classificado > {material.canonical_name if material is not None else profile.material or '—'} ({profile.name})",
            catalog_version=catalog.catalog_version if material is not None else "",
            data_source_ref=catalog.data_source_ref if material is not None else "",
            provenance_badge=(
                f"Catálogo aberto {catalog.catalog_version} · {catalog.license} · perfil personalizado"
                if material is not None
                else "Fora do catálogo aberto — perfil personalizado"
            ),
            compatibility=compatibility,
            is_catalog_entry=False,
            selected=bool(
                (selected_file and filename == selected_file)
                or (selected_norm_name and normalize_key(profile.name) == selected_norm_name)
            ),
            material=material,
            profile=profile,
        )
        leaves_by_key.setdefault((UNCLASSIFIED_PROCESS_ID, UNCLASSIFIED_PURPOSE_ID), []).append(leaf)

    # Monta na ordem do catálogo; só inclui ramos vazios se include_empty e sem busca.
    process_defs: list[tuple[str, str, list[str]]] = [
        (proc.id, proc.name, list(proc.purpose_ids)) for proc in catalog.processes
    ]
    purpose_name_by_id = {p.id: p.name for p in catalog.purposes}

    # Ramos com perfis fora do catálogo.
    extra_pairs = [
        (pid, purp)
        for (pid, purp), leaves in leaves_by_key.items()
        if leaves and pid in (UNCLASSIFIED_PROCESS_ID,) and pid not in {p.id for p in catalog.processes}
    ]
    if extra_pairs:
        process_defs.append(
            (
                UNCLASSIFIED_PROCESS_ID,
                "Outros / não classificados",
                sorted({purp for _pid, purp in extra_pairs}),
            )
        )
    # Perfis fora do catálogo também podem compartilhar um processo existente?
    # Não: ficam sempre isolados em "outros" para preservar a rastreabilidade.

    nodes: list[ProcessNode] = []
    for process_id, process_name, purpose_ids in process_defs:
        purpose_nodes: list[PurposeNode] = []
        for purpose_id in purpose_ids:
            leaves = leaves_by_key.get((process_id, purpose_id), [])
            if not leaves and (filtered or not include_empty):
                continue
            leaves_sorted = tuple(
                sorted(leaves, key=lambda lf: (_fold(lf.material_name), _fold(lf.profile_name), lf.profile_file))
            )
            purpose_nodes.append(
                PurposeNode(
                    id=purpose_id,
                    name=purpose_name_by_id.get(purpose_id, purpose_id),
                    leaves=leaves_sorted,
                )
            )
        # Ramos com process_id existente mas purpose fora da lista do processo
        # (dataset válido não deve ocorrer, mas mantém resiliência).
        for (pid, purpose_id), leaves in sorted(leaves_by_key.items()):
            if pid != process_id or purpose_id in purpose_ids:
                continue
            if not leaves and (filtered or not include_empty):
                continue
            leaves_sorted = tuple(
                sorted(leaves, key=lambda lf: (_fold(lf.material_name), _fold(lf.profile_name), lf.profile_file))
            )
            purpose_nodes.append(
                PurposeNode(
                    id=purpose_id,
                    name=purpose_name_by_id.get(purpose_id, purpose_id),
                    leaves=leaves_sorted,
                )
            )
        if not purpose_nodes:
            continue
        nodes.append(
            ProcessNode(
                id=process_id,
                name=process_name,
                purposes=tuple(purpose_nodes),
            )
        )
    # Garante presença de "outros" se existirem leaves órfãos mesmo com busca.
    if (UNCLASSIFIED_PROCESS_ID, UNCLASSIFIED_PURPOSE_ID) in leaves_by_key:
        if not any(node.id == UNCLASSIFIED_PROCESS_ID for node in nodes):
            leaves = leaves_by_key[(UNCLASSIFIED_PROCESS_ID, UNCLASSIFIED_PURPOSE_ID)]
            nodes.append(
                ProcessNode(
                    id=UNCLASSIFIED_PROCESS_ID,
                    name="Outros / não classificados",
                    purposes=(
                        PurposeNode(
                            id=UNCLASSIFIED_PURPOSE_ID,
                            name="Não classificado",
                            leaves=tuple(leaves),
                        ),
                    ),
                )
            )
    return TaxonomyTree(
        catalog_version=catalog.catalog_version,
        catalog_license=catalog.license,
        catalog_data_source_ref=catalog.data_source_ref,
        nodes=tuple(nodes),
        query=query,
        include_empty=include_empty,
    )


@dataclass(frozen=True)
class GuidedOptions:
    purposes: tuple[PurposeEntry, ...]
    processes: tuple[ProcessEntry, ...]
    materials: tuple[MaterialEntry, ...]
    entries: tuple[CatalogEntry, ...]


def guided_options(
    catalog: OpenCatalog,
    *,
    purpose_id: str | None = None,
    process_id: str | None = None,
    material_id: str | None = None,
    exclude_profile_files: Collection[str] | None = None,
) -> GuidedOptions:
    """Opções encadeadas do wizard: Finalidade → Processo → Liga → Perfil.

    ``exclude_profile_files`` remove os perfis ocultos da lista principal antes
    de montar as etapas, podando finalidades/processos/materiais sem perfis
    visíveis.
    """
    excluded = {
        Path(str(name)).name
        for name in (exclude_profile_files or ())
        if str(name).strip()
    }
    source_entries = tuple(
        e for e in catalog.entries if Path(e.profile_file).name not in excluded
    )
    if excluded:
        purposes = tuple(
            p for p in catalog.purposes if any(e.purpose_id == p.id for e in source_entries)
        )
    else:
        purposes = tuple(catalog.purposes)
    if purpose_id:
        processes = tuple(
            p
            for p in catalog.processes_for_purpose(purpose_id)
            if any(
                e.process_id == p.id and e.purpose_id == purpose_id
                for e in source_entries
            )
        )
    else:
        processes = tuple(
            p for p in catalog.processes if any(e.process_id == p.id for e in source_entries)
        )
    if process_id and not any(p.id == process_id for p in processes):
        process_id = None
    entries = tuple(
        e
        for e in source_entries
        if (not purpose_id or e.purpose_id == purpose_id)
        and (not process_id or e.process_id == process_id)
    )
    materials_map: dict[str, MaterialEntry] = {}
    for entry in entries:
        material = catalog.material(entry.material_id)
        if material is not None:
            materials_map[material.id] = material
    materials = tuple(sorted(materials_map.values(), key=lambda m: (_fold(m.canonical_name), m.id)))
    if material_id:
        resolved = catalog.resolve_material(material_id)
        wanted_material = resolved.id if resolved is not None else str(material_id)
        entries = tuple(e for e in entries if e.material_id == wanted_material)
        materials = tuple(m for m in materials if m.id == wanted_material)
    entries_sorted = tuple(
        sorted(
            entries,
            key=lambda e: (
                _fold(catalog.material(e.material_id).canonical_name if catalog.material(e.material_id) else e.material_id),
                _fold(e.profile_name or e.profile_file),
                e.profile_file,
            ),
        )
    )
    return GuidedOptions(
        purposes=purposes,
        processes=processes,
        materials=materials,
        entries=entries_sorted,
    )


def material_resolution_paths(catalog: OpenCatalog, profiles: Mapping[str, Profile]) -> dict[str, str | None]:
    """Mapeia cada arquivo de perfil carregado para o ``material_id`` do catálogo."""
    result: dict[str, str | None] = {}
    for filename, profile in profiles.items():
        entry = catalog.entry_for_profile_file(filename)
        if entry is not None:
            result[Path(filename).name] = entry.material_id
            continue
        material = catalog.resolve_material(profile.material)
        result[Path(filename).name] = material.id if material is not None else None
    return result
