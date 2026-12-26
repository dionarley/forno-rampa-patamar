"""Preferências de exibição da lista principal de perfis.

Esta camada é apenas de apresentação: guarda quais perfis ficam ocultos na
lista principal e quais são favoritos. Os arquivos de perfil em ``profiles/`` e
o catálogo aberto nunca são alterados por estas preferências.

O arquivo fica fora do repositório (em ``data_dir()/profile_list.json``) e
grava somente os desvios em relação ao padrão (``hidden`` e ``favorites``),
de modo que perfis novos continuam visíveis automaticamente.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

PROFILE_LIST_SCHEMA_VERSION = 1


def profile_list_key(filename: str = "", profile_name: str = "") -> str:
    """Chave estável de exibição para um perfil.

    Perfis do diretório usam o nome do arquivo (o mesmo ``profile_file`` do
    catálogo). Perfis restaurados/memória não têm arquivo e usam o nome.
    """
    name = str(filename or "").strip()
    if name:
        return Path(name).name
    return f"restored:{str(profile_name or '').strip()}"


def material_list_key(material_id: str) -> str:
    """Chave estável de exibição para um material do catálogo sem perfil."""
    ident = str(material_id or "").strip()
    return f"material:{ident}" if ident else ""


def _clean_keys(values: object) -> set[str]:
    if not isinstance(values, (list, tuple, set)):
        return set()
    cleaned: set[str] = set()
    for value in values:
        if isinstance(value, str) and value.strip():
            cleaned.add(value.strip())
    return cleaned


@dataclass
class ProfileListPreferences:
    """Estado de apresentação: ocultos e favoritos (favorito implica visível).

    ``hidden`` guarda chaves de perfis ocultos explicitamente. Materiais do
    catálogo sem perfil são ocultos por padrão e, quando o usuário escolhe
    exibi-los, a chave entra em ``visible_overrides``.
    """

    hidden: set[str] = field(default_factory=set)
    favorites: set[str] = field(default_factory=set)
    visible_overrides: set[str] = field(default_factory=set)

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "ProfileListPreferences":
        target = Path(path)
        try:
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return cls()
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        version = data.get("schema_version", PROFILE_LIST_SCHEMA_VERSION)
        if version != PROFILE_LIST_SCHEMA_VERSION:
            return cls()
        hidden = _clean_keys(data.get("hidden"))
        favorites = _clean_keys(data.get("favorites")) - hidden
        visible_overrides = _clean_keys(data.get("visible_overrides")) - hidden
        return cls(
            hidden=hidden,
            favorites=favorites,
            visible_overrides=visible_overrides,
        )

    def save(self, path: str | os.PathLike[str]) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": PROFILE_LIST_SCHEMA_VERSION,
            "hidden": sorted(self.hidden),
            "favorites": sorted(self.favorites),
            "visible_overrides": sorted(self.visible_overrides),
        }
        tmp = target.with_suffix(target.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)

    def copy(self) -> "ProfileListPreferences":
        return ProfileListPreferences(
            hidden=set(self.hidden),
            favorites=set(self.favorites),
            visible_overrides=set(self.visible_overrides),
        )

    def is_hidden(self, key: str, *, default_hidden: bool = False) -> bool:
        return not self.is_visible(key, default_hidden=default_hidden)

    def is_visible(self, key: str, *, default_hidden: bool = False) -> bool:
        key = str(key)
        if key in self.hidden:
            return False
        if default_hidden:
            return key in self.visible_overrides or key in self.favorites
        return True

    def is_favorite(self, key: str) -> bool:
        return str(key) in self.favorites

    def set_visible(self, key: str, visible: bool, *, default_hidden: bool = False) -> None:
        key = str(key)
        if default_hidden:
            self.hidden.discard(key)
            if visible:
                self.visible_overrides.add(key)
            else:
                self.visible_overrides.discard(key)
                # Invalidação recíproca: ocultar remove o favorito.
                self.favorites.discard(key)
            return
        self.visible_overrides.discard(key)
        if visible:
            self.hidden.discard(key)
        else:
            self.hidden.add(key)
            # Invalidação recíproca: favorito implica visível.
            self.favorites.discard(key)

    def set_favorite(
        self,
        key: str,
        favorite: bool,
        *,
        default_hidden: bool = False,
    ) -> None:
        key = str(key)
        if favorite:
            self.favorites.add(key)
            # Marcar favorito traz o perfil/material de volta à lista principal.
            if default_hidden:
                self.hidden.discard(key)
                self.visible_overrides.add(key)
            else:
                self.hidden.discard(key)
        else:
            self.favorites.discard(key)

    def visible_keys(self, keys: Iterable[str]) -> list[str]:
        return [key for key in keys if self.is_visible(key)]

    def reset_defaults(self) -> None:
        self.hidden.clear()
        self.favorites.clear()
        self.visible_overrides.clear()
