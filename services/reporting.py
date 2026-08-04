from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from models import (
    Customer,
    Document,
    DocumentItem,
    Payment,
    Purchase,
    PurchaseItem,
    Vendor,
    VendorPayment,
)


def dashboard(session: Session, company_id: int, month: date) -> dict:
    start = month.replace(day=1)
    next_month = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    sales = session.scalar(
        select(func.coalesce(func.sum(Document.grand_total), 0)).where(
            Document.company_id == company_id,
            Document.document_type == "Invoice",
            Document.voided.is_(False),
            Document.document_date >= start,
            Document.document_date < next_month,
        )
    )
    purchases = session.scalar(
        select(func.coalesce(func.sum(Purchase.grand_total), 0)).where(
            Purchase.company_id == company_id,
            Purchase.voided.is_(False),
            Purchase.bill_date >= start,
            Purchase.bill_date < next_month,
        )
    )
    counts = dict(
        session.execute(
            select(Document.document_type, func.count(Document.id))
            .where(
                Document.company_id == company_id,
                Document.voided.is_(False),
                Document.document_date >= start,
                Document.document_date < next_month,
            )
            .group_by(Document.document_type)
        ).all()
    )
    paid_subquery = (
        select(
            Payment.document_id,
            func.coalesce(func.sum(Payment.amount), 0).label("paid"),
        )
        .group_by(Payment.document_id)
        .subquery()
    )
    outstanding = session.scalar(
        select(
            func.coalesce(
                func.sum(Document.grand_total - func.coalesce(paid_subquery.c.paid, 0)), 0
            )
        )
        .outerjoin(paid_subquery, paid_subquery.c.document_id == Document.id)
        .where(
            Document.company_id == company_id,
            Document.document_type == "Invoice",
            Document.voided.is_(False),
        )
    )
    recent = session.execute(
        select(
            Document.document_number,
            Document.document_date,
            Customer.name,
            Document.grand_total,
            Document.payment_status,
        )
        .join(Customer)
        .where(Document.company_id == company_id, Document.voided.is_(False))
        .order_by(Document.document_date.desc(), Document.id.desc())
        .limit(8)
    ).all()
    return {
        "sales": Decimal(str(sales)),
        "purchases": Decimal(str(purchases)),
        "outstanding": Decimal(str(outstanding)),
        "counts": counts,
        "recent": recent,
    }


def sales_register(
    session: Session, company_id: int, date_from: date, date_to: date
) -> tuple[list[str], list[list]]:
    rows = session.execute(
        select(
            Document.document_date,
            Document.document_number,
            Document.tax_mode,
            Customer.name,
            Customer.gstin,
            Document.taxable_amount,
            Document.cgst,
            Document.sgst,
            Document.igst,
            Document.grand_total,
            Document.payment_status,
        )
        .join(Customer)
        .where(
            Document.company_id == company_id,
            Document.document_type == "Invoice",
            Document.voided.is_(False),
            Document.document_date.between(date_from, date_to),
        )
        .order_by(Document.document_date, Document.document_number)
    ).all()
    return (
        ["Date", "Invoice No.", "Tax Mode", "Customer", "GSTIN", "Taxable", "CGST", "SGST", "IGST", "Total", "Status"],
        [list(row) for row in rows],
    )


def purchase_register(
    session: Session, company_id: int, date_from: date, date_to: date
) -> tuple[list[str], list[list]]:
    rows = session.execute(
        select(
            Purchase.bill_date,
            Purchase.vendor_bill_number,
            Vendor.name,
            Vendor.gstin,
            Purchase.taxable_amount,
            Purchase.cgst,
            Purchase.sgst,
            Purchase.igst,
            Purchase.grand_total,
            Purchase.payment_status,
        )
        .join(Vendor)
        .where(
            Purchase.company_id == company_id,
            Purchase.voided.is_(False),
            Purchase.bill_date.between(date_from, date_to),
        )
        .order_by(Purchase.bill_date, Purchase.vendor_bill_number)
    ).all()
    return (
        ["Date", "Bill No.", "Vendor", "GSTIN", "Taxable", "CGST", "SGST", "IGST", "Total", "Status"],
        [list(row) for row in rows],
    )


def monthly_gst(session: Session, company_id: int, month: date) -> dict:
    start = month.replace(day=1)
    end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    output_rows = session.execute(
        select(
            DocumentItem.gst_rate,
            func.sum(DocumentItem.taxable_value),
            func.sum(DocumentItem.cgst),
            func.sum(DocumentItem.sgst),
            func.sum(DocumentItem.igst),
        )
        .join(Document)
        .where(
            Document.company_id == company_id,
            Document.document_type == "Invoice",
            Document.tax_mode == "GST",
            Document.voided.is_(False),
            Document.document_date >= start,
            Document.document_date < end,
        )
        .group_by(DocumentItem.gst_rate)
    ).all()
    input_rows = session.execute(
        select(
            PurchaseItem.gst_rate,
            func.sum(PurchaseItem.taxable_value),
            func.sum(PurchaseItem.cgst),
            func.sum(PurchaseItem.sgst),
            func.sum(PurchaseItem.igst),
        )
        .join(Purchase)
        .where(
            Purchase.company_id == company_id,
            Purchase.voided.is_(False),
            Purchase.bill_date >= start,
            Purchase.bill_date < end,
        )
        .group_by(PurchaseItem.gst_rate)
    ).all()
    output_totals = [sum((Decimal(str(r[i] or 0)) for r in output_rows), Decimal("0")) for i in range(1, 5)]
    input_totals = [sum((Decimal(str(r[i] or 0)) for r in input_rows), Decimal("0")) for i in range(1, 5)]
    return {
        "output": output_rows,
        "input": input_rows,
        "output_totals": output_totals,
        "input_totals": input_totals,
        "net": [output_totals[i] - input_totals[i] for i in range(1, 4)],
    }
