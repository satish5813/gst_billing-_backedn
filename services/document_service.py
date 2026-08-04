from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from models import Company, Customer, Document, DocumentItem, Payment
from services.gst import DocumentTotals, LineInput, calculate_document
from services.numbering import next_document_number


def create_document(
    session: Session,
    *,
    company: Company,
    customer: Customer,
    document_type: str,
    document_date: date,
    tax_mode: str = "GST",
    due_date: date | None,
    reference_number: str,
    lines: list[LineInput],
    overall_discount_type: str = "flat",
    overall_discount_value: Decimal = Decimal("0"),
    notes: str = "",
    terms: str = "",
    converted_from_id: int | None = None,
) -> Document:
    if document_type not in {"Quotation", "Proforma", "Invoice"}:
        raise ValueError("Unsupported document type.")
    if not lines:
        raise ValueError("At least one line item is required.")
    tax_mode = tax_mode.strip().upper()
    if tax_mode not in {"GST", "NON_GST"}:
        raise ValueError("Tax mode must be GST or NON_GST.")
    effective_lines = (
        [replace(line, gst_rate=Decimal("0")) for line in lines]
        if tax_mode == "NON_GST"
        else lines
    )
    totals = calculate_document(
        effective_lines,
        company.state_code,
        customer.state_code,
        overall_discount_type,
        overall_discount_value,
    )
    document = Document(
        company_id=company.id,
        customer_id=customer.id,
        document_type=document_type,
        tax_mode=tax_mode,
        document_number=next_document_number(
            session, company, document_type, document_date
        ),
        document_date=document_date,
        due_date=due_date,
        reference_number=reference_number.strip(),
        place_of_supply_code=customer.state_code,
        billing_address=customer.billing_address,
        shipping_address=customer.shipping_address or customer.billing_address,
        subtotal=totals.subtotal,
        total_discount=totals.total_discount,
        taxable_amount=totals.taxable_amount,
        cgst=totals.cgst,
        sgst=totals.sgst,
        igst=totals.igst,
        round_off=totals.round_off,
        grand_total=totals.grand_total,
        notes=notes.strip(),
        terms=terms.strip() or company.default_terms,
        converted_from_id=converted_from_id,
    )
    for result in totals.lines:
        document.items.append(
            DocumentItem(
                item_id=result.source.item_id,
                description=result.source.description,
                hsn_sac=result.source.hsn_sac,
                quantity=result.source.quantity,
                unit=result.source.unit,
                rate=result.source.rate,
                discount_type=result.source.discount_type,
                discount_value=result.source.discount_value,
                discount_amount=result.discount_amount + result.overall_discount_share,
                taxable_value=result.taxable_value,
                gst_rate=result.source.gst_rate,
                cgst=result.cgst,
                sgst=result.sgst,
                igst=result.igst,
                total=result.total,
            )
        )
    session.add(document)
    session.flush()
    return document


def duplicate_or_convert(
    session: Session, source_id: int, target_type: str | None = None
) -> Document:
    source = session.scalar(
        select(Document)
        .options(
            selectinload(Document.items),
            selectinload(Document.company),
            selectinload(Document.customer),
        )
        .where(Document.id == source_id)
    )
    if source is None or source.voided:
        raise ValueError("The source document is unavailable.")
    if target_type is None:
        target_type = source.document_type
    allowed = {
        "Quotation": {"Quotation", "Proforma", "Invoice"},
        "Proforma": {"Proforma", "Invoice"},
        "Invoice": {"Invoice"},
    }
    if target_type not in allowed[source.document_type]:
        raise ValueError("That conversion path is not permitted.")
    lines = [
        LineInput(
            item_id=item.item_id,
            description=item.description,
            hsn_sac=item.hsn_sac,
            quantity=item.quantity,
            unit=item.unit,
            rate=item.rate,
            gst_rate=item.gst_rate,
            discount_type="flat",
            discount_value=item.discount_amount,
        )
        for item in source.items
    ]
    return create_document(
        session,
        company=source.company,
        customer=source.customer,
        document_type=target_type,
        document_date=date.today(),
        tax_mode=source.tax_mode,
        due_date=source.due_date,
        reference_number=source.reference_number,
        lines=lines,
        notes=source.notes,
        terms=source.terms,
        converted_from_id=source.id,
    )


def record_payment(
    session: Session,
    document: Document,
    payment_date: date,
    amount: Decimal,
    mode: str,
    reference_number: str = "",
    notes: str = "",
) -> Payment:
    if document.document_type != "Invoice" or document.voided:
        raise ValueError("Payments can only be recorded against active invoices.")
    amount = Decimal(str(amount)).quantize(Decimal("0.01"))
    paid = session.scalar(
        select(func.coalesce(func.sum(Payment.amount), 0)).where(
            Payment.document_id == document.id
        )
    )
    outstanding = document.grand_total - Decimal(str(paid))
    if amount <= 0 or amount > outstanding:
        raise ValueError(f"Payment must be between 0.01 and {outstanding:.2f}.")
    payment = Payment(
        document_id=document.id,
        payment_date=payment_date,
        amount=amount,
        mode=mode,
        reference_number=reference_number.strip(),
        notes=notes.strip(),
    )
    session.add(payment)
    new_paid = Decimal(str(paid)) + amount
    document.payment_status = (
        "Paid" if new_paid >= document.grand_total else "Partially Paid"
    )
    session.flush()
    return payment


def effective_payment_status(document: Document, paid: Decimal) -> str:
    if paid >= document.grand_total:
        return "Paid"
    if paid > 0:
        return "Partially Paid"
    if document.due_date and document.due_date < date.today():
        return "Overdue"
    return "Unpaid"
