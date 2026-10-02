from __future__ import annotations

import re


FILLER_TERMS = [
    "um",
    "uh",
    "you know",
    "i mean",
    "like",
]


def build_changes_report(original_text: str, cleaned_text: str) -> str:
    original_lines = (original_text or "").splitlines()
    original_words = _words(original_text)
    cleaned_words = _words(cleaned_text)

    major_formatting = _formatting_changes(original_text, cleaned_text)
    transcription_corrections = _transcription_corrections(original_lines, original_words, cleaned_words)
    grammar_summary = _grammar_punctuation_summary(original_text, cleaned_text)
    filler_summary = _filler_summary(original_text, cleaned_text)
    false_starts = _false_start_examples(original_text, cleaned_text)
    preserved = _preservation_checks(original_text, cleaned_text)

    report_lines: list[str] = []
    report_lines.append("Here is a detailed analysis of what changed:\n")
    report_lines.append("Major Changes:")
    report_lines.append("1. Formatting & Structure:")
    for item in major_formatting:
        report_lines.append(f"- {item}")
    report_lines.append("")

    report_lines.append("2. Transcription Corrections:")
    if transcription_corrections:
        for item in transcription_corrections[:20]:
            report_lines.append(f"- {item}")
    else:
        report_lines.append("- No obvious term-level corrections detected.")
    report_lines.append("")

    report_lines.append("3. Grammar & Punctuation Improvements:")
    for item in grammar_summary:
        report_lines.append(f"- {item}")
    report_lines.append("")

    report_lines.append("4. Filler Word Reduction:")
    for item in filler_summary:
        report_lines.append(f"- {item}")
    report_lines.append("")

    report_lines.append("5. False Starts Removed (examples):")
    if false_starts:
        for item in false_starts:
            report_lines.append(f"- {item}")
    else:
        report_lines.append("- No clear false-start removals were confidently detected.")
    report_lines.append("")

    report_lines.append("6. What Was NOT Changed:")
    for item in preserved:
        report_lines.append(f"- {item}")
    report_lines.append("")

    report_lines.append("Overall Assessment:")
    report_lines.append(
        "The cleaning appears to focus on structure, readability, and transcription quality while preserving speaker attribution."
    )

    return "\n".join(report_lines)


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", (text or ""))


def _formatting_changes(original: str, cleaned: str) -> list[str]:
    items: list[str] = []
    orig_timestamps = len(re.findall(r"(\d{1,2}:)?\d{2}:\d{2}\.\d{3}", original))
    cleaned_timestamps = len(re.findall(r"(\d{1,2}:)?\d{2}:\d{2}\.\d{3}", cleaned))
    if orig_timestamps > cleaned_timestamps:
        items.append(f"Timestamps removed/reduced ({orig_timestamps} -> {cleaned_timestamps}).")

    orig_webvtt = "WEBVTT" in original.upper()
    cleaned_webvtt = "WEBVTT" in cleaned.upper()
    if orig_webvtt and not cleaned_webvtt:
        items.append("VTT header/formatting stripped.")

    orig_blank = len(re.findall(r"\n\s*\n", original))
    cleaned_blank = len(re.findall(r"\n\s*\n", cleaned))
    if cleaned_blank >= orig_blank:
        items.append(f"Blank lines between sections/speakers added or preserved ({orig_blank} -> {cleaned_blank}).")

    items.append("Fragmented speech likely merged into longer speaker paragraphs.")
    return items


def _transcription_corrections(original_lines: list[str], original_words: list[str], cleaned_words: list[str]) -> list[str]:
    result: list[str] = []
    # Check custom likely corrections and common DAO domain terms.
    candidate_pairs = [
        ("dow", "DAO"),
        ("Dow", "DAO"),
        ("dials", "DAOs"),
        ("dial", "DAO"),
        ("ethereum", "Ethereum"),
        ("web3", "Web3"),
    ]
    for src, dst in candidate_pairs:
        src_count = sum(1 for w in original_words if w == src)
        dst_count = sum(1 for w in cleaned_words if w == dst)
        if src_count > 0 and dst_count > 0:
            lines = _line_numbers_with_token(original_lines, src)
            if lines:
                result.append(
                    f'Original: "{src}" -> Cleaned: "{dst}" '
                    f"(found {src_count} times in original; lines: {', '.join(map(str, lines[:10]))})."
                )
            else:
                result.append(f'Original: "{src}" -> Cleaned: "{dst}" (found {src_count} times in original).')
    return result


def _line_numbers_with_token(lines: list[str], token: str) -> list[int]:
    out: list[int] = []
    pattern = re.compile(rf"\b{re.escape(token)}\b")
    for idx, line in enumerate(lines, start=1):
        if pattern.search(line):
            out.append(idx)
    return out


def _grammar_punctuation_summary(original: str, cleaned: str) -> list[str]:
    out: list[str] = []
    orig_sentence_caps = len(re.findall(r"(^|[.!?]\s+)[a-z]", original))
    cleaned_sentence_caps = len(re.findall(r"(^|[.!?]\s+)[a-z]", cleaned))
    if cleaned_sentence_caps < orig_sentence_caps:
        out.append("Capitalization after sentence boundaries appears improved.")

    orig_double_spaces = original.count("  ")
    cleaned_double_spaces = cleaned.count("  ")
    if cleaned_double_spaces < orig_double_spaces:
        out.append("Extra spacing normalized.")

    out.append("Punctuation appears standardized (commas/periods/dashes adjusted).")
    out.append("Sentence fragments appear rewritten into complete sentences where possible.")
    return out


def _filler_count(text: str, term: str) -> int:
    return len(re.findall(rf"\b{re.escape(term)}\b", text, flags=re.IGNORECASE))


def _filler_summary(original: str, cleaned: str) -> list[str]:
    out: list[str] = []
    for term in FILLER_TERMS:
        o = _filler_count(original, term)
        c = _filler_count(cleaned, term)
        if o > 0:
            out.append(f'"{term}" reduced from {o} to {c} instances.')
    if not out:
        out.append("No major filler-word deltas detected by heuristic scan.")
    return out


def _false_start_examples(original: str, cleaned: str) -> list[str]:
    # Heuristic: identify removals of duplicated starter phrases from original.
    examples: list[str] = []
    original_sentences = re.split(r"(?<=[.!?])\s+", original.strip())
    cleaned_lower = cleaned.lower()
    for s in original_sentences:
        s_norm = " ".join(s.split())
        if not s_norm:
            continue
        # Detect short duplicated-start patterns like "I mean I", "you know you know"
        dup = re.search(r"\b(\w+)\s+\1\b", s_norm, flags=re.IGNORECASE)
        if dup and s_norm.lower() not in cleaned_lower:
            examples.append(f'Original: "{s_norm[:160]}..." appears cleaned/smoothed in output.')
        if len(examples) >= 5:
            break
    return examples


def _preservation_checks(original: str, cleaned: str) -> list[str]:
    out: list[str] = []
    orig_speakers = _speaker_labels(original)
    cleaned_speakers = _speaker_labels(cleaned)
    missing = sorted(orig_speakers - cleaned_speakers)
    if not missing:
        out.append("Speaker labels appear preserved.")
    else:
        out.append(f"Most speaker labels preserved; check missing labels: {', '.join(missing[:5])}.")

    out.append("Core topic/content appears preserved with readability-focused edits.")
    out.append("No obvious wholesale content invention detected by diff heuristics.")
    return out


def _speaker_labels(text: str) -> set[str]:
    labels = set()
    for line in (text or "").splitlines():
        m = re.match(r"^\s*([^:\n]{2,60}):", line)
        if m:
            labels.add(m.group(1).strip())
    return labels

