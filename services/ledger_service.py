from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from models import (
    Account, Customer, Document, JournalEntry, JournalLine, Payment,
    Purchase, Vendor, VendorPayment,
)

CENT = Decimal("0.01")

DEFAULT_ACCOUNTS = (
    ("1000", "Cash in Hand", "Asset", "cash"),
    ("1010", "Bank Account", "Asset", "bank"),
    ("1100", "Accounts Receivable", "Asset", "receivables"),
    ("1200", "Input CGST", "Asset", "input_cgst"),
    ("1210", "Input SGST", "Asset", "input_sgst"),
    ("1220", "Input IGST", "Asset", "input_igst"),
    ("2000", "Accounts Payable", "Liability", "payables"),
    ("2100", "Output CGST", "Liability", "output_cgst"),
    ("2110", "Output SGST", "Liability", "output_sgst"),
    ("2120", "Output IGST", "Liability", "output_igst"),
    ("3000", "Opening Balance Equity", "Equity", "opening_equity"),
    ("4000", "Sales Revenue", "Income", "sales"),
    ("5000", "Purchases and Materials", "Expense", "purchases"),
    ("9990", "Round Off", "Expense", "round_off"),
)


def money(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def ensure_default_accounts(session: Session, company_id: int) -> dict[str, Account]:
    existing = list(session.scalars(select(Account).where(Account.company_id == company_id)))
    by_key = {row.system_key: row for row in existing if row.system_key}
    codes = {row.code for row in existing}
    for code, name, account_type, system_key in DEFAULT_ACCOUNTS:
        if system_key not in by_key:
            if code in codes:
                raise ValueError(f"Account code {code} is reserved for {name}.")
            account = Account(
                company_id=company_id, code=code, name=name,
                account_type=account_type, system_key=system_key,
            )
            session.add(account)
            by_key[system_key] = account
            codes.add(code)
    session.flush()
    return by_key


def _entry_exists(session: Session, company_id: int, source_type: str, source_id: int, event: str) -> JournalEntry | None:
    return session.scalar(
        select(JournalEntry).where(
            JournalEntry.company_id == company_id,
            JournalEntry.source_type == source_type,
            JournalEntry.source_id == source_id,
            JournalEntry.source_event == event,
        )
    )


def create_entry(
    session: Session, *, company_id: int, voucher_number: str, voucher_type: str,
    entry_date: date, source_type: str, source_id: int, lines: list[dict[str, Any]],
    reference_number: str = "", narration: str = "", source_event: str = "Posted",
    reversed_entry_id: int | None = None,
) -> JournalEntry:
    existing = _entry_exists(session, company_id, source_type, source_id, source_event)
    if existing is not None:
        return existing
    accounts = ensure_default_accounts(session, company_id)
    debit = sum((money(line.get("debit")) for line in lines), Decimal("0"))
    credit = sum((money(line.get("credit")) for line in lines), Decimal("0"))
    if not lines or debit <= 0 or debit != credit:
        raise ValueError(f"Journal is not balanced: debit {debit:.2f}, credit {credit:.2f}.")
    entry = JournalEntry(
        company_id=company_id, voucher_number=voucher_number, voucher_type=voucher_type,
        entry_date=entry_date, reference_number=reference_number, narration=narration,
        source_type=source_type, source_id=source_id, source_event=source_event,
        reversed_entry_id=reversed_entry_id,
    )
    for value in lines:
        account = value.get("account")
        if isinstance(account, str):
            account = accounts.get(account)
        if not isinstance(account, Account) or account.company_id != company_id:
            raise ValueError("Every journal line must use an account from this company.")
        line_debit, line_credit = money(value.get("debit")), money(value.get("credit"))
        if (line_debit > 0) == (line_credit > 0):
            raise ValueError("Each journal line must contain either a debit or a credit.")
        customer_id, vendor_id = value.get("customer_id"), value.get("vendor_id")
        if customer_id and session.scalar(select(Customer.id).where(Customer.id == customer_id, Customer.company_id == company_id)) is None:
            raise ValueError("The selected customer does not belong to this company.")
        if vendor_id and session.scalar(select(Vendor.id).where(Vendor.id == vendor_id, Vendor.company_id == company_id)) is None:
            raise ValueError("The selected vendor does not belong to this company.")
        entry.lines.append(JournalLine(
            account_id=account.id, customer_id=customer_id,
            vendor_id=vendor_id, debit=line_debit, credit=line_credit,
            narration=str(value.get("narration") or "")[:255],
        ))
    session.add(entry)
    session.flush()
    return entry


def _round_line(value: Decimal, *, purchase: bool = False) -> list[dict[str, Any]]:
    value = money(value)
    if not value:
        return []
    if purchase:
        return [{"account": "round_off", "debit": value}] if value > 0 else [{"account": "round_off", "credit": -value}]
    return [{"account": "round_off", "credit": value}] if value > 0 else [{"account": "round_off", "debit": -value}]


def post_invoice(session: Session, document: Document) -> JournalEntry | None:
    if document.document_type != "Invoice":
        return None
    lines = [
        {"account": "receivables", "debit": document.grand_total, "customer_id": document.customer_id},
        {"account": "sales", "credit": document.taxable_amount},
    ]
    for key, amount in (("output_cgst", document.cgst), ("output_sgst", document.sgst), ("output_igst", document.igst)):
        if money(amount):
            lines.append({"account": key, "credit": amount})
    lines.extend(_round_line(document.round_off))
    return create_entry(
        session, company_id=document.company_id, voucher_number=document.document_number,
        voucher_type="Sales", entry_date=document.document_date, source_type="Invoice",
        source_id=document.id, lines=lines, reference_number=document.reference_number,
        narration=f"Tax invoice raised to {document.customer.name}",
    )


def post_customer_payment(session: Session, payment: Payment, document: Document) -> JournalEntry:
    cash_key = "cash" if "cash" in payment.mode.lower() else "bank"
    return create_entry(
        session, company_id=document.company_id, voucher_number=f"RCPT-{payment.id:05d}",
        voucher_type="Receipt", entry_date=payment.payment_date, source_type="CustomerPayment",
        source_id=payment.id, reference_number=payment.reference_number,
        narration=f"Receipt from {document.customer.name} against {document.document_number}",
        lines=[
            {"account": cash_key, "debit": payment.amount},
            {"account": "receivables", "credit": payment.amount, "customer_id": document.customer_id},
        ],
    )


def post_purchase(session: Session, purchase: Purchase) -> JournalEntry:
    lines: list[dict[str, Any]] = [
        {"account": "purchases", "debit": purchase.taxable_amount},
        {"account": "payables", "credit": purchase.grand_total, "vendor_id": purchase.vendor_id},
    ]
    for key, amount in (("input_cgst", purchase.cgst), ("input_sgst", purchase.sgst), ("input_igst", purchase.igst)):
        if money(amount):
            lines.append({"account": key, "debit": amount})
    lines.extend(_round_line(purchase.round_off, purchase=True))
    return create_entry(
        session, company_id=purchase.company_id, voucher_number=purchase.vendor_bill_number,
        voucher_type="Purchase", entry_date=purchase.bill_date, source_type="Purchase",
        source_id=purchase.id, lines=lines, reference_number=purchase.vendor_bill_number,
        narration=f"Material purchase from {purchase.vendor.name}",
    )


def post_vendor_payment(session: Session, payment: VendorPayment, purchase: Purchase) -> JournalEntry:
    cash_key = "cash" if "cash" in payment.mode.lower() else "bank"
    return create_entry(
        session, company_id=purchase.company_id, voucher_number=f"PAY-{payment.id:05d}",
        voucher_type="Payment", entry_date=payment.payment_date, source_type="VendorPayment",
        source_id=payment.id, reference_number=payment.reference_number,
        narration=f"Payment to {purchase.vendor.name} against {purchase.vendor_bill_number}",
        lines=[
            {"account": "payables", "debit": payment.amount, "vendor_id": purchase.vendor_id},
            {"account": cash_key, "credit": payment.amount},
        ],
    )


def reverse_entry(session: Session, original: JournalEntry, reversal_date: date) -> JournalEntry:
    original = session.scalar(
        select(JournalEntry).options(selectinload(JournalEntry.lines).selectinload(JournalLine.account))
        .where(JournalEntry.id == original.id)
    )
    return create_entry(
        session, company_id=original.company_id, voucher_number=f"REV-{original.voucher_number}",
        voucher_type="Reversal", entry_date=reversal_date, source_type=original.source_type,
        source_id=original.source_id, source_event="Reversed", reversed_entry_id=original.id,
        narration=f"Automatic reversal of {original.voucher_number}",
        lines=[{
            "account": line.account, "debit": line.credit, "credit": line.debit,
            "customer_id": line.customer_id, "vendor_id": line.vendor_id,
        } for line in original.lines],
    )


def _post_opening_balances(session: Session, company_id: int) -> None:
    for customer in session.scalars(select(Customer).where(Customer.company_id == company_id)):
        amount = money(customer.opening_balance)
        if amount:
            debit, credit = (amount, Decimal("0")) if amount > 0 else (Decimal("0"), -amount)
            create_entry(
                session, company_id=company_id, voucher_number=f"OB-C-{customer.id:05d}",
                voucher_type="Opening", entry_date=date(date.today().year, 4, 1),
                source_type="CustomerOpening", source_id=customer.id,
                narration=f"Opening balance for {customer.name}", lines=[
                    {"account": "receivables", "debit": debit, "credit": credit, "customer_id": customer.id},
                    {"account": "opening_equity", "debit": credit, "credit": debit},
                ],
            )
    for vendor in session.scalars(select(Vendor).where(Vendor.company_id == company_id)):
        amount = money(vendor.opening_balance)
        if amount:
            debit, credit = (Decimal("0"), amount) if amount > 0 else (-amount, Decimal("0"))
            create_entry(
                session, company_id=company_id, voucher_number=f"OB-V-{vendor.id:05d}",
                voucher_type="Opening", entry_date=date(date.today().year, 4, 1),
                source_type="VendorOpening", source_id=vendor.id,
                narration=f"Opening balance for {vendor.name}", lines=[
                    {"account": "payables", "debit": debit, "credit": credit, "vendor_id": vendor.id},
                    {"account": "opening_equity", "debit": credit, "credit": debit},
                ],
            )


def sync_company_ledger(session: Session, company_id: int) -> dict[str, int]:
    """Idempotently post all operational records into the accounting ledger."""
    before = session.scalar(select(func.count(JournalEntry.id)).where(JournalEntry.company_id == company_id)) or 0
    ensure_default_accounts(session, company_id)
    _post_opening_balances(session, company_id)
    documents = list(session.scalars(
        select(Document).options(selectinload(Document.customer), selectinload(Document.payments))
        .where(Document.company_id == company_id, Document.document_type == "Invoice")
    ))
    for document in documents:
        entry = post_invoice(session, document)
        for payment in document.payments:
            post_customer_payment(session, payment, document)
        if document.voided and entry is not None:
            reverse_entry(session, entry, document.document_date)
    purchases = list(session.scalars(
        select(Purchase).options(selectinload(Purchase.vendor), selectinload(Purchase.payments))
        .where(Purchase.company_id == company_id)
    ))
    for purchase in purchases:
        entry = post_purchase(session, purchase)
        for payment in purchase.payments:
            post_vendor_payment(session, payment, purchase)
        if purchase.voided:
            reverse_entry(session, entry, purchase.bill_date)
    session.flush()
    after = session.scalar(select(func.count(JournalEntry.id)).where(JournalEntry.company_id == company_id)) or 0
    return {"created": int(after - before), "total": int(after)}


def create_manual_journal(session: Session, company_id: int, payload: dict[str, Any]) -> JournalEntry:
    accounts = {row.id: row for row in session.scalars(select(Account).where(Account.company_id == company_id))}
    raw_lines = payload.get("lines") or []
    lines = []
    for raw in raw_lines:
        account = accounts.get(int(raw.get("account_id") or 0))
        if account is None:
            raise ValueError("Choose a valid account for every journal line.")
        lines.append({
            "account": account, "debit": raw.get("debit"), "credit": raw.get("credit"),
            "customer_id": raw.get("customer_id"), "vendor_id": raw.get("vendor_id"),
            "narration": raw.get("narration"),
        })
    source_id = int(datetime.now().timestamp() * 1_000_000)
    voucher = str(payload.get("voucher_number") or f"JV-{source_id}").strip()
    return create_entry(
        session, company_id=company_id, voucher_number=voucher, voucher_type="Journal",
        entry_date=date.fromisoformat(str(payload.get("entry_date") or date.today())),
        source_type="ManualJournal", source_id=source_id, lines=lines,
        reference_number=str(payload.get("reference_number") or "").strip(),
        narration=str(payload.get("narration") or "Manual journal entry").strip(),
    )


def ledger_snapshot(session: Session, company_id: int) -> dict[str, Any]:
    sync_company_ledger(session, company_id)
    rows = session.execute(
        select(Account, func.coalesce(func.sum(JournalLine.debit), 0), func.coalesce(func.sum(JournalLine.credit), 0))
        .outerjoin(JournalLine, JournalLine.account_id == Account.id)
        .where(Account.company_id == company_id, Account.active.is_(True))
        .group_by(Account.id).order_by(Account.code)
    ).all()
    accounts = []
    totals = {"debit": Decimal("0"), "credit": Decimal("0")}
    metrics = {"receivables": Decimal("0"), "payables": Decimal("0"), "income": Decimal("0"), "expenses": Decimal("0"), "input_gst": Decimal("0"), "output_gst": Decimal("0")}
    for account, debit_raw, credit_raw in rows:
        debit, credit = money(debit_raw), money(credit_raw)
        balance = debit - credit
        accounts.append({
            "id": account.id, "code": account.code, "name": account.name,
            "type": account.account_type, "system_key": account.system_key,
            "debit": float(debit), "credit": float(credit), "balance": float(balance),
        })
        totals["debit"] += debit
        totals["credit"] += credit
        if account.system_key == "receivables": metrics["receivables"] = balance
        if account.system_key == "payables": metrics["payables"] = -balance
        if account.account_type == "Income": metrics["income"] += -balance
        if account.account_type == "Expense": metrics["expenses"] += balance
        if account.system_key and account.system_key.startswith("input_"): metrics["input_gst"] += balance
        if account.system_key and account.system_key.startswith("output_"): metrics["output_gst"] += -balance
    recent_entries = list(session.scalars(
        select(JournalEntry).options(selectinload(JournalEntry.lines))
        .where(JournalEntry.company_id == company_id)
        .order_by(JournalEntry.entry_date.desc(), JournalEntry.id.desc()).limit(60)
    ))
    return {
        "metrics": {**{key: float(value) for key, value in metrics.items()}, "profit": float(metrics["income"] - metrics["expenses"]), "gst_payable": float(metrics["output_gst"] - metrics["input_gst"])},
        "control": {"debit": float(totals["debit"]), "credit": float(totals["credit"]), "balanced": totals["debit"] == totals["credit"]},
        "accounts": accounts,
        "entries": [{
            "id": entry.id, "date": entry.entry_date.isoformat(), "voucher_number": entry.voucher_number,
            "voucher_type": entry.voucher_type, "narration": entry.narration,
            "reference_number": entry.reference_number, "status": entry.status,
            "amount": float(sum((money(line.debit) for line in entry.lines), Decimal("0"))),
        } for entry in recent_entries],
    }


def party_ledger(session: Session, company_id: int, party_type: str, party_id: int | None = None) -> dict[str, Any]:
    sync_company_ledger(session, company_id)
    if party_type not in {"customer", "vendor"}:
        raise ValueError("Party type must be customer or vendor.")
    party_model = Customer if party_type == "customer" else Vendor
    parties = list(session.scalars(select(party_model).where(party_model.company_id == company_id).order_by(party_model.name)))
    if not parties:
        return {"parties": [], "party": None, "rows": [], "closing_balance": 0}
    selected = next((party for party in parties if party.id == party_id), parties[0])
    dimension = JournalLine.customer_id if party_type == "customer" else JournalLine.vendor_id
    rows = session.execute(
        select(JournalLine, JournalEntry, Account)
        .join(JournalEntry, JournalEntry.id == JournalLine.journal_entry_id)
        .join(Account, Account.id == JournalLine.account_id)
        .where(JournalEntry.company_id == company_id, dimension == selected.id)
        .order_by(JournalEntry.entry_date, JournalEntry.id, JournalLine.id)
    ).all()
    running = Decimal("0")
    result = []
    for line, entry, account in rows:
        debit, credit = money(line.debit), money(line.credit)
        running += debit - credit
        result.append({
            "date": entry.entry_date.isoformat(), "voucher_number": entry.voucher_number,
            "voucher_type": entry.voucher_type, "particulars": entry.narration,
            "account": account.name, "debit": float(debit), "credit": float(credit),
            "balance": float(running),
        })
    return {
        "parties": [{"id": party.id, "name": party.name} for party in parties],
        "party": {"id": selected.id, "name": selected.name}, "rows": result,
        "closing_balance": float(running),
    }


def ai_ledger_answer(session: Session, company_id: int, question: str) -> dict[str, Any]:
    """Safe accounting copilot: natural-language explanations over verified ledger totals."""
    data = ledger_snapshot(session, company_id)
    metrics = data["metrics"]
    prompt = question.lower().strip()
    if any(word in prompt for word in ("gst", "tax")):
        answer = f"Output GST is ₹{metrics['output_gst']:,.2f}, eligible input GST is ₹{metrics['input_gst']:,.2f}, leaving an indicative GST payable of ₹{metrics['gst_payable']:,.2f}. Verify return-period adjustments before filing."
    elif any(word in prompt for word in ("customer", "receive", "outstanding", "collect")):
        answer = f"Customer receivables are ₹{metrics['receivables']:,.2f}. Open Customer Ledger to identify the parties and vouchers making up this balance before sending reminders."
    elif any(word in prompt for word in ("vendor", "payable", "supplier")):
        answer = f"Vendor payables are ₹{metrics['payables']:,.2f}. Review Vendor Ledger and due dates before scheduling payments."
    elif any(word in prompt for word in ("profit", "loss", "performance", "income")):
        direction = "profit" if metrics["profit"] >= 0 else "loss"
        answer = f"Posted income is ₹{metrics['income']:,.2f} and posted expenses are ₹{metrics['expenses']:,.2f}, producing a current {direction} of ₹{abs(metrics['profit']):,.2f}."
    elif any(word in prompt for word in ("balance", "correct", "audit", "health")):
        answer = f"The ledger is {'balanced' if data['control']['balanced'] else 'not balanced'}: total debits ₹{data['control']['debit']:,.2f} and credits ₹{data['control']['credit']:,.2f}."
    else:
        answer = f"Your books show receivables of ₹{metrics['receivables']:,.2f}, payables of ₹{metrics['payables']:,.2f}, and current profit of ₹{metrics['profit']:,.2f}. Ask about GST, customers, vendors, profit, or ledger health for a focused explanation."
    return {
        "answer": answer,
        "verified_from": "Posted double-entry journals in this company only",
        "generated_at": datetime.now().isoformat(),
        "suggestions": ["What is my GST payable?", "How much do customers owe?", "Is my ledger balanced?", "Show my profit position"],
    }


def financial_report(session: Session, company_id: int, report_type: str) -> tuple[str, list[str], list[list[Any]]]:
    """Return export-ready financial statements from posted journal lines."""
    snapshot = ledger_snapshot(session, company_id)
    accounts = snapshot["accounts"]
    if report_type == "trial_balance":
        return "Trial Balance", ["Code", "Account", "Type", "Debit", "Credit"], [
            [row["code"], row["name"], row["type"], max(row["balance"], 0), max(-row["balance"], 0)]
            for row in accounts if abs(row["balance"]) > 0.004
        ]
    if report_type == "profit_loss":
        rows: list[list[Any]] = []
        for row in accounts:
            if row["type"] == "Income" and abs(row["balance"]) > 0.004:
                rows.append(["Income", f"{row['code']} · {row['name']}", -row["balance"]])
        rows.append(["Income", "Total income", snapshot["metrics"]["income"]])
        for row in accounts:
            if row["type"] == "Expense" and abs(row["balance"]) > 0.004:
                rows.append(["Expense", f"{row['code']} · {row['name']}", row["balance"]])
        rows.extend([
            ["Expense", "Total expenses", snapshot["metrics"]["expenses"]],
            ["Result", "Net profit / (loss)", snapshot["metrics"]["profit"]],
        ])
        return "Profit and Loss Statement", ["Section", "Particulars", "Amount"], rows
    if report_type == "balance_sheet":
        rows = []
        for row in accounts:
            if row["type"] == "Asset" and abs(row["balance"]) > 0.004:
                rows.append(["Assets", f"{row['code']} · {row['name']}", row["balance"]])
        for row in accounts:
            if row["type"] in {"Liability", "Equity"} and abs(row["balance"]) > 0.004:
                rows.append([row["type"], f"{row['code']} · {row['name']}", -row["balance"]])
        rows.append(["Equity", "Current profit / (loss)", snapshot["metrics"]["profit"]])
        return "Balance Sheet", ["Section", "Particulars", "Amount"], rows
    if report_type in {"cash_book", "bank_book"}:
        system_key = "cash" if report_type == "cash_book" else "bank"
        account = session.scalar(select(Account).where(Account.company_id == company_id, Account.system_key == system_key))
        if account is None:
            return ("Cash Book" if system_key == "cash" else "Bank Book"), ["Date", "Voucher", "Particulars", "Receipts", "Payments", "Balance"], []
        lines = session.execute(
            select(JournalLine, JournalEntry).join(JournalEntry, JournalEntry.id == JournalLine.journal_entry_id)
            .where(JournalLine.account_id == account.id)
            .order_by(JournalEntry.entry_date, JournalEntry.id, JournalLine.id)
        ).all()
        balance = Decimal("0")
        rows = []
        for line, entry in lines:
            debit, credit = money(line.debit), money(line.credit)
            balance += debit - credit
            rows.append([entry.entry_date, entry.voucher_number, entry.narration, debit, credit, balance])
        return ("Cash Book" if system_key == "cash" else "Bank Book"), ["Date", "Voucher", "Particulars", "Receipts", "Payments", "Balance"], rows
    if report_type == "journal":
        return "General Journal", ["Date", "Voucher", "Type", "Particulars", "Reference", "Amount"], [
            [entry["date"], entry["voucher_number"], entry["voucher_type"], entry["narration"], entry["reference_number"], entry["amount"]]
            for entry in reversed(snapshot["entries"])
        ]
    raise ValueError("Unknown financial report type.")
