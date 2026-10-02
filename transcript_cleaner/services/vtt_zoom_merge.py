from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# Same speaker: merge cues whose gap is at or below this (seconds).
_GAP_MERGE_ALWAYS_SEC = 4.0
# For gaps above _GAP_MERGE_ALWAYS_SEC, still merge if continuation rules match, up to this limit.
_GAP_MERGE_CONTINUATION_MAX_SEC = 14.0
# If the prior cue does not end in sentence punctuation, allow merge up to this gap (seconds).
_GAP_INCOMPLETE_THOUGHT_MAX_SEC = 8.0

_TIMESTAMP_LINE_RE = re.compile(
    r"^\s*((?:\d{1,2}:)?\d{2}:\d{2}\.\d{3})\s+-->\s+((?:\d{1,2}:)?\d{2}:\d{2}\.\d{3})\s*$",
    re.IGNORECASE,
)

_CONTINUATION_PREFIX_RE = re.compile(
    r"(?i)^(and|or|but|because|the|a|an|at|by|to|in|of|on|if|as|is|it|i'|i\b|we\b|you\b|they\b|"
    r"yeah|yes|no|mm|um|uh|oh\b|okay\b|ok\b|you know|basically|just|kind of|sort of|i mean)\b"
)

_STUB_FIRST_WORDS = frozenset(
    {
        "and",
        "or",
        "but",
        "by",
        "the",
        "a",
        "an",
        "to",
        "of",
        "in",
        "on",
        "at",
        "if",
        "as",
        "is",
        "it",
        "i",
        "we",
        "you",
        "they",
        "yeah",
        "yes",
        "no",
        "oh",
        "okay",
        "ok",
        "um",
        "uh",
        "mm",
    }
)


@dataclass(frozen=True)
class _VttCue:
    start_s: float
    end_s: float
    speaker: str
    text: str


def _ts_to_seconds(ts: str) -> float:
    ts = ts.strip()
    parts = ts.split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    raise ValueError(f"Unrecognized VTT timestamp: {ts!r}")


def _split_speaker_line(line: str) -> tuple[str, str] | None:
    if ": " not in line:
        return None
    speaker, text = line.split(": ", 1)
    sp = speaker.strip()
    tx = text.strip()
    if not sp:
        return None
    return sp, tx


def _ends_sentence_terminal(text: str) -> bool:
    t = text.rstrip()
    while t and t[-1] in "\"')]}»":
        t = t[:-1].rstrip()
    if not t:
        return False
    return t[-1] in ".!?"


def _is_continuation_fragment(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    words = t.split()
    if len(words) <= 2:
        return True
    if t[0].islower():
        return True
    if _CONTINUATION_PREFIX_RE.match(t):
        return True
    first = words[0].lower().rstrip(",.;:!?")
    if len(words) <= 4 and len(t) < 40 and first in _STUB_FIRST_WORDS:
        return True
    return False


def _should_merge_same_speaker(prev: _VttCue, nxt: _VttCue) -> bool:
    gap = nxt.start_s - prev.end_s
    if gap <= _GAP_MERGE_ALWAYS_SEC:
        return True
    if gap > _GAP_MERGE_CONTINUATION_MAX_SEC:
        return _is_continuation_fragment(nxt.text) and gap <= 22.0
    if _is_continuation_fragment(nxt.text):
        return True
    if not _ends_sentence_terminal(prev.text) and gap <= _GAP_INCOMPLETE_THOUGHT_MAX_SEC:
        return True
    return False


def _join_fragment_text(a: str, b: str) -> str:
    aa = a.rstrip()
    bb = b.lstrip()
    if not aa:
        return bb
    if not bb:
        return aa
    if aa.endswith("-"):
        return f"{aa}{bb}"
    return f"{aa} {bb}"


def parse_zoom_vtt_cues(raw: str) -> list[_VttCue]:
    lines = raw.splitlines()
    cues: list[_VttCue] = []
    i = 0
    n = len(lines)

    while i < n:
        s = lines[i].strip("\ufeff").rstrip()
        if not s:
            i += 1
            continue
        up = s.upper()
        if up == "WEBVTT" or up.startswith("NOTE") or up.startswith("STYLE") or up.startswith("REGION"):
            i += 1
            continue
        if re.fullmatch(r"\d+", s):
            i += 1
            continue

        m = _TIMESTAMP_LINE_RE.match(s)
        if not m:
            i += 1
            continue

        start_s = _ts_to_seconds(m.group(1))
        end_s = _ts_to_seconds(m.group(2))
        i += 1
        payload: list[str] = []
        while i < n:
            t = lines[i].strip("\ufeff").rstrip()
            if not t:
                break
            if _TIMESTAMP_LINE_RE.match(t) or re.fullmatch(r"\d+", t):
                break
            payload.append(t)
            i += 1

        joined = " ".join(payload).strip()
        if not joined:
            continue
        sp_line = _split_speaker_line(joined)
        if sp_line is None:
            continue
        speaker, text = sp_line
        cues.append(_VttCue(start_s=start_s, end_s=end_s, speaker=speaker, text=text))

    return cues


def merge_zoom_vtt_cues_to_turns(cues: list[_VttCue]) -> list[tuple[str, str]]:
    if not cues:
        return []
    merged: list[tuple[str, str]] = []
    cur_speaker = cues[0].speaker
    cur_start = cues[0].start_s
    cur_end = cues[0].end_s
    cur_text = cues[0].text

    for nxt in cues[1:]:
        if nxt.speaker != cur_speaker:
            merged.append((cur_speaker, cur_text))
            cur_speaker = nxt.speaker
            cur_start = nxt.start_s
            cur_end = nxt.end_s
            cur_text = nxt.text
            continue

        prev_cue = _VttCue(cur_start, cur_end, cur_speaker, cur_text)
        if _should_merge_same_speaker(prev_cue, nxt):
            cur_end = nxt.end_s
            cur_text = _join_fragment_text(cur_text, nxt.text)
        else:
            merged.append((cur_speaker, cur_text))
            cur_speaker = nxt.speaker
            cur_start = nxt.start_s
            cur_end = nxt.end_s
            cur_text = nxt.text

    merged.append((cur_speaker, cur_text))
    return merged


def zoom_vtt_to_merged_plaintext(path: str | Path) -> str:
    """Read a Zoom WEBVTT file and return speaker turns with same-speaker cue fragments merged."""
    p = Path(path)
    raw = p.read_text(encoding="utf-8", errors="replace")
    cues = parse_zoom_vtt_cues(raw)
    turns = merge_zoom_vtt_cues_to_turns(cues)
    blocks = [f"{speaker}: {text}" for speaker, text in turns]
    return "\n\n".join(blocks).strip()


def should_use_zoom_vtt_premerge(path: str | None, transcription_source: str) -> bool:
    if not path:
        return False
    if transcription_source != "Zoom":
        return False
    return Path(path).suffix.lower() == ".vtt"
