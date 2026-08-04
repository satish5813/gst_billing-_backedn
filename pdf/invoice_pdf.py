from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from models import Document
from services.gst import amount_in_words, indian_currency


NAVY = colors.HexColor("#17324D")
TEAL = colors.HexColor("#168C8C")
PALE = colors.HexColor("#EFF5F7")
LINE = colors.HexColor("#CDD9DF")


def _page(canvas, doc) -> None:
    canvas.saveState()
    canvas.setStrokeColor(LINE)
    canvas.line(15 * mm, 13 * mm, 195 * mm, 13 * mm)
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#60727C"))
    canvas.drawString(15 * mm, 8 * mm, "Computer generated business document")
    canvas.drawRightString(195 * mm, 8 * mm, f"Page {doc.page}")
    canvas.restoreState()


def _money(value: Decimal) -> str:
    return indian_currency(value)


def generate_invoice_pdf(document: Document, output_folder: str) -> Path:
    folder = Path(output_folder)
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / f"{document.document_number.replace('/', '-')}.pdf"
    styles = getSampleStyleSheet()
    normal = ParagraphStyle(
        "InvoiceNormal", parent=styles["BodyText"], fontName="Helvetica",
        fontSize=8.5, leading=11, textColor=colors.HexColor("#24343D")
    )
    small = ParagraphStyle("InvoiceSmall", parent=normal, fontSize=7.5, leading=9)
    right = ParagraphStyle("InvoiceRight", parent=normal, alignment=TA_RIGHT)
    doc = SimpleDocTemplate(
        str(output), pagesize=A4, rightMargin=15 * mm, leftMargin=15 * mm,
        topMargin=14 * mm, bottomMargin=18 * mm, title=document.document_number
    )
    story: list = []
    company = document.company
    customer = document.customer
    logo = ""
    if company.logo_path and Path(company.logo_path).exists():
        logo = Image(company.logo_path, width=30 * mm, height=18 * mm, kind="proportional")
    company_text = "<br/>".join(
        filter(
            None,
            [
                f"<b><font size='15' color='#17324D'>{company.name}</font></b>",
                company.address_line1,
                company.address_line2,
                f"{company.city}, {company.state} - {company.pin_code}".strip(" ,-"),
                f"GSTIN: {company.gstin}" if company.gstin else "",
                " | ".join(filter(None, [company.phone, company.email])),
            ],
        )
    )
    is_gst = document.tax_mode != "NON_GST"
    title = {
        "Quotation": "QUOTATION",
        "Proforma": "PROFORMA INVOICE",
        "Invoice": "TAX INVOICE" if is_gst else "INVOICE",
    }[document.document_type]
    title_text = f"<b>{title}</b>"
    if not is_gst:
        title_text += "<br/><font size='7' color='#60727C'>GST NOT CHARGED</font>"
    header = Table(
        [[logo, Paragraph(company_text, normal), Paragraph(title_text, right)]],
        colWidths=[33 * mm, 100 * mm, 47 * mm],
    )
    header.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (-1, 0), (-1, 0), "RIGHT"),
                ("LINEBELOW", (0, 0), (-1, -1), 1.5, TEAL),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story.extend([header, Spacer(1, 4 * mm)])

    info = [
        [Paragraph("<b>Document No.</b>", small), document.document_number,
         Paragraph("<b>Date</b>", small), document.document_date.strftime("%d-%m-%Y")],
        [Paragraph("<b>Reference / PO</b>", small), document.reference_number or "-",
         Paragraph("<b>Due Date</b>", small), document.due_date.strftime("%d-%m-%Y") if document.due_date else "-"],
    ]
    info_table = Table(info, colWidths=[28 * mm, 62 * mm, 23 * mm, 67 * mm])
    info_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), PALE), ("BACKGROUND", (2, 0), (2, -1), PALE),
        ("GRID", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("FONT", (0, 0), (-1, -1), "Helvetica", 8), ("PADDING", (0, 0), (-1, -1), 5),
    ]))
    story.extend([info_table, Spacer(1, 3 * mm)])

    bill = "<b>BILL TO</b><br/>" + "<br/>".join(filter(None, [
        customer.name, document.billing_address,
        f"GSTIN: {customer.gstin}" if customer.gstin else "Unregistered",
        f"State: {customer.state} ({customer.state_code})",
    ]))
    ship = "<b>SHIP TO</b><br/>" + "<br/>".join(filter(None, [
        customer.name, document.shipping_address,
        f"State: {customer.state} ({document.place_of_supply_code})",
    ]))
    address_table = Table(
        [[Paragraph(bill, normal), Paragraph(ship, normal)]], colWidths=[90 * mm, 90 * mm]
    )
    address_table.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.5, LINE),
        ("BACKGROUND", (0, 0), (-1, -1), colors.white), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("PADDING", (0, 0), (-1, -1), 7),
    ]))
    story.extend([address_table, Spacer(1, 4 * mm)])

    has_discount = any(Decimal(str(item.discount_amount)) != 0 for item in document.items)
    headers = ["#", "Description", "HSN/SAC", "Qty", "Unit", "Rate"]
    widths = [6, 42 if is_gst else 69, 16, 11, 10, 18]
    if has_discount:
        headers.append("Discount")
        widths.append(15)
    headers.append("Taxable")
    widths.append(20)
    if is_gst:
        headers.append("GST %")
        widths.append(12)
    headers.append("Total")
    widths.append(22)
    rows = [headers]
    for index, item in enumerate(document.items, 1):
        row = [
            str(index), Paragraph(item.description, small), item.hsn_sac,
            f"{item.quantity:g}", item.unit, _money(item.rate),
        ]
        if has_discount:
            row.append(_money(item.discount_amount))
        row.append(_money(item.taxable_value))
        if is_gst:
            row.append(f"{item.gst_rate:g}")
        row.append(_money(item.total))
        rows.append(row)
    items = Table(rows, colWidths=[w * mm for w in widths], repeatRows=1)
    item_style = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("GRID", (0, 0), (-1, -1), 0.35, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (2, 1), (-1, -1), "RIGHT"), ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("PADDING", (0, 0), (-1, -1), 4),
    ]
    for row_number in range(2, len(rows), 2):
        item_style.append(("BACKGROUND", (0, row_number), (-1, row_number), PALE))
    items.setStyle(TableStyle(item_style))
    story.extend([items, Spacer(1, 4 * mm)])

    if is_gst:
        buckets: dict[Decimal, list[Decimal]] = defaultdict(lambda: [Decimal("0")] * 4)
        for item in document.items:
            row = buckets[Decimal(str(item.gst_rate))]
            row[0] += item.taxable_value
            row[1] += item.cgst
            row[2] += item.sgst
            row[3] += item.igst
        tax_rows = [["GST Rate", "Taxable Value", "CGST", "SGST", "IGST"]]
        for rate, values in sorted(buckets.items()):
            tax_rows.append([f"{rate:g}%", *[_money(value) for value in values]])
        tax_table = Table(tax_rows, colWidths=[20 * mm, 28 * mm, 22 * mm, 22 * mm, 22 * mm])
        tax_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), TEAL), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("GRID", (0, 0), (-1, -1), 0.35, LINE), ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
            ("PADDING", (0, 0), (-1, -1), 4),
        ]))
    else:
        tax_table = Paragraph(
            "<b>NON-GST INVOICE</b><br/>No GST has been charged on this document.",
            normal,
        )
    totals_rows = [
        ["Subtotal", _money(document.subtotal)],
        ["Discount", _money(document.total_discount)],
        ["Taxable" if is_gst else "Net amount", _money(document.taxable_amount)],
    ]
    if is_gst:
        totals_rows.extend([
            ["CGST", _money(document.cgst)],
            ["SGST", _money(document.sgst)],
            ["IGST", _money(document.igst)],
        ])
    totals_rows.extend([
        ["Round off", _money(document.round_off)],
        ["GRAND TOTAL", _money(document.grand_total)],
    ])
    totals = Table(totals_rows, colWidths=[32 * mm, 34 * mm])
    totals.setStyle(TableStyle([
        ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("FONT", (0, 0), (-1, -2), "Helvetica", 8),
        ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9),
        ("BACKGROUND", (0, -1), (-1, -1), NAVY), ("TEXTCOLOR", (0, -1), (-1, -1), colors.white),
        ("LINEABOVE", (0, 0), (-1, 0), 0.5, LINE), ("LINEBELOW", (0, -2), (-1, -2), 0.5, LINE),
        ("PADDING", (0, 0), (-1, -1), 3),
    ]))
    summary = Table([[tax_table, totals]], colWidths=[114 * mm, 66 * mm])
    summary.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.extend([
        summary, Spacer(1, 3 * mm),
        Paragraph(f"<b>Amount in words:</b> {amount_in_words(document.grand_total)}", normal),
        Spacer(1, 4 * mm),
    ])
    footer_left = "<br/>".join(filter(None, [
        "<b>Bank Details</b>", company.bank_name,
        f"A/C: {company.account_number}" if company.account_number else "",
        f"IFSC: {company.ifsc} | Branch: {company.branch}" if company.ifsc else "",
        f"UPI: {company.upi_id}" if company.upi_id else "",
    ]))
    footer_mid = f"<b>Terms & Conditions</b><br/>{document.terms or '-'}"
    signature = f"<b>For {company.name}</b><br/><br/><br/>Authorised Signatory"
    footer = Table(
        [[Paragraph(footer_left, small), Paragraph(footer_mid, small), Paragraph(signature, right)]],
        colWidths=[55 * mm, 75 * mm, 50 * mm],
    )
    footer.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.4, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(KeepTogether(footer))
    doc.build(story, onFirstPage=_page, onLaterPages=_page)
    return output
