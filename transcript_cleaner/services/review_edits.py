from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from transcript_cleaner.services.changes_report import FILLER_TERMS


@dataclass(frozen=True)
class FillerReviewChange:
    """One detected filler removal aligned between original and cleaned text."""

    change_id: int
    group_key: str
    label: str
    removed_text: str
    insert_char_cleaned: int
    orig_anchor_start: int
    orig_sentence: str
    orig_highlight_start: int
    orig_highlight_end: int
    clean_sentence: str
    clean_highlight_start: int
    clean_highlight_end: int


def _word_tokens(text: str) -> tuple[list[str], list[tuple[int, int]]]:
    tokens: list[str] = []
    spans: list[tuple[int, int]] = []
    for m in re.finditer(r"\S+", text or ""):
        tokens.append(m.group())
        spans.append((m.start(), m.end()))
    return tokens, spans


def _strip_word_edges(word: str) -> str:
    w = (word or "").strip()
    w = re.sub(r"^[^\w]+|[^\w]+$", "", w, flags=re.UNICODE)
    return w


def _normalize_joined_words(words: list[str]) -> str:
    parts = [_strip_word_edges(w) for w in words]
    parts = [p for p in parts if p]
    return " ".join(parts).lower()


def _classify_filler_phrase(words: list[str]) -> str | None:
    if not words:
        return None
    joined = _normalize_joined_words(words)
    if not joined:
        return None
    for term in sorted(FILLER_TERMS, key=len, reverse=True):
        t = term.lower().strip()
        if joined == t:
            return t
    return None


def _iter_filler_subspans(orig_words: list[str], i1: int, i2: int) -> list[tuple[int, int, str]]:
    """Split opcode word range into contiguous runs matching FILLER_TERMS (longest first)."""
    out: list[tuple[int, int, str]] = []
    p = i1
    while p < i2:
        matched = False
        for term in sorted(FILLER_TERMS, key=len, reverse=True):
            n = len(term.split())
            if p + n > i2:
                continue
            seg = orig_words[p : p + n]
            key = _classify_filler_phrase(seg)
            if key and key == term.lower().strip():
                out.append((p, p + n, key))
                p = p + n
                matched = True
                break
        if not matched:
            p += 1
    return out


def _context_window_bounds(text: str, char_index: int) -> tuple[int, int]:
    if not text:
        return (0, 0)
    i = max(0, min(char_index, max(0, len(text) - 1)))
    left = i
    while left > 0:
        c = text[left - 1]
        if c == "\n":
            break
        if c in ".!?":
            break
        left -= 1
    right = i
    while right < len(text):
        c = text[right]
        if c == "\n":
            break
        if c in ".!?" and right > i:
            right += 1
            break
        right += 1
    return left, right


def _window_display_and_offsets(
    text: str, lo: int, hi: int, abs_start: int, abs_end: int
) -> tuple[str, int, int]:
    """Trim leading/trailing whitespace for display; adjust highlight offsets."""
    raw = text[lo:hi]
    lead = len(raw) - len(raw.lstrip())
    trail = len(raw) - len(raw.rstrip())
    lo2 = lo + lead
    hi2 = hi - trail
    if hi2 < lo2:
        lo2, hi2 = lo, hi
    display = text[lo2:hi2]
    rs = max(0, abs_start - lo2)
    re = max(rs, min(len(display), abs_end - lo2))
    return display, rs, re


def _first_word_span_at_or_after(spans: list[tuple[int, int]], char_pos: int) -> tuple[int, int] | None:
    for a, b in spans:
        if b > char_pos:
            return (a, b)
    return None


def _highlight_after_removal(
    cleaned: str, clean_spans: list[tuple[int, int]], insert_at: int
) -> tuple[int, int]:
    if not clean_spans:
        return (0, min(1, len(cleaned)))
    pos = max(0, min(insert_at, len(cleaned)))
    nxt = _first_word_span_at_or_after(clean_spans, pos)
    if nxt is not None:
        return nxt
    return clean_spans[-1]


def build_filler_review_changes(original_text: str, cleaned_text: str) -> list[FillerReviewChange]:
    """
    Local diff: align word tokens and surface deletions/replacements that match
    known filler phrases (FILLER_TERMS). No network calls.
    """
    orig = original_text or ""
    cleaned = cleaned_text or ""
    if not orig.strip() or not cleaned.strip():
        return []

    orig_words, orig_spans = _word_tokens(orig)
    clean_words, clean_spans = _word_tokens(cleaned)
    if not orig_words or not clean_words:
        return []

    matcher = SequenceMatcher(a=orig_words, b=clean_words, autojunk=False)
    raw: list[FillerReviewChange] = []
    rid = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal" or tag == "insert":
            continue
        if tag not in ("delete", "replace"):
            continue
        subs = _iter_filler_subspans(orig_words, i1, i2)
        if not subs:
            continue

        if j1 < len(clean_spans):
            insert_at = clean_spans[j1][0]
        else:
            insert_at = len(cleaned)

        for si1, si2, key in subs:
            removed_tokens = orig_words[si1:si2]
            removed_text = " ".join(removed_tokens).strip()
            if not removed_text:
                continue

            start = orig_spans[si1][0]
            end = orig_spans[si2 - 1][1]
            anchor = orig_spans[si1][0]

            o_lo, o_hi = _context_window_bounds(orig, (start + end) // 2)
            osent, o_rel_start, o_rel_end = _window_display_and_offsets(orig, o_lo, o_hi, start, end)

            gr = _highlight_after_removal(cleaned, clean_spans, insert_at)
            c_lo, c_hi_b = _context_window_bounds(cleaned, insert_at)
            abs_green_start, abs_green_end = gr[0], gr[1]
            csent, c_rel_start, c_rel_end = _window_display_and_offsets(
                cleaned, c_lo, c_hi_b, abs_green_start, abs_green_end
            )

            rid += 1
            raw.append(
                FillerReviewChange(
                    change_id=rid,
                    group_key=key,
                    label=f'"{key}" removed',
                    removed_text=removed_text,
                    insert_char_cleaned=insert_at,
                    orig_anchor_start=anchor,
                    orig_sentence=osent,
                    orig_highlight_start=max(0, min(len(osent), o_rel_start)),
                    orig_highlight_end=max(0, min(len(osent), o_rel_end)),
                    clean_sentence=csent,
                    clean_highlight_start=max(0, min(len(csent), c_rel_start)),
                    clean_highlight_end=max(0, min(len(csent), c_rel_end)),
                )
            )

    seen: set[tuple[int, str]] = set()
    deduped: list[FillerReviewChange] = []
    for ch in sorted(raw, key=lambda x: (x.orig_anchor_start, x.change_id)):
        k = (ch.orig_anchor_start, ch.removed_text.lower())
        if k in seen:
            continue
        seen.add(k)
        deduped.append(ch)

    return [
        FillerReviewChange(
            change_id=i + 1,
            group_key=c.group_key,
            label=c.label,
            removed_text=c.removed_text,
            insert_char_cleaned=c.insert_char_cleaned,
            orig_anchor_start=c.orig_anchor_start,
            orig_sentence=c.orig_sentence,
            orig_highlight_start=c.orig_highlight_start,
            orig_highlight_end=c.orig_highlight_end,
            clean_sentence=c.clean_sentence,
            clean_highlight_start=c.clean_highlight_start,
            clean_highlight_end=c.clean_highlight_end,
        )
        for i, c in enumerate(deduped)
    ]


def _insert_filler_at(out: str, pos: int, phrase: str) -> str:
    pos = max(0, min(pos, len(out)))
    core = phrase
    lead = ""
    if pos > 0 and core and core[0].isalnum() and out[pos - 1].isalnum():
        lead = " "
    trail = ""
    if pos < len(out) and core and core[-1].isalnum() and out[pos].isalnum():
        trail = " "
    return out[:pos] + lead + core + trail + out[pos:]


def apply_restores(base_cleaned: str, changes: list[FillerReviewChange], restore_ids: set[int]) -> str:
    """Re-insert removed filler phrases left-to-right so offsets stay consistent."""
    if not restore_ids:
        return base_cleaned
    active = [c for c in changes if c.change_id in restore_ids]
    active.sort(key=lambda c: (c.insert_char_cleaned, c.orig_anchor_start))
    out = base_cleaned
    offset = 0
    for c in active:
        pos = c.insert_char_cleaned + offset
        before_len = len(out)
        out = _insert_filler_at(out, pos, c.removed_text)
        offset += len(out) - before_len
    return out
