"""Perfis de ganhos PID/SSR associados a faixas de carga/massa ou à peça ativa.

Quando o perfil tem um ``WorkpieceSpec`` válido e a política de escalonamento
não desativa ``use_load_gain_profiles``, o motor seleciona uma faixa de carga
(por massa e, opcionalmente, liga/geometria) e aplica ``Kp``, ``Ki``, ``Kd`` e
janela SSR correspondentes.  Os valores padrão abaixo são pontos de partida
para o forno simulado; em forno real devem ser confirmados em bancada.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from .geometry import WorkpieceSpec
from .pid import PIDGains
from .ssr import TimeProportioner


def normalize_material(name: str) -> str:
    return "".join(ch for ch in str(name).upper() if ch.isalnum())


@dataclass
class LoadGainProfile:
    name: str
    min_mass_kg: float
    max_mass_kg: float | None  # None = sem teto (infinito)
    kp: float
    ki: float
    kd: float
    ssr_window_s: float = 2.0
    material_liga: str = ""   # opcional: restringe a esta liga (ex.: SAE_4140)
    geometria: str = ""       # opcional: restringe a esta geometria

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not isinstance(self.name, str) or not self.name.strip():
            errors.append("perfil de ganhos: nome não pode ser vazio")
        if not math.isfinite(self.min_mass_kg) or self.min_mass_kg < 0.0:
            errors.append(f"{self.name}: min_mass_kg inválido")
        if self.max_mass_kg is not None:
            if not math.isfinite(self.max_mass_kg) or self.max_mass_kg <= self.min_mass_kg:
                errors.append(f"{self.name}: max_mass_kg deve ser > min_mass_kg")
        try:
            PIDGains(self.kp, self.ki, self.kd).validate()
        except ValueError as exc:
            errors.append(f"{self.name}: {exc}")
        if not (TimeProportioner.MIN_WINDOW_S <= float(self.ssr_window_s) <= TimeProportioner.MAX_WINDOW_S):
            errors.append(
                f"{self.name}: janela SSR {self.ssr_window_s!r} fora de "
                f"[{TimeProportioner.MIN_WINDOW_S:g}, {TimeProportioner.MAX_WINDOW_S:g}] s"
            )
        return errors

    def validated(self) -> "LoadGainProfile":
        errors = self.validate()
        if errors:
            raise ValueError("perfil de ganhos inválido:\n- " + "\n- ".join(errors))
        return self

    def matches(self, spec: WorkpieceSpec, mass_kg: float | None = None) -> bool:
        mass = float(spec.massa_efetiva_kg if mass_kg is None else mass_kg)
        if mass < float(self.min_mass_kg) - 1e-9:
            return False
        if self.max_mass_kg is not None and mass >= float(self.max_mass_kg) - 1e-9:
            return False
        if self.material_liga and normalize_material(self.material_liga) != normalize_material(spec.material_liga):
            return False
        if self.geometria and self.geometria != spec.geometria:
            return False
        return True

    def specificity(self) -> int:
        score = 0
        if self.material_liga:
            score += 2
        if self.geometria:
            score += 1
        return score

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "min_mass_kg": float(self.min_mass_kg),
            "max_mass_kg": float(self.max_mass_kg) if self.max_mass_kg is not None else None,
            "kp": float(self.kp),
            "ki": float(self.ki),
            "kd": float(self.kd),
            "ssr_window_s": float(self.ssr_window_s),
            "material_liga": self.material_liga,
            "geometria": self.geometria,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LoadGainProfile":
        if not isinstance(data, dict):
            raise ValueError("perfil de ganhos deve ser um objeto JSON")
        try:
            max_mass_raw = data.get("max_mass_kg")
            max_mass = None if max_mass_raw in (None, "") else float(max_mass_raw)
            profile = cls(
                name=str(data.get("name", "")),
                min_mass_kg=float(data.get("min_mass_kg", 0.0)),
                max_mass_kg=max_mass,
                kp=float(data.get("kp", 3.0)),
                ki=float(data.get("ki", 0.04)),
                kd=float(data.get("kd", 400.0)),
                ssr_window_s=float(data.get("ssr_window_s", 2.0)),
                material_liga=str(data.get("material_liga", "")),
                geometria=str(data.get("geometria", "")),
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"perfil de ganhos inválido: {exc}") from exc
        profile.validated()
        return profile


DEFAULT_LOAD_GAIN_PROFILES: tuple[LoadGainProfile, ...] = (
    LoadGainProfile("Carga leve (até 0,5 kg)", 0.0, 0.5, 2.5, 0.035, 300.0, 2.0),
    LoadGainProfile("Carga média (0,5 a 5 kg)", 0.5, 5.0, 3.0, 0.04, 400.0, 2.0),
    LoadGainProfile("Carga pesada (5 a 25 kg)", 5.0, 25.0, 3.5, 0.035, 500.0, 3.0),
    LoadGainProfile("Carga muito pesada (> 25 kg)", 25.0, None, 4.0, 0.03, 650.0, 4.0),
)


def default_gain_profiles() -> list[LoadGainProfile]:
    return [
        LoadGainProfile(
            name=p.name,
            min_mass_kg=p.min_mass_kg,
            max_mass_kg=p.max_mass_kg,
            kp=p.kp,
            ki=p.ki,
            kd=p.kd,
            ssr_window_s=p.ssr_window_s,
            material_liga=p.material_liga,
            geometria=p.geometria,
        )
        for p in DEFAULT_LOAD_GAIN_PROFILES
    ]


def select_gain_profile(
    workpiece: WorkpieceSpec | None,
    profiles: Iterable[LoadGainProfile] | None = None,
) -> LoadGainProfile | None:
    """Seleciona o perfil de ganhos mais específico para a peça ativa.

    Prioridade: nome explícito em ``workpiece.gain_profile``; depois maior
    especificidade (liga/geometria) entre as faixas de massa que contêm a massa
    efetiva da peça.
    """
    if workpiece is None:
        return None
    bank = list(profiles) if profiles is not None else default_gain_profiles()
    if not bank:
        return None
    if workpiece.gain_profile:
        wanted = str(workpiece.gain_profile).strip().lower()
        for profile in bank:
            if profile.name.strip().lower() == wanted:
                return profile
    mass = workpiece.massa_efetiva_kg
    candidates = [p for p in bank if p.matches(workpiece, mass)]
    if not candidates:
        return None
    candidates.sort(key=lambda p: (p.specificity(), -float(p.min_mass_kg)), reverse=True)
    return candidates[0]


def resolve_load_tuning(
    profile: Any,
    base_gains: PIDGains | None = None,
    base_ssr_window_s: float = 2.0,
) -> tuple[PIDGains, float, LoadGainProfile | None]:
    """Resolve ganhos/janela efetivos do ciclo para um Profile.

    Retorna ``(gains, ssr_window_s, perfil_de_ganhos)``. Sem peça ativa (ou com
    a política desativando perfis de carga), devolve os valores base fornecidos.
    """
    base = base_gains or PIDGains()
    window = float(base_ssr_window_s)
    workpiece = getattr(profile, "workpiece", None)
    policy = getattr(profile, "scaling_policy", None)
    use_load = bool(getattr(policy, "use_load_gain_profiles", True)) if policy is not None else True
    if workpiece is None or not use_load:
        return base, window, None
    gain_profiles = getattr(profile, "gain_profiles", None) or None
    band = select_gain_profile(workpiece, gain_profiles)
    if band is None:
        return base, window, None
    return PIDGains(band.kp, band.ki, band.kd), float(band.ssr_window_s), band
