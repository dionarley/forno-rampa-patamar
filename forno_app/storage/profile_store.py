"""Persistência de perfis em JSON (pasta configurável)."""

from __future__ import annotations

import os
from pathlib import Path

from ..core.profile import Profile


class ProfileStore:
    def __init__(self, directory: str | os.PathLike[str]) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def list_files(self) -> list[Path]:
        return sorted(p for p in self.directory.glob("*.json") if p.is_file())

    def load(self, path: str | os.PathLike[str]) -> Profile:
        file_path = Path(path)
        try:
            text = file_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"não foi possível ler o perfil '{file_path}': {exc}") from exc
        return Profile.from_json(text)

    def save(self, profile: Profile, filename: str | None = None, overwrite: bool = True) -> Path:
        profile.validated()
        if filename is None:
            slug = _slugify(profile.name) or "perfil"
            filename = f"{slug}.json"
        filename = Path(filename).name
        if not filename.lower().endswith(".json"):
            filename += ".json"
        path = self.directory / filename
        if path.exists() and not overwrite:
            raise FileExistsError(f"perfil já existe: {path}")
        _atomic_write_text(path, profile.to_json())
        return path

    def export_profile(self, profile: Profile, path: str | os.PathLike[str]) -> Path:
        profile.validated()
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(target, profile.to_json())
        return target

    def import_profile(self, path: str | os.PathLike[str]) -> Profile:
        return self.load(path)

    def delete(self, path: str | os.PathLike[str]) -> None:
        Path(path).unlink(missing_ok=True)


def _slugify(name: str) -> str:
    out = []
    for ch in name.strip().lower():
        if ch.isalnum():
            out.append(ch)
        elif ch in " -_":
            out.append("_")
    return "".join(out).strip("_")


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
