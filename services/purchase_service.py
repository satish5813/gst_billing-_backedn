from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models import Company, Purchase, PurchaseItem, Vendor, VendorPayment
from services.gst import LineInput, calculate_document


def create_purchase(
    session: Session,
    *,
    company: Company,
    vendor: Vendor,
    bill_number: str,
    bill_date: date,
    due_date: date | None,
    lines: list[LineInput],
    notes: str = "",
) -> Purchase:
    if not bill_number.strip():
        raise ValueError("Vendor bill number is required.")
    totals = calculate_document(lines, company.state_code, vendor.state_code)
    purchase = Purchase(
        company_id=company.id,
        vendor_id=vendor.id,
        vendor_bill_number=bill_number.strip(),
        bill_date=bill_date,
        due_date=due_date,
        subtotal=totals.subtotal,
        total_discount=totals.total_discount,
        taxable_amount=totals.taxable_amount,
        cgst=totals.cgst,
        sgst=totals.sgst,
        igst=totals.igst,
        round_off=totals.round_off,
        grand_total=totals.grand_total,
        notes=notes.strip(),
    )
    for result in totals.lines:
        purchase.items.append(
            PurchaseItem(
                item_id=result.source.item_id,
                description=result.source.description,
                hsn_sac=result.source.hsn_sac,
                quantity=result.source.quantity,
                unit=result.source.unit,
                rate=result.source.rate,
                discount_amount=result.discount_amount + result.overall_discount_share,
                taxable_value=result.taxable_value,
                gst_rate=result.source.gst_rate,
                cgst=result.cgst,
                sgst=result.sgst,
                igst=result.igst,
                total=result.total,
            )
        )
    session.add(purchase)
    session.flush()
    return purchase


def record_vendor_payment(
    session: Session,
    purchase: Purchase,
    payment_date: date,
    amount: Decimal,
    mode: str,
    reference_number: str = "",
) -> VendorPayment:
    paid = Decimal(
        str(
            session.scalar(
                select(func.coalesce(func.sum(VendorPayment.amount), 0)).where(
                    VendorPayment.purchase_id == purchase.id
                )
            )
        )
    )
    amount = Decimal(str(amount)).quantize(Decimal("0.01"))
    outstanding = purchase.grand_total - paid
    if purchase.voided or amount <= 0 or amount > outstanding:
        raise ValueError("Invalid vendor payment amount.")
    payment = VendorPayment(
        purchase_id=purchase.id,
        payment_date=payment_date,
        amount=amount,
        mode=mode,
        reference_number=reference_number.strip(),
    )
    session.add(payment)
    purchase.payment_status = (
        "Paid" if paid + amount >= purchase.grand_total else "Partially Paid"
    )
    session.flush()
    return payment
