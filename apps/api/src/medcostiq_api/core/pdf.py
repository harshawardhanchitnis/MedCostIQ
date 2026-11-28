"""PDF rendering: WeasyPrint (HTML/CSS) with a pure-Python fpdf2 fallback.

WeasyPrint needs Pango/HarfBuzz system libraries (present in the Docker image). On hosts without them
(e.g. bare Windows dev boxes) we transparently fall back to fpdf2 using a Unicode TTF font so that the
Indian Rupee sign renders; if no such font exists ``₹`` is written as ``Rs.``.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import structlog

log = structlog.get_logger("medcostiq.pdf")

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
)
BOLD_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
)


@dataclass
class Section:
    heading: str
    paragraphs: list[str] = field(default_factory=list)
    table: list[list[str]] | None = None  # first row = header
    bullets: list[str] = field(default_factory=list)


@dataclass
class PdfDocument:
    title: str
    subtitle: str
    sections: list[Section]
    footer: str = ""
    accent: str = "#4F46E5"


def _to_html(doc: PdfDocument) -> str:
    e = html.escape
    parts = [
        "<html><head><meta charset='utf-8'><style>",
        "@page { size: A4; margin: 18mm 16mm; @bottom-center { content: counter(page) ' / ' counter(pages);"
        " font-size: 8pt; color: #64748b; } }",
        "body { font-family: 'DejaVu Sans', 'Inter', Arial, sans-serif; font-size: 10pt; color: #0f172a; }",
        f"h1 {{ color: {doc.accent}; font-size: 18pt; margin: 0 0 4px; }}",
        ".sub { color: #475569; margin-bottom: 14px; }",
        "h2 { font-size: 12pt; border-bottom: 1px solid #e2e8f0; padding-bottom: 3px; margin-top: 16px; }",
        "table { border-collapse: collapse; width: 100%; margin-top: 6px; font-variant-numeric: tabular-nums; }",
        "th { background: #f1f5f9; text-align: left; } th, td { border: 1px solid #e2e8f0; padding: 4px 6px;"
        " font-size: 9pt; }",
        ".foot { margin-top: 18px; font-size: 8pt; color: #64748b; }",
        "</style></head><body>",
        f"<h1>{e(doc.title)}</h1><div class='sub'>{e(doc.subtitle)}</div>",
    ]
    for s in doc.sections:
        parts.append(f"<h2>{e(s.heading)}</h2>")
        parts.extend(f"<p>{e(p)}</p>" for p in s.paragraphs)
        if s.bullets:
            parts.append("<ul>" + "".join(f"<li>{e(b)}</li>" for b in s.bullets) + "</ul>")
        if s.table:
            head, *rows = s.table
            parts.append("<table><tr>" + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr>")
            parts.extend("<tr>" + "".join(f"<td>{e(c)}</td>" for c in r) + "</tr>" for r in rows)
            parts.append("</table>")
    parts.append(f"<div class='foot'>{e(doc.footer)}</div></body></html>")
    return "".join(parts)


def _render_weasyprint(doc: PdfDocument) -> bytes:
    from weasyprint import HTML  # import inside: raises OSError without Pango

    out: bytes = HTML(string=_to_html(doc)).write_pdf()
    return out


def _first_existing(paths: tuple[str, ...]) -> str | None:
    return next((p for p in paths if Path(p).exists()), None)


def _render_fpdf(doc: PdfDocument) -> bytes:
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.set_margins(16, 16, 16)
    regular, bold = _first_existing(FONT_CANDIDATES), _first_existing(BOLD_CANDIDATES)
    unicode_ok = regular is not None
    if regular:
        pdf.add_font("Body", "", regular)
        pdf.add_font("Body", "B", bold or regular)
        family = "Body"
    else:  # pragma: no cover - only on font-less hosts
        family = "Helvetica"

    def t(s: str) -> str:
        if unicode_ok:
            return s
        return s.replace("₹", "Rs.").encode("latin-1", "replace").decode("latin-1")  # pragma: no cover

    pdf.add_page()
    pdf.set_font(family, "B", 16)
    pdf.set_text_color(79, 70, 229)
    pdf.multi_cell(0, 8, t(doc.title), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(71, 85, 105)
    pdf.set_font(family, "", 9)
    pdf.multi_cell(0, 5, t(doc.subtitle), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(2)
    for s in doc.sections:
        pdf.set_text_color(15, 23, 42)
        pdf.set_font(family, "B", 11)
        pdf.multi_cell(0, 7, t(s.heading), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font(family, "", 9)
        for p in s.paragraphs:
            pdf.multi_cell(0, 5, t(p), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        for b in s.bullets:
            pdf.multi_cell(0, 5, t(f"• {b}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if s.table:
            with pdf.table(text_align="LEFT", line_height=5, first_row_as_headings=True) as table:
                for i, r in enumerate(s.table):
                    row = table.row()
                    for c in r:
                        pdf.set_font(family, "B" if i == 0 else "", 8)
                        row.cell(t(str(c)))
            pdf.set_font(family, "", 9)
        pdf.ln(2)
    if doc.footer:
        pdf.set_text_color(100, 116, 139)
        pdf.set_font(family, "", 7)
        pdf.multi_cell(0, 4, t(doc.footer), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    return bytes(pdf.output())


def render_pdf(doc: PdfDocument) -> tuple[bytes, str]:
    """Return ``(pdf_bytes, engine)`` where engine is ``weasyprint`` or ``fpdf2``."""
    try:
        return _render_weasyprint(doc), "weasyprint"
    except Exception as exc:  # OSError on missing system libs, ImportError, etc.
        log.info("weasyprint_unavailable_fallback_fpdf2", error=type(exc).__name__)
    return _render_fpdf(doc), "fpdf2"


def generated_stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
