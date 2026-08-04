from decimal import Decimal

from services.gst import LineInput, amount_in_words, calculate_document, indian_currency


def line(rate="1000", gst="18", qty="2", discount="0", kind="percent"):
    return LineInput(
        item_id=1,
        description="Consulting",
        hsn_sac="9983",
        quantity=Decimal(qty),
        unit="Hrs",
        rate=Decimal(rate),
        gst_rate=Decimal(gst),
        discount_type=kind,
        discount_value=Decimal(discount),
    )


def test_intra_state_splits_gst_equally():
    totals = calculate_document([line()], "29", "29")
    assert totals.taxable_amount == Decimal("2000.00")
    assert totals.cgst == Decimal("180.00")
    assert totals.sgst == Decimal("180.00")
    assert totals.igst == Decimal("0.00")
    assert totals.grand_total == Decimal("2360.00")


def test_inter_state_uses_igst():
    totals = calculate_document([line()], "29", "27")
    assert totals.cgst == totals.sgst == Decimal("0.00")
    assert totals.igst == Decimal("360.00")


def test_line_and_overall_discount_reduce_taxable_value():
    totals = calculate_document(
        [line(discount="10")],
        "29",
        "29",
        overall_discount_type="flat",
        overall_discount_value=Decimal("100"),
    )
    assert totals.subtotal == Decimal("2000.00")
    assert totals.total_discount == Decimal("300.00")
    assert totals.taxable_amount == Decimal("1700.00")
    assert totals.cgst == totals.sgst == Decimal("153.00")


def test_indian_format_and_words():
    assert indian_currency(Decimal("12345678.9")) == "1,23,45,678.90"
    assert amount_in_words(Decimal("123456.78")) == (
        "Rupees One Lakh Twenty Three Thousand Four Hundred Fifty Six "
        "and Seventy Eight Paise Only"
    )
