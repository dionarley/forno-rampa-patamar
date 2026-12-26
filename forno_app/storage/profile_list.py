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
    """Estado de apresentação: ocultos e favoritos (favorito implica visível)."""

    hidden: set[str] = field(default_factory=set)
    favorites: set[str] = field(default_factory=set)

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
        return cls(hidden=hidden, favorites=favorites)

    def save(self, path: str | os.PathLike[str]) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": PROFILE_LIST_SCHEMA_VERSION,
            "hidden": sorted(self.hidden),
            "favorites": sorted(self.favorites),
        }
        tmp = target.with_suffix(target.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)

    def copy(self) -> "ProfileListPreferences":
        return ProfileListPreferences(hidden=set(self.hidden), favorites=set(self.favorites))

    def is_hidden(self, key: str) -> bool:
        return str(key) in self.hidden

    def is_visible(self, key: str) -> bool:
        return str(key) not in self.hidden

    def is_favorite(self, key: str) -> bool:
        return str(key) in self.favorites

    def set_visible(self, key: str, visible: bool) -> None:
        key = str(key)
        if visible:
            self.hidden.discard(key)
        else:
            self.hidden.add(key)
            # Invalidação recíproca: favorito implica visível.
            self.favorites.discard(key)

    def set_favorite(self, key: str, favorite: bool) -> None:
        key = str(key)
        if favorite:
            self.favorites.add(key)
            # Marcar favorito traz o perfil de volta à lista principal.
            self.hidden.discard(key)
        else:
            self.favorites.discard(key)

    def visible_keys(self, keys: Iterable[str]) -> list[str]:
        return [key for key in keys if self.is_visible(key)]

    def reset_defaults(self) -> None:
        self.hidden.clear()
        self.favorites.clear()
