from __future__ import annotations

from pathlib import Path


def save_text(path: str, text: str) -> None:
    p = Path(path)
    suffix = p.suffix.lower()

    if suffix == ".txt":
        p.write_text(text, encoding="utf-8")
        return
    if suffix == ".docx":
        _save_docx(p, text)
        return
    if suffix == ".pdf":
        _save_pdf(p, text)
        return

    raise ValueError(f"Unsupported output file type: {suffix}")


def _save_docx(p: Path, text: str) -> None:
    try:
        from docx import Document  # type: ignore
        from docx.shared import Pt  # type: ignore
    except Exception as e:
        raise RuntimeError("python-docx is required to write .docx files") from e

    doc = Document()
    paragraphs = [para.strip() for para in (text or "").split("\n\n") if para.strip()]
    for idx, s in enumerate(paragraphs):
        paragraph = doc.add_paragraph(s)
        paragraph.paragraph_format.line_spacing = 1.15
        paragraph.paragraph_format.space_after = Pt(0)
        # Add a real blank line between speaker paragraphs so spacing remains
        # visible even if Word disables "space after" for same-style paragraphs.
        if idx < len(paragraphs) - 1:
            spacer = doc.add_paragraph("")
            spacer.paragraph_format.line_spacing = 1.0
            spacer.paragraph_format.space_after = Pt(0)
    doc.save(str(p))


def _save_pdf(p: Path, text: str) -> None:
    try:
        from reportlab.lib.pagesizes import LETTER  # type: ignore
        from reportlab.pdfbase.pdfmetrics import stringWidth  # type: ignore
        from reportlab.pdfgen import canvas  # type: ignore
    except Exception as e:
        raise RuntimeError("reportlab is required to write .pdf files") from e

    c = canvas.Canvas(str(p), pagesize=LETTER)
    width, height = LETTER

    margin_x = 54  # 0.75 inch
    margin_y = 54
    y = height - margin_y
    font_name = "Times-Roman"
    font_size = 12
    c.setFont(font_name, font_size)

    max_width = width - 2 * margin_x
    line_height = font_size * 1.35

    def wrap_line(line: str) -> list[str]:
        words = line.split()
        if not words:
            return [""]
        lines: list[str] = []
        current: list[str] = []
        for w in words:
            trial = (" ".join(current + [w])).strip()
            if stringWidth(trial, font_name, font_size) <= max_width or not current:
                current.append(w)
            else:
                lines.append(" ".join(current))
                current = [w]
        if current:
            lines.append(" ".join(current))
        return lines

    for raw_para in (text or "").splitlines():
        for line in wrap_line(raw_para.rstrip()):
            if y <= margin_y:
                c.showPage()
                c.setFont(font_name, font_size)
                y = height - margin_y
            c.drawString(margin_x, y, line)
            y -= line_height

    c.save()

