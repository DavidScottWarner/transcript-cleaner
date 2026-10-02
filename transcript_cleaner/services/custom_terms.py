from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from transcript_cleaner.config import custom_terms_path, ensure_app_dir


@dataclass(frozen=True)
class CustomTerms:
    mapping: dict[str, str]

    def normalized(self) -> "CustomTerms":
        out: dict[str, str] = {}
        for k, v in self.mapping.items():
            kk = (k or "").strip()
            vv = (v or "").strip()
            if kk and vv:
                out[kk] = vv
        return CustomTerms(out)


def load_custom_terms(path: Path | None = None) -> CustomTerms:
    if path is None:
        ensure_app_dir()
    p = path or custom_terms_path()
    if not p.exists():
        return CustomTerms(mapping={})

    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return CustomTerms(mapping={})

    if not isinstance(data, dict):
        return CustomTerms(mapping={})

    mapping: dict[str, str] = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, str):
            mapping[k] = v
    return CustomTerms(mapping=mapping).normalized()


def save_custom_terms(terms: CustomTerms, path: Path | None = None) -> None:
    p = path or custom_terms_path()
    if path is None:
        ensure_app_dir()
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
    normalized = terms.normalized()
    p.write_text(
        json.dumps(normalized.mapping, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
