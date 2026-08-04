from __future__ import annotations

import os
import smtplib
import ssl
from datetime import date, datetime
from decimal import Decimal
from email.message import EmailMessage
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from models import AgentAction, Company, Document, TenantMember, User
from services.validation import validate_email, validate_gstin


STANDARD_GST_RATES = {Decimal("0"), Decimal("5"), Decimal("12"), Decimal("18"), Decimal("28")}


def _amount(value: Decimal | int | float | None) -> Decimal:
    return Decimal(str(value or 0))


def _paid(document: Document) -> Decimal:
    return sum((_amount(payment.amount) for payment in document.payments), Decimal("0"))


def _money(value: Decimal) -> str:
    return f"INR {value:,.2f}"


def email_configuration() -> dict[str, Any]:
    host = os.environ.get("SMTP_HOST", "").strip()
    username = os.environ.get("SMTP_USERNAME", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    sender = os.environ.get("SMTP_FROM_EMAIL", "").strip() or username
    return {
        "configured": bool(host and sender and (password or not username)),
        "host": host,
        "port": int(os.environ.get("SMTP_PORT", "587")),
        "username": username,
        "password": password,
        "sender": sender,
        "sender_name": os.environ.get("SMTP_FROM_NAME", "Aasritha Ledger").strip(),
        "use_tls": os.environ.get("SMTP_USE_TLS", "true").lower() not in {"0", "false", "no"},
        "use_ssl": os.environ.get("SMTP_USE_SSL", "false").lower() in {"1", "true", "yes"},
    }


def send_purchase_credentials(
    *,
    recipient: str,
    business_name: str,
    username: str,
    temporary_password: str,
    license_key: str,
    plan: str,
    expires_on: date,
) -> dict[str, str]:
    """Deliver one-time purchase credentials without persisting plaintext secrets."""
    config = email_configuration()
    if not config["configured"]:
        raise ValueError("SMTP delivery is not configured.")
    if not validate_email(recipient, optional=False):
        raise ValueError("A valid customer email address is required.")

    application_url = os.environ.get("GST_PUBLIC_APP_URL", "http://127.0.0.1:5173/").strip()
    subject = f"Your {config['sender_name']} licence and secure login"
    body = f"""Dear {business_name},

Thank you for your purchase. Your private GST billing workspace is ready.

Application: {application_url}
Username: {username}
Temporary password: {temporary_password}
Licence key: {license_key}
Plan: {plan}
Access valid until: {expires_on.strftime('%d %b %Y')}

On first use, enter the licence key to activate this device. Then sign in with the
temporary password and create a private password immediately.

Keep this email confidential. The licence key and password are not stored in
plaintext by the service.

Regards,
{config['sender_name']}"""
    message = EmailMessage()
    message["From"] = f"{config['sender_name']} <{config['sender']}>"
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)

    smtp_class = smtplib.SMTP_SSL if config["use_ssl"] else smtplib.SMTP
    context = ssl.create_default_context()
    with smtp_class(config["host"], config["port"], timeout=20) as smtp:
        if config["use_tls"] and not config["use_ssl"]:
            smtp.starttls(context=context)
        if config["username"]:
            smtp.login(config["username"], config["password"])
        smtp.send_message(message)
    return {"status": "sent", "recipient": recipient, "subject": subject}


def payment_reminders(session: Session, company: Company) -> list[dict[str, Any]]:
    documents = list(
        session.scalars(
            select(Document)
            .options(selectinload(Document.customer), selectinload(Document.payments))
            .where(
                Document.company_id == company.id,
                Document.document_type == "Invoice",
                Document.voided.is_(False),
            )
            .order_by(Document.due_date, Document.document_date)
        )
    )
    today = date.today()
    reminders: list[dict[str, Any]] = []
    for document in documents:
        outstanding = _amount(document.grand_total) - _paid(document)
        if outstanding <= 0:
            continue
        days_overdue = (today - document.due_date).days if document.due_date else None
        if days_overdue is None:
            timing = "Due date missing"
            priority = "Review"
        elif days_overdue > 0:
            timing = f"{days_overdue} days overdue"
            priority = "Urgent" if days_overdue >= 15 else "Overdue"
        elif days_overdue == 0:
            timing = "Due today"
            priority = "Due today"
        elif days_overdue >= -7:
            timing = f"Due in {abs(days_overdue)} days"
            priority = "Upcoming"
        else:
            continue
        customer_name = document.customer.name
        due_text = document.due_date.strftime("%d %b %Y") if document.due_date else "the agreed due date"
        subject = f"Payment reminder - Invoice {document.document_number}"
        message = (
            f"Dear {customer_name},\n\n"
            f"This is a friendly reminder that {_money(outstanding)} remains pending against "
            f"invoice {document.document_number}, due on {due_text}.\n\n"
            "Please arrange payment at your earliest convenience. If payment has already been made, "
            "kindly share the transaction reference so we can update our records.\n\n"
            f"Regards,\n{company.name}\n{company.phone or company.email}"
        )
        reminders.append(
            {
                "document_id": document.id,
                "document_number": document.document_number,
                "customer": customer_name,
                "recipient": document.customer.email or "",
                "due_date": document.due_date.isoformat() if document.due_date else None,
                "days_overdue": days_overdue,
                "timing": timing,
                "priority": priority,
                "outstanding": float(outstanding),
                "subject": subject,
                "message": message,
                "can_send": bool(validate_email(document.customer.email or "", optional=False)),
            }
        )
    reminders.sort(
        key=lambda row: (
            0 if row["priority"] == "Urgent" else 1 if row["priority"] == "Overdue" else 2,
            -(row["days_overdue"] or 0),
        )
    )
    return reminders


def gst_billing_alerts(session: Session, company: Company) -> list[dict[str, Any]]:
    documents = list(
        session.scalars(
            select(Document)
            .options(selectinload(Document.customer), selectinload(Document.items))
            .where(Document.company_id == company.id, Document.voided.is_(False))
            .order_by(Document.document_date.desc(), Document.id.desc())
        )
    )
    alerts: list[dict[str, Any]] = []
    for document in documents:
        if document.tax_mode == "NON_GST":
            continue
        prefix = f"{document.document_type} {document.document_number}"
        customer_gstin = (document.customer.gstin or "").strip().upper()
        if customer_gstin and not validate_gstin(customer_gstin, optional=False):
            alerts.append({"severity": "Critical", "type": "GSTIN", "document_id": document.id, "document_number": document.document_number, "title": "Invalid customer GSTIN", "detail": f"{prefix} contains GSTIN {customer_gstin}. Correct it before sharing or filing."})
        elif not customer_gstin:
            alerts.append({"severity": "Review", "type": "GSTIN", "document_id": document.id, "document_number": document.document_number, "title": "Customer GSTIN not recorded", "detail": f"Confirm whether {document.customer.name} is an unregistered/B2C customer for {prefix}."})
        if any(not (line.hsn_sac or "").strip() for line in document.items):
            alerts.append({"severity": "Review", "type": "HSN/SAC", "document_id": document.id, "document_number": document.document_number, "title": "HSN/SAC requires attention", "detail": f"One or more lines in {prefix} do not have an HSN/SAC code."})
        unusual_rates = sorted({str(_amount(line.gst_rate)) for line in document.items if _amount(line.gst_rate) not in STANDARD_GST_RATES})
        if unusual_rates:
            alerts.append({"severity": "Critical", "type": "Tax rate", "document_id": document.id, "document_number": document.document_number, "title": "Non-standard GST rate detected", "detail": f"{prefix} uses GST rate(s) {', '.join(unusual_rates)}%. Verify before filing."})
        same_state = document.place_of_supply_code == company.state_code
        has_igst = _amount(document.igst) > 0
        has_split_tax = _amount(document.cgst) > 0 or _amount(document.sgst) > 0
        if (same_state and has_igst) or (not same_state and has_split_tax):
            alerts.append({"severity": "Critical", "type": "Place of supply", "document_id": document.id, "document_number": document.document_number, "title": "Tax split may not match place of supply", "detail": f"Review CGST/SGST versus IGST treatment on {prefix}."})
    return alerts[:100]


def recent_agent_actions(session: Session, company_id: int) -> list[dict[str, Any]]:
    rows = session.execute(
        select(AgentAction, User.username)
        .join(User, User.id == AgentAction.user_id)
        .where(AgentAction.company_id == company_id)
        .order_by(AgentAction.created_at.desc(), AgentAction.id.desc())
        .limit(12)
    ).all()
    return [
        {
            "id": row.AgentAction.id,
            "agent_type": row.AgentAction.agent_type,
            "action": row.AgentAction.action,
            "status": row.AgentAction.status,
            "recipient": row.AgentAction.recipient,
            "subject": row.AgentAction.subject,
            "performed_by": row.username,
            "created_at": row.AgentAction.created_at.isoformat(),
            "sent_at": row.AgentAction.sent_at.isoformat() if row.AgentAction.sent_at else None,
            "error": row.AgentAction.error,
        }
        for row in rows
    ]


def send_approved_reminders(
    session: Session,
    company: Company,
    user_id: int,
    document_ids: list[int],
) -> list[dict[str, Any]]:
    config = email_configuration()
    if not config["configured"]:
        raise ValueError("Email delivery is not configured. Add the SMTP server settings first.")
    drafts = {row["document_id"]: row for row in payment_reminders(session, company)}
    selected = []
    for document_id in dict.fromkeys(document_ids):
        draft = drafts.get(int(document_id))
        if draft is None:
            raise ValueError("One of the selected invoices is no longer eligible for a reminder.")
        if not draft["can_send"]:
            raise ValueError(f"Add a valid email address for {draft['customer']} before sending.")
        selected.append(draft)
    if not selected:
        raise ValueError("Select at least one payment reminder.")
    smtp_class = smtplib.SMTP_SSL if config["use_ssl"] else smtplib.SMTP
    results: list[dict[str, Any]] = []
    context = ssl.create_default_context()
    with smtp_class(config["host"], config["port"], timeout=20) as smtp:
        if config["use_tls"] and not config["use_ssl"]:
            smtp.starttls(context=context)
        if config["username"]:
            smtp.login(config["username"], config["password"])
        for draft in selected:
            message = EmailMessage()
            message["From"] = f"{config['sender_name']} <{config['sender']}>"
            message["To"] = draft["recipient"]
            message["Subject"] = draft["subject"]
            message.set_content(draft["message"])
            try:
                smtp.send_message(message)
                status, error, sent_at = "Sent", "", datetime.now()
            except Exception as exc:  # SMTP providers return actionable per-recipient errors.
                status, error, sent_at = "Failed", str(exc)[:1000], None
            session.add(
                AgentAction(
                    company_id=company.id,
                    user_id=user_id,
                    document_id=draft["document_id"],
                    agent_type="Payment Collection",
                    action="Email reminder",
                    status=status,
                    recipient=draft["recipient"],
                    subject=draft["subject"],
                    message=draft["message"],
                    error=error,
                    sent_at=sent_at,
                )
            )
            results.append({"document_id": draft["document_id"], "recipient": draft["recipient"], "status": status, "error": error})
    session.commit()
    return results
