from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from models import Base, Company, Customer, Document, JournalEntry, Payment
from services.ledger_service import create_entry, ensure_default_accounts, financial_report, ledger_snapshot, sync_company_ledger


def ledger_session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def test_invoice_and_receipt_are_posted_once_and_balance():
    session = ledger_session()
    company = Company(name="Test Co", state_code="37")
    session.add(company)
    session.flush()
    customer = Customer(company_id=company.id, name="Buyer", state_code="37")
    session.add(customer)
    session.flush()
    invoice = Document(
        company_id=company.id, customer_id=customer.id, document_type="Invoice",
        document_number="INV-1", document_date=date(2026, 8, 1),
        place_of_supply_code="37", taxable_amount=Decimal("100.00"),
        cgst=Decimal("9.00"), sgst=Decimal("9.00"), igst=Decimal("0"),
        round_off=Decimal("0"), grand_total=Decimal("118.00"),
    )
    session.add(invoice)
    session.flush()
    session.add(Payment(document_id=invoice.id, payment_date=date(2026, 8, 2), amount=Decimal("40.00"), mode="Bank"))
    session.commit()

    first = sync_company_ledger(session, company.id)
    second = sync_company_ledger(session, company.id)
    snapshot = ledger_snapshot(session, company.id)

    assert first["created"] == 2
    assert second["created"] == 0
    assert session.scalar(select(func.count(JournalEntry.id))) == 2
    assert snapshot["control"]["balanced"] is True
    assert snapshot["metrics"]["receivables"] == 78.0
    assert snapshot["metrics"]["income"] == 100.0
    title, headers, rows = financial_report(session, company.id, "trial_balance")
    assert title == "Trial Balance"
    assert headers[-2:] == ["Debit", "Credit"]
    assert any(row[1] == "Accounts Receivable" and row[3] == 78.0 for row in rows)


def test_unbalanced_journal_is_rejected():
    session = ledger_session()
    company = Company(name="Test Co", state_code="37")
    session.add(company)
    session.flush()
    accounts = ensure_default_accounts(session, company.id)
    with pytest.raises(ValueError, match="not balanced"):
        create_entry(
            session, company_id=company.id, voucher_number="JV-1", voucher_type="Journal",
            entry_date=date(2026, 8, 1), source_type="ManualJournal", source_id=1,
            lines=[{"account": accounts["bank"], "debit": Decimal("10.00")}, {"account": accounts["sales"], "credit": Decimal("9.00")}],
        )



def test_journal_rejects_cross_company_party_dimension():
    session = ledger_session()
    first = Company(name="First Co", state_code="37")
    second = Company(name="Second Co", state_code="29")
    session.add_all([first, second])
    session.flush()
    outsider = Customer(company_id=second.id, name="Other tenant buyer", state_code="29")
    session.add(outsider)
    session.flush()
    accounts = ensure_default_accounts(session, first.id)
    with pytest.raises(ValueError, match="does not belong"):
        create_entry(
            session, company_id=first.id, voucher_number="JV-X", voucher_type="Journal",
            entry_date=date(2026, 8, 1), source_type="ManualJournal", source_id=99,
            lines=[
                {"account": accounts["receivables"], "debit": Decimal("10.00"), "customer_id": outsider.id},
                {"account": accounts["sales"], "credit": Decimal("10.00")},
            ],
        )
