from __future__ import annotations

import re
from pathlib import Path


def extract_text(path: str) -> str:
    p = Path(path)
    suffix = p.suffix.lower()

    if suffix == ".txt":
        return p.read_text(encoding="utf-8", errors="replace")
    if suffix == ".vtt":
        return _extract_vtt(p)
    if suffix == ".docx":
        return _extract_docx(p)
    if suffix == ".pdf":
        return _extract_pdf(p)

    raise ValueError(f"Unsupported file type: {suffix}")


_VTT_TIMESTAMP_RE = re.compile(
    r"^\s*(\d{1,2}:)?\d{2}:\d{2}\.\d{3}\s+-->\s+(\d{1,2}:)?\d{2}:\d{2}\.\d{3}",
    re.IGNORECASE,
)


def _extract_vtt(p: Path) -> str:
    raw = p.read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines()
    out: list[str] = []
    for line in lines:
        s = line.strip("\ufeff").rstrip()
        if not s:
            out.append("")
            continue
        if s.upper() == "WEBVTT":
            continue
        if _VTT_TIMESTAMP_RE.match(s):
            continue
        if re.fullmatch(r"\d+", s):
            # cue index
            continue
        if s.upper().startswith("NOTE"):
            continue
        if s.upper().startswith("STYLE"):
            continue
        if s.upper().startswith("REGION"):
            continue
        out.append(s)
    return "\n".join(out).strip()


def _extract_docx(p: Path) -> str:
    try:
        from docx import Document  # type: ignore
    except Exception as e:
        raise RuntimeError("python-docx is required to read .docx files") from e

    doc = Document(str(p))
    parts: list[str] = []
    for para in doc.paragraphs:
        if para.text is not None:
            parts.append(para.text)
    return "\n".join(parts).strip()


def _extract_pdf(p: Path) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception as e:
        raise RuntimeError("pypdf is required to read .pdf files") from e

    reader = PdfReader(str(p))
    parts: list[str] = []
    for page in reader.pages:
        text = page.extract_text() or ""
        parts.append(text)
    return "\n\n".join(parts).strip()

