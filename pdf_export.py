"""
pdf_export.py
-------------
Turns search results into a PDF report. Used by the "Export PDF..." button
on the search screen.

The report has a title, the search that was used, and a table with one row
per plate read: photo, date/time, plate, camera, and (for flagged plates)
the name and notes. Flagged rows are red, as on the search screen.

The PDF itself is made by ReportLab, a free library. You give it a list of
pieces (headings, tables...) and it arranges them onto pages.
"""

import io
import os
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image as Picture
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import database

PHOTO_WIDTH, PHOTO_HEIGHT = 110, 70      # largest photo size, in points (1/72 inch)


def _fonts():
    """Use Windows' Arial, which has accented and many non-English letters.
    Falls back to the PDF's built-in font if Arial isn't there."""
    folder = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    try:
        pdfmetrics.registerFont(TTFont("Arial", str(folder / "arial.ttf")))
        pdfmetrics.registerFont(TTFont("Arial-Bold", str(folder / "arialbd.ttf")))
        return "Arial", "Arial-Bold"
    except Exception:
        return "Helvetica", "Helvetica-Bold"


def _photo(read_id, text_style):
    """The plate photo, shrunk to fit its box in the table."""
    jpeg = database.get_photo(read_id)
    if not jpeg:
        return Paragraph("(no photo)", text_style)
    try:
        picture = Picture.open(io.BytesIO(jpeg)).convert("RGB")
        # Keep enough detail to zoom in, without making the file huge.
        picture.thumbnail((PHOTO_WIDTH * 4, PHOTO_HEIGHT * 4))
        small = io.BytesIO()
        picture.save(small, "JPEG", quality=85)
    except OSError:
        return Paragraph("(photo damaged)", text_style)
    scale = min(PHOTO_WIDTH / picture.width, PHOTO_HEIGHT / picture.height)
    return Image(small, picture.width * scale, picture.height * scale)


def export_pdf(path, rows, search_description: str) -> None:
    """Write the report.

    path               - where to save the PDF
    rows               - results from database.search_reads()
    search_description - the search in words, shown at the top
    """
    font, bold = _fonts()
    normal = ParagraphStyle("normal", fontName=font, fontSize=9, leading=11)
    plate_style = ParagraphStyle("plate", parent=normal, fontName=bold, fontSize=12, leading=14)
    title = ParagraphStyle("title", fontName=bold, fontSize=18, leading=24)

    def text(value, style=normal):
        # escape() stops characters such as < and & in notes from being
        # mistaken for formatting commands.
        return Paragraph(escape(str(value or "")).replace("\n", "<br/>"), style)

    made = datetime.now().strftime("%Y-%m-%d %H:%M")
    flagged = sum(1 for r in rows if r["is_flagged"])
    story = [
        text("License Plate Report", title),
        text(f"Created: {made}"),
        text(f"Search: {search_description}"),
        text(f"Results: {len(rows)} read(s), {flagged} flagged"),
        Spacer(1, 12),
    ]

    table = [["Photo", "Date / Time", "Plate", "Camera", "Flagged", "Name", "Notes"]]
    look = [
        ("FONT", (0, 0), (-1, 0), bold, 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6e6e6")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#b0b0b0")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]
    for number, r in enumerate(rows, start=1):
        camera = f"#{r['camera_number']} {r['camera_description'] or ''}" \
            if r["camera_number"] else "(deleted camera)"
        table.append([
            _photo(r["read_id"], normal), text(r["read_time"]),
            text(r["plate_text"], plate_style), text(camera),
            text("YES" if r["is_flagged"] else ""), text(r["flag_name"]),
            text(r["flag_notes"]),
        ])
        if r["is_flagged"]:
            look.append(("BACKGROUND", (0, number), (-1, number), colors.HexColor("#ffd6d6")))

    # Normally each row stays whole. Only if some notes are too tall for one
    # page (about 400 points) may rows be split across pages.
    too_tall = any(text(r["flag_notes"]).wrap(176, 10000)[1] > 400 for r in rows)

    # repeatRows: show the headings on every page.
    story.append(Table(table, colWidths=[122, 72, 88, 110, 50, 90, 188],
                       repeatRows=1, splitInRow=int(too_tall), style=TableStyle(look)))

    def page_footer(canvas, doc):
        canvas.setFont(font, 8)
        canvas.drawString(36, 20, f"License Plate Report, {made}")
        canvas.drawRightString(landscape(letter)[0] - 36, 20, f"Page {doc.page}")

    # Build in memory first, so a problem can't leave a half-written file.
    finished = io.BytesIO()
    SimpleDocTemplate(
        finished, pagesize=landscape(letter), title="License Plate Report",
        leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=40,
    ).build(story, onFirstPage=page_footer, onLaterPages=page_footer)
    Path(path).write_bytes(finished.getvalue())
