from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models import Base, Company
from services.numbering import next_document_number


def test_blank_prefix_uses_document_type_default():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        company = Company(
            name="Test Company",
            state_code="29",
            qtn_prefix="",
            pi_prefix="",
            inv_prefix="",
        )
        session.add(company)
        session.flush()
        assert next_document_number(
            session, company, "Quotation", date(2026, 7, 30)
        ) == "QTN/2026-27/0001"
        assert next_document_number(
            session, company, "Proforma", date(2026, 7, 30)
        ) == "PI/2026-27/0001"
        assert next_document_number(
            session, company, "Invoice", date(2026, 7, 30)
        ) == "INV/2026-27/0001"
