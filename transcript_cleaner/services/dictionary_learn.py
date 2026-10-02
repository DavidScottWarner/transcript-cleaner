from __future__ import annotations

import difflib
import re

from transcript_cleaner.services.custom_terms import CustomTerms

# Conservative: avoid merging common function words as "corrections".
_STOP = frozenset(
    """
    a an the and or but if in on at to for of as is was are were been be
    i you he she it we they me him her us them my your his its our their
    this that these those not no yes so do does did done have has had having
    with from by into about over out up down all any some can could would
    will just than then there here when what which who how why
    """.split()
)


def infer_term_updates(
    original_text: str,
    cleaned_text: str,
    existing: CustomTerms,
    *,
    max_add: int = 12,
) -> dict[str, str]:
    """
    Heuristic single-token replacements between original and cleaned word streams.
    Merged only into the in-memory dictionary by the caller after user-visible cleaning.
    """
    ow = re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", original_text or "")
    cw = re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", cleaned_text or "")
    if not ow or not cw:
        return {}

    emap = existing.normalized().mapping
    additions: dict[str, str] = {}
    sm = difflib.SequenceMatcher(a=ow, b=cw, autojunk=True)

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if len(additions) >= max_add:
            break
        if tag != "replace" or (i2 - i1) != 1 or (j2 - j1) != 1:
            continue
        a, b = ow[i1], cw[j1]
        if not _pair_ok(a, b, emap, additions):
            continue
        additions[a] = b

    return additions


def _pair_ok(a: str, b: str, emap: dict[str, str], additions: dict[str, str]) -> bool:
    if a == b:
        return False
    if a.lower() == b.lower():
        return False
    if len(a) < 2 or len(b) < 2 or len(a) > 48 or len(b) > 48:
        return False
    if a.lower() in _STOP or b.lower() in _STOP:
        return False
    if a in emap and emap[a] != b:
        return False
    if a in emap:
        return False
    if a in additions:
        return False
    return True
