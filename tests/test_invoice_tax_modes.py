from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models import Base, Company, Customer
from services.document_service import create_document
from services.gst import LineInput


def test_non_gst_invoice_forces_all_tax_fields_to_zero():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        company = Company(name="Seller", state_code="37", inv_prefix="INV")
        customer = Customer(
            company_id=0,
            name="Buyer",
            state_code="37",
            billing_address="Vijayawada",
        )
        session.add(company)
        session.flush()
        customer.company_id = company.id
        session.add(customer)
        session.flush()

        document = create_document(
            session,
            company=company,
            customer=customer,
            document_type="Invoice",
            document_date=date(2026, 8, 3),
            tax_mode="NON_GST",
            due_date=None,
            reference_number="",
            lines=[
                LineInput(
                    item_id=None,
                    description="Consulting",
                    hsn_sac="9983",
                    quantity=Decimal("2"),
                    unit="Hours",
                    rate=Decimal("500"),
                    gst_rate=Decimal("18"),
                )
            ],
        )

        assert document.tax_mode == "NON_GST"
        assert document.taxable_amount == Decimal("1000.00")
        assert document.cgst == document.sgst == document.igst == Decimal("0.00")
        assert document.grand_total == Decimal("1000.00")
        assert document.items[0].gst_rate == Decimal("0")
        assert document.items[0].total == Decimal("1000.00")


def test_invalid_tax_mode_is_rejected():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        company = Company(name="Seller", state_code="37")
        session.add(company)
        session.flush()
        customer = Customer(company_id=company.id, name="Buyer", state_code="37")
        session.add(customer)
        session.flush()

        try:
            create_document(
                session,
                company=company,
                customer=customer,
                document_type="Invoice",
                document_date=date(2026, 8, 3),
                tax_mode="EXEMPT_UNKNOWN",
                due_date=None,
                reference_number="",
                lines=[
                    LineInput(
                        item_id=None,
                        description="Service",
                        hsn_sac="",
                        quantity=Decimal("1"),
                        unit="Nos",
                        rate=Decimal("100"),
                        gst_rate=Decimal("18"),
                    )
                ],
            )
        except ValueError as exc:
            assert "GST or NON_GST" in str(exc)
        else:
            raise AssertionError("Invalid tax mode was accepted.")
