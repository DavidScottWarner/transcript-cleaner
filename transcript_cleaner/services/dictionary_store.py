from __future__ import annotations

import re
import shutil
from pathlib import Path


def list_dictionary_stems(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    names = [p.stem for p in folder.glob("*.json") if p.is_file()]
    return sorted(names, key=str.lower)


def dictionary_path(folder: Path, stem: str) -> Path:
    return folder / f"{stem}.json"


def validate_dictionary_stem(name: str) -> str | None:
    """Return error message, or None if valid."""
    n = (name or "").strip()
    if not n:
        return "Name cannot be empty."
    if n in (".", ".."):
        return "Invalid name."
    if re.search(r'[/\\<>:|?*"]', n) or n.endswith("."):
        return "Name cannot contain path characters or reserved symbols."
    if not re.match(r"^[\w .'\-]+$", n, re.UNICODE):
        return "Use letters, numbers, spaces, and simple punctuation only."
    return None


def copy_all_dictionaries(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    if not src.is_dir():
        return
    for p in src.glob("*.json"):
        if p.is_file():
            shutil.copy2(p, dest / p.name)


def ensure_dictionary_folder(folder: Path, *, legacy_file: Path | None = None) -> Path:
    """Create ``folder`` and an empty ``Default.json`` when either is missing.

    If the folder has no dictionaries yet and ``legacy_file`` exists, that file
    is copied to ``Default.json`` once. Otherwise a missing ``Default.json`` is
    written as an empty JSON object (``{}``).
    """
    folder.mkdir(parents=True, exist_ok=True)
    default_file = folder / "Default.json"
    if default_file.is_file():
        return default_file
    if legacy_file is not None and legacy_file.is_file() and not list_dictionary_stems(folder):
        shutil.copy2(legacy_file, default_file)
    else:
        default_file.write_text("{}", encoding="utf-8")
    return default_file
