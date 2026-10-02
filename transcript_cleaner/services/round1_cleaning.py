from __future__ import annotations

from dataclasses import dataclass

from transcript_cleaner.config import (
    CLEANING_LEVELS,
    DEFAULT_CLEANING_LEVEL,
    DEFAULT_TRANSCRIPTION_SOURCE,
    TRANSCRIPTION_SOURCES,
)
from transcript_cleaner.services.custom_terms import CustomTerms


@dataclass(frozen=True)
class Round1Prompt:
    system: str
    user: str


def build_round1_prompt(
    raw_text: str,
    custom_terms: CustomTerms,
    cleaning_level: str = DEFAULT_CLEANING_LEVEL,
    transcription_source: str = DEFAULT_TRANSCRIPTION_SOURCE,
    interviewer_name: str = "",
    participant_name: str = "",
    interview_context: str = "",
) -> Round1Prompt:
    mapping = custom_terms.normalized().mapping
    mapping_lines = "\n".join([f'- "{k}" -> "{v}"' for k, v in sorted(mapping.items())])
    mapping_block = mapping_lines if mapping_lines else "(none)"
    selected_level = cleaning_level if cleaning_level in CLEANING_LEVELS else DEFAULT_CLEANING_LEVEL
    source = transcription_source if transcription_source in TRANSCRIPTION_SOURCES else DEFAULT_TRANSCRIPTION_SOURCE
    interviewer = interviewer_name.strip()
    participant = participant_name.strip()
    context = interview_context.strip()

    other_base_rules = ""
    other_minimal_overlay = ""
    other_orthographic_overlay = ""
    other_polished_overlay = ""
    if source == "Other":
        context_line = f"- Interview context: {context}" if context else "- Interview context: (not provided)"
        other_base_rules = f"""
- This transcript was produced by a third-party transcription service that frequently makes speaker attribution errors.
- The interview is a two-person conversation between {interviewer} and {participant}.
- Every spoken word in the transcript must be preserved in the output, from the very first spoken word to the very last.
- The only text you may remove is metadata artifacts produced by the transcription service: the date/time header line, the SUMMARY KEYWORDS block, the SPEAKERS block, and inline timestamps.
- Everything else must be kept, including technical difficulties at the start of a recording, small talk, interviewer audio checks, introductions, and any other content that may seem off-topic.
- You are cleaning the transcript, not editing its content; you have no authority to decide what is or is not important enough to include.
- Use conversational context to determine who is actually speaking at each point — consider question and answer patterns, topic continuity, pronoun shifts, sentence length, and conversational flow.
- Re-attribute speaker turns accordingly.
- The interviewer ({interviewer}) typically asks questions and makes shorter interjections.
- The participant ({participant}) typically gives longer answers.
- Incorrect paragraph breaks where one speaker's turn was split into multiple paragraphs should be merged.
- Conversely, if a paragraph contains what is clearly a speaker change mid-paragraph, split it into two separate turns with the correct speaker labels.
- Standardize all speaker labels to the format: Speaker Name: Text.
{context_line}
"""
        other_minimal_overlay = """
- For this non-Zoom transcript, only fix speaker attribution and remove formatting artifacts.
- Do not apply any additional cleanup beyond those non-Zoom corrections.
"""
        other_orthographic_overlay = """
- For this non-Zoom transcript, fix speaker attribution and merge/split turns correctly.
- Preserve all spoken words including fillers and repetitions.
- Mark false starts with a dash.
- Keep back-channels as their own turns.
"""
        other_polished_overlay = """
- For this non-Zoom transcript, fix speaker attribution and merge/split turns correctly before polished cleanup.
"""
    other_minimal_section = (
        f"- Additional rules for non-Zoom transcripts:\n{other_base_rules}{other_minimal_overlay}" if source == "Other" else ""
    )
    other_orthographic_section = (
        f"- Additional rules for non-Zoom transcripts:\n{other_base_rules}{other_orthographic_overlay}"
        if source == "Other"
        else ""
    )
    other_polished_section = (
        f"- Additional rules for non-Zoom transcripts:\n{other_base_rules}{other_polished_overlay}" if source == "Other" else ""
    )
    zoom_vtt_structure_rules = ""
    if source == "Zoom":
        zoom_vtt_structure_rules = """
- This transcript was pre-processed from Zoom WEBVTT: consecutive cues from the same speaker are already merged into one paragraph per continuous turn (using cue timing and continuation heuristics for short bridge fragments).
- Keep that structure in your output: exactly one speaker label at the start of each merged turn, followed by the full merged text, with a blank line between turns.
- Do not split a speaker's merged paragraph back into cue-sized fragments.
- Only split a paragraph if you detect a clear mid-paragraph speaker change; otherwise preserve one paragraph per speaker turn.
"""
    other_orthographic_merge_rules = """
- Merge fragmented speaker turns from the same speaker into single paragraphs only when they are clearly a continuous sentence or thought.
- Be conservative about merging: only merge consecutive fragments from the same speaker with no interruption from another speaker.
- If fragments appear separated by a genuine pause or a new thought, keep them as separate paragraphs.
- When in doubt, do not merge.
"""
    orthographic_merge_rules_section = zoom_vtt_structure_rules
    if source != "Zoom":
        orthographic_merge_rules_section += other_orthographic_merge_rules

    if source == "Zoom":
        minimal_speaker_turn_rules = """
- Do not merge separate speaker turns (different speakers) into one paragraph.
- Each paragraph is already one full speaker turn from the VTT merge; keep one speaker label per paragraph and do not split a turn back into cue-sized fragments.
"""
    else:
        minimal_speaker_turn_rules = """
- Do not merge speaker turns.
- Each speaker fragment should remain as its own separate paragraph with the speaker label.
"""

    polished_merge_fragment_rule = (
        "- Merge fragmented speech: combine all consecutive lines by the same speaker into flowing paragraphs."
        if source != "Zoom"
        else ""
    )
    polished_cleanup_rule = (
        "- Preserve every spoken word in order; do not delete spoken content based on relevance or importance."
        if source == "Other"
        else '- Remove excessive filler words like "um" and "uh", but keep some "you know" to preserve natural rhythm.'
    )

    system = (
        "You are a transcript-cleaning assistant. You MUST preserve speaker labels exactly "
        "as they appear. Do not invent new speakers or rename speaker IDs."
    )
    if source == "Other":
        system = "You are a transcript-cleaning assistant."

    if selected_level == "Minimal":
        user = f"""Clean this interview transcript using Minimal cleaning.

Rules:
- Remove the WEBVTT header, sequence numbers, and timestamps.
- Keep all speaker names/labels EXACTLY as they appear (do not change names or IDs).
- Apply these custom term corrections:
{mapping_block}
{other_minimal_section}{zoom_vtt_structure_rules}
- Fix transcription software errors only where a word is clearly wrong due to mishearing.
{minimal_speaker_turn_rules}
- Do not remove or reduce any words.
- Do not fix grammar.
- Do not change punctuation.
- Do not remove fillers.
- Preserve every spoken word exactly as transcribed, including repetitions, false starts, and incomplete sentences.
- Output MUST use this format:
  - Each paragraph starts with: SpeakerLabel: <paragraph text>
  - Add a blank line between different speakers.
  - Do not add any other headers or commentary.

Transcript:
\"\"\"
{raw_text}
\"\"\"
"""
    elif selected_level == "Orthographic":
        user = f"""Clean this interview transcript using Orthographic cleaning.

Rules:
- Remove the WEBVTT header, sequence numbers, and timestamps.
- Keep all speaker names/labels EXACTLY as they appear (do not change names or IDs).
- Apply these custom term corrections:
{mapping_block}
{other_orthographic_section}{orthographic_merge_rules_section}
- Preserve every spoken word including all fillers (um, uh, like, you know, I mean), false starts, repetitions, doubled words, and stutters exactly as transcribed.
- Do not remove, reduce, or smooth any spoken content whatsoever.
- Mark cutoffs in speech with a dash (example: "I was thin- thinking").
- If a word is clearly cut off mid-syllable, add a dash at the cutoff point (example: "work first, st and then" -> "work first, st- and then").
- Do not remove or rewrite false starts.
- Mark long pauses with (pause).
- Keep all interviewer back-channel responses (mm-hm, yeah, right, uh-huh) as their own separate speaker turns; do not merge them into adjacent paragraphs.
- Fix transcription errors only where a word is clearly wrong due to mishearing.
- Standardize capitalization of proper nouns and speaker labels.
- Capitalize proper nouns and named organizations consistently throughout the entire transcript.
- Apply custom dictionary corrections first, then ensure those corrected forms keep the same capitalization every time they appear.
- Do not remove any spoken content.
- Do not smooth grammar.
- Do not rewrite sentences.
- Output MUST use this format:
  - Each paragraph starts with: SpeakerLabel: <paragraph text>
  - Add a blank line between different speakers.
  - Do not add any other headers or commentary.

Transcript:
\"\"\"
{raw_text}
\"\"\"
"""
    else:
        user = f"""Clean this interview transcript using Round 1 - Basic Cleaning.

Rules:
- Remove all timestamps and any VTT formatting / cue indices.
- Keep all speaker names/labels EXACTLY as they appear (do not change names or IDs).
{zoom_vtt_structure_rules}{polished_merge_fragment_rule}
- Apply these custom term corrections (case-sensitive where it matters; preserve intended capitalization):
{mapping_block}
{other_polished_section}
- Fix grammar, capitalization, and punctuation.
{polished_cleanup_rule}
- Output MUST use this format:
  - Each paragraph starts with: SpeakerLabel: <paragraph text>
  - Add a blank line between different speakers.
  - Do not add any other headers or commentary.

Transcript:
\"\"\"
{raw_text}
\"\"\"
"""
    return Round1Prompt(system=system, user=user)

