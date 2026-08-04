from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from models import Company


NAVY = "17324D"
TEAL = "168C8C"
INK = "24343D"
MUTED = "60727C"
PALE = "EFF5F7"
PALE_TEAL = "E7F5F4"
LINE = "D5E0E4"
WHITE = "FFFFFF"
GREEN = "DDF2E7"
AMBER = "FFF2CC"
RED = "FCE1E1"
MONEY_FORMAT = '#,##0.00;[Red](#,##0.00);-'
CURRENCY_WORDS = ("taxable", "cgst", "sgst", "igst", "total", "amount", "paid", "outstanding", "balance", "sales", "purchase")


def _is_currency_header(header: str) -> bool:
    label = header.strip().lower()
    return any(word in label for word in CURRENCY_WORDS) and "rate" not in label


def _summary_cards(headers: list[str], rows: list[list]) -> list[tuple[str, Decimal | int]]:
    cards: list[tuple[str, Decimal | int]] = [("RECORDS", len(rows))]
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
        cards.append((headers[index].upper(), total))
    return cards


def _set_logo(sheet, company: Company) -> None:
    if not company.logo_path:
        return
    path = Path(company.logo_path)
    if not path.is_file():
        return
    try:
        logo = XLImage(str(path))
        ratio = logo.width / max(logo.height, 1)
        logo.height = 56
        logo.width = min(92, int(56 * ratio))
        sheet.add_image(logo, "A1")
    except Exception:
        return


def export_workbook(
    company: Company,
    title: str,
    period: tuple[date, date],
    sheets: dict[str, tuple[list[str], list[list]]],
    output_folder: str,
) -> Path:
    folder = Path(output_folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{title.lower().replace(' ', '_')}_{period[0]}_{period[1]}.xlsx"
    workbook = Workbook()
    workbook.remove(workbook.active)
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    generated_at = datetime.now()
    thin = Side(style="thin", color=LINE)
    medium_teal = Side(style="medium", color=TEAL)

    for sheet_name, (headers, rows) in sheets.items():
        sheet = workbook.create_sheet(sheet_name[:31])
        column_count = max(len(headers), 6)
        last_column = get_column_letter(column_count)
        sheet.sheet_view.showGridLines = False
        sheet.sheet_view.zoomScale = 90
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.freeze_panes = "A12"
        _set_logo(sheet, company)

        sheet.merge_cells(f"C1:{last_column}1")
        name_cell = sheet["C1"]
        name_cell.value = company.name
        name_cell.font = Font(name="Aptos Display", size=19, bold=True, color=NAVY)
        name_cell.alignment = Alignment(vertical="center")
        sheet.merge_cells(f"C2:{last_column}2")
        address = ", ".join(
            part for part in (company.address_line1, company.address_line2, company.city, company.state, company.pin_code) if part
        )
        identity = "  |  ".join(
            part for part in (
                address,
                f"GSTIN: {company.gstin}" if company.gstin else "GSTIN: Not provided",
                company.phone,
                company.email,
            ) if part
        )
        sheet["C2"] = identity
        sheet["C2"].font = Font(name="Aptos", size=9, color=MUTED)
        sheet["C2"].alignment = Alignment(vertical="center")
        sheet.row_dimensions[1].height = 31
        sheet.row_dimensions[2].height = 24
        sheet.row_dimensions[3].height = 7

        sheet.merge_cells(f"A4:{last_column}4")
        sheet["A4"] = title.upper()
        sheet["A4"].fill = PatternFill("solid", fgColor=NAVY)
        sheet["A4"].font = Font(name="Aptos Display", size=15, bold=True, color=WHITE)
        sheet["A4"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        sheet.row_dimensions[4].height = 30

        split = max(2, column_count // 2)
        split_letter = get_column_letter(split)
        next_letter = get_column_letter(split + 1)
        sheet.merge_cells(f"A5:{split_letter}5")
        sheet["A5"] = f"REPORTING PERIOD   {period[0]:%d %b %Y}  -  {period[1]:%d %b %Y}"
        sheet["A5"].font = Font(name="Aptos", size=9, bold=True, color=TEAL)
        sheet["A5"].alignment = Alignment(vertical="center", indent=1)
        if split < column_count:
            sheet.merge_cells(f"{next_letter}5:{last_column}5")
            sheet[f"{next_letter}5"] = f"Generated {generated_at:%d %b %Y, %I:%M %p}"
            sheet[f"{next_letter}5"].font = Font(name="Aptos", size=9, color=MUTED)
            sheet[f"{next_letter}5"].alignment = Alignment(horizontal="right", vertical="center")
        sheet.row_dimensions[5].height = 22
        sheet.row_dimensions[6].height = 8

        cards = _summary_cards(headers, rows)
        for card_index, (label, value) in enumerate(cards):
            start_col = 1 + (card_index * column_count) // len(cards)
            end_col = ((card_index + 1) * column_count) // len(cards)
            start_letter = get_column_letter(start_col)
            end_letter = get_column_letter(end_col)
            if start_col < end_col:
                sheet.merge_cells(f"{start_letter}7:{end_letter}7")
                sheet.merge_cells(f"{start_letter}8:{end_letter}8")
            label_cell = sheet.cell(7, start_col, label)
            value_cell = sheet.cell(8, start_col, float(value) if isinstance(value, Decimal) else value)
            for row_number in (7, 8):
                for column in range(start_col, end_col + 1):
                    cell = sheet.cell(row_number, column)
                    cell.border = Border(left=thin if column == start_col else Side(), right=thin if column == end_col else Side(), top=thin if row_number == 7 else Side(), bottom=thin if row_number == 8 else Side())
            label_cell.fill = PatternFill("solid", fgColor=TEAL)
            label_cell.font = Font(name="Aptos", size=8, bold=True, color=WHITE)
            label_cell.alignment = Alignment(horizontal="center", vertical="center")
            value_cell.fill = PatternFill("solid", fgColor=PALE_TEAL)
            value_cell.font = Font(name="Aptos Display", size=14, bold=True, color=NAVY)
            value_cell.alignment = Alignment(horizontal="center", vertical="center")
            if isinstance(value, Decimal):
                value_cell.number_format = MONEY_FORMAT
        sheet.row_dimensions[7].height = 20
        sheet.row_dimensions[8].height = 29
        sheet.row_dimensions[9].height = 8

        header_row = 11
        data_start = 12
        for column, header in enumerate(headers, 1):
            cell = sheet.cell(header_row, column, header.upper())
            cell.fill = PatternFill("solid", fgColor=NAVY)
            cell.font = Font(name="Aptos", size=9, bold=True, color=WHITE)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        sheet.row_dimensions[header_row].height = 27

        for row_index, row in enumerate(rows, data_start):
            for column, value in enumerate(row, 1):
                cell = sheet.cell(row_index, column, float(value) if isinstance(value, Decimal) else value)
                cell.font = Font(name="Aptos", size=9, color=INK)
                cell.border = Border(bottom=thin)
                cell.alignment = Alignment(vertical="center")
                header = headers[column - 1]
                if _is_currency_header(header):
                    cell.number_format = MONEY_FORMAT
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif "rate" in header.lower() and isinstance(value, (Decimal, int, float)):
                    cell.number_format = '0.00"%"'
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif isinstance(value, date):
                    cell.number_format = "dd-mmm-yyyy"
                    cell.alignment = Alignment(horizontal="center", vertical="center")
            if row_index % 2 == 0:
                for column in range(1, len(headers) + 1):
                    sheet.cell(row_index, column).fill = PatternFill("solid", fgColor=PALE)
            sheet.row_dimensions[row_index].height = 22

        data_end = max(data_start, data_start + len(rows) - 1)
        total_row = data_start + len(rows) + 1
        sheet.cell(total_row, 1, "REPORT TOTAL")
        sheet.cell(total_row, 1).font = Font(name="Aptos", size=9, bold=True, color=NAVY)
        for column, header in enumerate(headers, 1):
            cell = sheet.cell(total_row, column)
            cell.fill = PatternFill("solid", fgColor=PALE_TEAL)
            cell.border = Border(top=medium_teal, bottom=thin)
            if _is_currency_header(header):
                letter = get_column_letter(column)
                cell.value = f"=SUM({letter}{data_start}:{letter}{data_end})" if rows else 0
                cell.number_format = MONEY_FORMAT
                cell.font = Font(name="Aptos", size=9, bold=True, color=NAVY)
                cell.alignment = Alignment(horizontal="right")
        sheet.row_dimensions[total_row].height = 25

        status_column = next((index for index, header in enumerate(headers, 1) if header.lower() == "status"), None)
        if status_column and rows:
            status_letter = get_column_letter(status_column)
            status_range = f"{status_letter}{data_start}:{status_letter}{data_end}"
            sheet.conditional_formatting.add(status_range, FormulaRule(formula=[f'${status_letter}{data_start}="Paid"'], fill=PatternFill("solid", fgColor=GREEN)))
            sheet.conditional_formatting.add(status_range, FormulaRule(formula=[f'${status_letter}{data_start}="Partially Paid"'], fill=PatternFill("solid", fgColor=AMBER)))
            sheet.conditional_formatting.add(status_range, FormulaRule(formula=[f'${status_letter}{data_start}="Unpaid"'], fill=PatternFill("solid", fgColor=RED)))

        sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(headers))}{max(header_row, data_end)}"
        for column in range(1, len(headers) + 1):
            values = [str(sheet.cell(row, column).value or "") for row in range(header_row, min(sheet.max_row, 250) + 1)]
            width = min(max(11, max(map(len, values), default=0) + 2), 30)
            if _is_currency_header(headers[column - 1]):
                width = max(width, 14)
            sheet.column_dimensions[get_column_letter(column)].width = width
        for column in range(len(headers) + 1, column_count + 1):
            sheet.column_dimensions[get_column_letter(column)].width = 3

        sheet.print_title_rows = f"1:{header_row}"
        sheet.print_area = f"A1:{get_column_letter(len(headers))}{total_row}"
        sheet.page_setup.orientation = "landscape" if len(headers) > 7 else "portrait"
        sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.page_margins.left = 0.25
        sheet.page_margins.right = 0.25
        sheet.page_margins.top = 0.35
        sheet.page_margins.bottom = 0.45
        sheet.oddFooter.left.text = company.name
        sheet.oddFooter.left.size = 8
        sheet.oddFooter.center.text = title
        sheet.oddFooter.center.size = 8
        sheet.oddFooter.right.text = "Page &P of &N"
        sheet.oddFooter.right.size = 8

    workbook.save(path)
    return path
