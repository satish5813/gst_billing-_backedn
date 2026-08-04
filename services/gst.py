from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable, Mapping


TWOPLACES = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value: object) -> Decimal:
    return Decimal(str(value or 0)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


@dataclass(slots=True)
class LineInput:
    item_id: int | None
    description: str
    hsn_sac: str
    quantity: Decimal
    unit: str
    rate: Decimal
    gst_rate: Decimal
    discount_type: str = "percent"
    discount_value: Decimal = ZERO


@dataclass(slots=True)
class LineResult:
    source: LineInput
    gross: Decimal
    discount_amount: Decimal
    overall_discount_share: Decimal
    taxable_value: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    total: Decimal


@dataclass(slots=True)
class TaxBucket:
    rate: Decimal
    taxable_value: Decimal = ZERO
    cgst: Decimal = ZERO
    sgst: Decimal = ZERO
    igst: Decimal = ZERO


@dataclass(slots=True)
class DocumentTotals:
    lines: list[LineResult] = field(default_factory=list)
    tax_summary: dict[Decimal, TaxBucket] = field(default_factory=dict)
    subtotal: Decimal = ZERO
    total_discount: Decimal = ZERO
    taxable_amount: Decimal = ZERO
    cgst: Decimal = ZERO
    sgst: Decimal = ZERO
    igst: Decimal = ZERO
    round_off: Decimal = ZERO
    grand_total: Decimal = ZERO


def _line_discount(gross: Decimal, discount_type: str, value: Decimal) -> Decimal:
    value = max(ZERO, money(value))
    if discount_type == "flat":
        return min(gross, value)
    percentage = min(Decimal("100"), value)
    return money(gross * percentage / Decimal("100"))


def calculate_document(
    lines: Iterable[LineInput],
    company_state_code: str,
    place_of_supply_code: str,
    overall_discount_type: str = "flat",
    overall_discount_value: Decimal = ZERO,
) -> DocumentTotals:
    materialized = list(lines)
    gross_values: list[Decimal] = []
    line_discounts: list[Decimal] = []
    net_values: list[Decimal] = []
    for line in materialized:
        qty = Decimal(str(line.quantity or 0))
        rate = money(line.rate)
        gross = money(qty * rate)
        discount = _line_discount(gross, line.discount_type, line.discount_value)
        gross_values.append(gross)
        line_discounts.append(discount)
        net_values.append(money(gross - discount))

    net_subtotal = money(sum(net_values, ZERO))
    overall = _line_discount(
        net_subtotal, overall_discount_type, overall_discount_value
    )
    remaining_discount = overall
    results: list[LineResult] = []
    intra_state = company_state_code.zfill(2) == place_of_supply_code.zfill(2)

    for index, line in enumerate(materialized):
        if net_subtotal == 0:
            share = ZERO
        elif index == len(materialized) - 1:
            share = remaining_discount
        else:
            share = money(overall * net_values[index] / net_subtotal)
            remaining_discount = money(remaining_discount - share)
        taxable = money(net_values[index] - share)
        total_tax = money(taxable * Decimal(str(line.gst_rate)) / Decimal("100"))
        if intra_state:
            cgst = money(total_tax / 2)
            sgst = money(total_tax - cgst)
            igst = ZERO
        else:
            cgst = sgst = ZERO
            igst = total_tax
        results.append(
            LineResult(
                source=line,
                gross=gross_values[index],
                discount_amount=line_discounts[index],
                overall_discount_share=share,
                taxable_value=taxable,
                cgst=cgst,
                sgst=sgst,
                igst=igst,
                total=money(taxable + cgst + sgst + igst),
            )
        )

    summary: dict[Decimal, TaxBucket] = {}
    for result in results:
        rate = Decimal(str(result.source.gst_rate)).quantize(TWOPLACES)
        bucket = summary.setdefault(rate, TaxBucket(rate=rate))
        bucket.taxable_value = money(bucket.taxable_value + result.taxable_value)
        bucket.cgst = money(bucket.cgst + result.cgst)
        bucket.sgst = money(bucket.sgst + result.sgst)
        bucket.igst = money(bucket.igst + result.igst)

    subtotal = money(sum(gross_values, ZERO))
    total_discount = money(sum(line_discounts, ZERO) + overall)
    taxable = money(sum((line.taxable_value for line in results), ZERO))
    cgst = money(sum((line.cgst for line in results), ZERO))
    sgst = money(sum((line.sgst for line in results), ZERO))
    igst = money(sum((line.igst for line in results), ZERO))
    before_round = money(taxable + cgst + sgst + igst)
    rounded = before_round.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    round_off = money(rounded - before_round)
    return DocumentTotals(
        lines=results,
        tax_summary=summary,
        subtotal=subtotal,
        total_discount=total_discount,
        taxable_amount=taxable,
        cgst=cgst,
        sgst=sgst,
        igst=igst,
        round_off=round_off,
        grand_total=money(rounded),
    )


def indian_currency(value: Decimal | float | str) -> str:
    amount = money(value)
    sign = "-" if amount < 0 else ""
    whole, fraction = f"{abs(amount):.2f}".split(".")
    if len(whole) > 3:
        tail = whole[-3:]
        head = whole[:-3]
        pairs: list[str] = []
        while head:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join(pairs + [tail])
    return f"{sign}{whole}.{fraction}"


_ONES: Mapping[int, str] = {
    0: "", 1: "One", 2: "Two", 3: "Three", 4: "Four", 5: "Five",
    6: "Six", 7: "Seven", 8: "Eight", 9: "Nine", 10: "Ten",
    11: "Eleven", 12: "Twelve", 13: "Thirteen", 14: "Fourteen",
    15: "Fifteen", 16: "Sixteen", 17: "Seventeen", 18: "Eighteen",
    19: "Nineteen",
}
_TENS: Mapping[int, str] = {
    2: "Twenty", 3: "Thirty", 4: "Forty", 5: "Fifty",
    6: "Sixty", 7: "Seventy", 8: "Eighty", 9: "Ninety",
}


def _under_hundred(value: int) -> str:
    if value < 20:
        return _ONES[value]
    return " ".join(filter(None, (_TENS[value // 10], _ONES[value % 10])))


def _under_thousand(value: int) -> str:
    if value < 100:
        return _under_hundred(value)
    return " ".join(
        filter(None, (_ONES[value // 100], "Hundred", _under_hundred(value % 100)))
    )


def amount_in_words(value: Decimal | float | str) -> str:
    amount = money(value)
    if amount < 0:
        return "Minus " + amount_in_words(-amount)
    rupees = int(amount)
    paise = int((amount - Decimal(rupees)) * 100)
    if rupees == 0:
        words = "Zero"
    else:
        parts: list[str] = []
        for divisor, label in (
            (10_000_000, "Crore"), (100_000, "Lakh"), (1_000, "Thousand")
        ):
            count, rupees = divmod(rupees, divisor)
            if count:
                parts.extend((_under_thousand(count), label))
        if rupees:
            parts.append(_under_thousand(rupees))
        words = " ".join(parts)
    suffix = f" and {_under_hundred(paise)} Paise" if paise else ""
    return f"Rupees {words}{suffix} Only"
