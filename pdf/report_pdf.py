from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Callable

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from models import Company
from services.gst import indian_currency


NAVY = colors.HexColor("#17324D")
TEAL = colors.HexColor("#168C8C")
INK = colors.HexColor("#24343D")
MUTED = colors.HexColor("#60727C")
PALE = colors.HexColor("#EFF5F7")
PALE_TEAL = colors.HexColor("#E7F5F4")
LINE = colors.HexColor("#D5E0E4")
WHITE = colors.white
CURRENCY_WORDS = ("taxable", "cgst", "sgst", "igst", "total", "amount", "paid", "outstanding", "balance", "sales", "purchase")


def _is_currency_header(header: str) -> bool:
    label = header.strip().lower()
    return any(word in label for word in CURRENCY_WORDS) and "rate" not in label


def _display_value(value: object, header: str) -> str:
    if value is None:
        return "-"
    if isinstance(value, datetime):
        return value.strftime("%d %b %Y")
    if isinstance(value, date):
        return value.strftime("%d %b %Y")
    if isinstance(value, Decimal):
        if "rate" in header.lower():
            return f"{value:g}%"
        return indian_currency(value)
    return str(value)


def _summary_cards(headers: list[str], rows: list[list]) -> list[tuple[str, str]]:
    cards: list[tuple[str, str]] = [("RECORDS", f"{len(rows):,}")]
    preferred = ("total", "taxable", "cgst", "sgst", "igst", "amount", "outstanding")
    chosen: list[int] = []
    for token in preferred:
        for index, header in enumerate(headers):
            if index not in chosen and token == header.strip().lower() and _is_currency_header(header):
                chosen.append(index)
                break
        if len(chosen) == 3:
            break
    for index in chosen:
        total = sum(
            (Decimal(str(row[index])) for row in rows if isinstance(row[index], (Decimal, int, float))),
            Decimal("0"),
        )
        cards.append((headers[index].upper(), f"INR {indian_currency(total)}"))
    return cards


def _column_widths(headers: list[str], rows: list[list], available: float) -> list[float]:
    weights: list[float] = []
    for index, header in enumerate(headers):
        samples = [str(row[index] or "") for row in rows[:50] if index < len(row)]
        longest = max([len(header), *(len(sample) for sample in samples)], default=len(header))
        if _is_currency_header(header):
            weight = max(11, min(longest, 15))
        elif "date" in header.lower():
            weight = 11
        elif "status" in header.lower():
            weight = 11
        else:
            weight = max(10, min(longest, 24))
        weights.append(float(weight))
    scale = available / max(sum(weights), 1)
    return [weight * scale for weight in weights]


def _safe_logo(company: Company) -> Path | None:
    if not company.logo_path:
        return None
    path = Path(company.logo_path)
    return path if path.is_file() else None


class NumberedCanvas(Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict] = []

    def showPage(self) -> None:
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        page_count = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            width, _height = self._pagesize
            self.saveState()
            self.setFont("Helvetica-Bold", 7.5)
            self.setFillColor(MUTED)
            self.drawRightString(width - 14 * mm, 8.2 * mm, f"PAGE {self._pageNumber} OF {page_count}")
            self.restoreState()
            Canvas.showPage(self)
        Canvas.save(self)


def _page_chrome(
    company: Company,
    title: str,
    period: tuple[date, date],
    generated_at: datetime,
) -> Callable:
    logo = _safe_logo(company)
    address = ", ".join(
        part for part in (company.address_line1, company.address_line2, company.city, company.state, company.pin_code) if part
    )
    registration = "  |  ".join(
        part for part in (
            f"GSTIN: {company.gstin}" if company.gstin else "GSTIN: Not provided",
            company.phone,
            company.email,
        ) if part
    )

    def draw(canvas: Canvas, doc) -> None:
        width, height = doc.pagesize
        canvas.saveState()
        canvas.setFillColor(NAVY)
        canvas.rect(0, height - 5 * mm, width, 5 * mm, stroke=0, fill=1)
        canvas.setFillColor(TEAL)
        canvas.rect(0, height - 6.3 * mm, width, 1.3 * mm, stroke=0, fill=1)

        logo_left = 14 * mm
        logo_bottom = height - 29 * mm
        text_left = 14 * mm
        if logo:
            try:
                canvas.drawImage(
                    ImageReader(str(logo)), logo_left, logo_bottom,
                    width=19 * mm, height=19 * mm, preserveAspectRatio=True,
                    anchor="c", mask="auto",
                )
                text_left = 38 * mm
            except Exception:
                text_left = 14 * mm

        canvas.setFillColor(NAVY)
        canvas.setFont("Helvetica-Bold", 15)
        canvas.drawString(text_left, height - 14 * mm, company.name[:55])
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 7.5)
        if address:
            canvas.drawString(text_left, height - 19 * mm, address[:105])
        canvas.drawString(text_left, height - 23.5 * mm, registration[:115])

        canvas.setFillColor(NAVY)
        canvas.setFont("Helvetica-Bold", 13)
        canvas.drawRightString(width - 14 * mm, height - 14 * mm, title.upper()[:42])
        canvas.setFillColor(TEAL)
        canvas.setFont("Helvetica-Bold", 8)
        canvas.drawRightString(
            width - 14 * mm,
            height - 20 * mm,
            f"{period[0]:%d %b %Y}  -  {period[1]:%d %b %Y}",
        )
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.6)
        canvas.line(14 * mm, height - 32 * mm, width - 14 * mm, height - 32 * mm)

        canvas.line(14 * mm, 13 * mm, width - 14 * mm, 13 * mm)
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 7.2)
        canvas.drawString(14 * mm, 8.2 * mm, f"Generated {generated_at:%d %b %Y, %I:%M %p}")
        canvas.drawCentredString(width / 2, 8.2 * mm, "CONFIDENTIAL BUSINESS REPORT")
        canvas.restoreState()

    return draw


def generate_report_pdf(
    company: Company,
    title: str,
    period: tuple[date, date],
    headers: list[str],
    rows: list[list],
    output_folder: str,
) -> Path:
    folder = Path(output_folder)
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / f"{title.lower().replace(' ', '_')}_{period[0]}_{period[1]}.pdf"
    page_size = landscape(A4) if len(headers) > 7 else A4
    generated_at = datetime.now()
    doc = SimpleDocTemplate(
        str(output),
        pagesize=page_size,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=38 * mm,
        bottomMargin=18 * mm,
        title=f"{company.name} - {title}",
        author=company.name,
        subject=f"{title}: {period[0]} to {period[1]}",
    )
    styles = getSampleStyleSheet()
    small = ParagraphStyle(
        "ReportSmall", parent=styles["BodyText"], fontName="Helvetica",
        fontSize=7.2, leading=9, textColor=INK,
    )
    small_right = ParagraphStyle("ReportSmallRight", parent=small, alignment=TA_RIGHT)
    header_style = ParagraphStyle(
        "ReportHeader", parent=small, fontName="Helvetica-Bold",
        fontSize=7.2, leading=8.5, textColor=WHITE, alignment=TA_CENTER,
    )
    total_style = ParagraphStyle(
        "ReportTotal", parent=small, fontName="Helvetica-Bold", textColor=NAVY,
    )

    story: list = []
    cards = _summary_cards(headers, rows)
    card_width = doc.width / len(cards)
    card_cells = []
    for label, value in cards:
        card = Table(
            [
                [Paragraph(label, ParagraphStyle("CardLabel", parent=small, fontName="Helvetica-Bold", fontSize=6.8, textColor=TEAL))],
                [Paragraph(value, ParagraphStyle("CardValue", parent=small, fontName="Helvetica-Bold", fontSize=11, leading=13, textColor=NAVY))],
            ],
            colWidths=[card_width - 3 * mm],
        )
        card.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), PALE_TEAL),
            ("BOX", (0, 0), (-1, -1), 0.45, colors.HexColor("#BFD9D7")),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, 0), 6),
            ("BOTTOMPADDING", (0, -1), (-1, -1), 7),
        ]))
        card_cells.append(card)
    cards_table = Table([card_cells], colWidths=[card_width] * len(cards))
    cards_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3 * mm),
    ]))
    story.extend([cards_table, Spacer(1, 5 * mm)])

    currency_columns = {index for index, header in enumerate(headers) if _is_currency_header(header)}
    table_data: list[list] = [[Paragraph(header.upper(), header_style) for header in headers]]
    if rows:
        for row in rows:
            formatted = []
            for index, header in enumerate(headers):
                value = row[index] if index < len(row) else None
                style = small_right if index in currency_columns or isinstance(value, (Decimal, int, float)) else small
                formatted.append(Paragraph(_display_value(value, header), style))
            table_data.append(formatted)
    else:
        empty = [Paragraph("No records found for the selected period.", small)] + [""] * (len(headers) - 1)
        table_data.append(empty)

    totals_row = []
    for index, header in enumerate(headers):
        if index == 0:
            totals_row.append(Paragraph("REPORT TOTAL", total_style))
        elif index in currency_columns:
            value = sum(
                (Decimal(str(row[index])) for row in rows if isinstance(row[index], (Decimal, int, float))),
                Decimal("0"),
            )
            totals_row.append(Paragraph(indian_currency(value), ParagraphStyle("TotalRight", parent=total_style, alignment=TA_RIGHT)))
        else:
            totals_row.append("")
    table_data.append(totals_row)

    table = Table(
        table_data,
        colWidths=_column_widths(headers, rows, doc.width),
        repeatRows=1,
        hAlign="LEFT",
    )
    last_row = len(table_data) - 1
    table_style = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, 0), 7),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 7),
        ("LEFTPADDING", (0, 1), (-1, -2), 5),
        ("RIGHTPADDING", (0, 1), (-1, -2), 5),
        ("TOPPADDING", (0, 1), (-1, -2), 5),
        ("BOTTOMPADDING", (0, 1), (-1, -2), 5),
        ("LINEBELOW", (0, 1), (-1, -2), 0.35, LINE),
        ("BACKGROUND", (0, last_row), (-1, last_row), PALE_TEAL),
        ("LINEABOVE", (0, last_row), (-1, last_row), 0.8, TEAL),
        ("TOPPADDING", (0, last_row), (-1, last_row), 7),
        ("BOTTOMPADDING", (0, last_row), (-1, last_row), 7),
        ("LEFTPADDING", (0, last_row), (-1, last_row), 5),
        ("RIGHTPADDING", (0, last_row), (-1, last_row), 5),
    ]
    if not rows:
        table_style.extend([
            ("SPAN", (0, 1), (-1, 1)),
            ("ALIGN", (0, 1), (-1, 1), "CENTER"),
            ("BACKGROUND", (0, 1), (-1, 1), PALE),
            ("TOPPADDING", (0, 1), (-1, 1), 9),
            ("BOTTOMPADDING", (0, 1), (-1, 1), 9),
        ])
    for row_index in range(2, last_row, 2):
        table_style.append(("BACKGROUND", (0, row_index), (-1, row_index), PALE))
    table.setStyle(TableStyle(table_style))
    story.append(table)

    chrome = _page_chrome(company, title, period, generated_at)
    doc.build(story, onFirstPage=chrome, onLaterPages=chrome, canvasmaker=NumberedCanvas)
    return output
