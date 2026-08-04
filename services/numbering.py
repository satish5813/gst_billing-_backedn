from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Company, NumberSequence


def financial_year(value: date) -> str:
    start = value.year if value.month >= 4 else value.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def next_document_number(
    session: Session, company: Company, document_type: str, document_date: date
) -> str:
    fy = financial_year(document_date)
    default_prefixes = {"Quotation": "QTN", "Proforma": "PI", "Invoice": "INV"}
    configured_prefix = {
        "Quotation": company.qtn_prefix,
        "Proforma": company.pi_prefix,
        "Invoice": company.inv_prefix,
    }[document_type]
    prefix = (configured_prefix or default_prefixes[document_type]).strip().upper()
    sequence = session.scalar(
        select(NumberSequence)
        .where(
            NumberSequence.company_id == company.id,
            NumberSequence.document_type == document_type,
            NumberSequence.financial_year == fy,
        )
        .with_for_update()
    )
    if sequence is None:
        sequence = NumberSequence(
            company_id=company.id,
            document_type=document_type,
            financial_year=fy,
            prefix=prefix,
            last_number=0,
        )
        session.add(sequence)
        session.flush()
    elif not (sequence.prefix or "").strip():
        sequence.prefix = prefix
    sequence.last_number += 1
    return f"{sequence.prefix}/{fy}/{sequence.last_number:04d}"
