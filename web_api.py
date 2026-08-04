from __future__ import annotations

import hashlib
import json
import mimetypes
import secrets
from datetime import date, datetime, timedelta
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from config.settings import DatabaseSettings, get_app_settings, get_web_settings
from models import (
    ApiSession,
    Company,
    Customer,
    DeviceActivation,
    Document,
    Item,
    License,
    Payment,
    Purchase,
    Tenant,
    TenantMember,
    User,
    Vendor,
    VendorPayment,
)
from pdf import generate_invoice_pdf, generate_report_pdf
from reports import export_workbook
from services.agent_service import (
    email_configuration,
    gst_billing_alerts,
    payment_reminders,
    recent_agent_actions,
    send_approved_reminders,
    send_purchase_credentials,
)
from services.auth import authenticate, hash_password
from services.database import DatabaseManager
from services.document_service import (
    create_document,
    duplicate_or_convert,
    effective_payment_status,
    record_payment,
)
from services.gst import LineInput
from services.licensing import activate_device, create_license, verify_activation
from services.ledger_service import (
    ai_ledger_answer,
    create_manual_journal,
    ledger_snapshot,
    party_ledger,
    post_customer_payment,
    post_invoice,
    post_purchase,
    post_vendor_payment,
    reverse_entry,
    sync_company_ledger,
)
from services.purchase_service import create_purchase, record_vendor_payment
from services.reporting import dashboard, monthly_gst, purchase_register, sales_register
from services.validation import validate_email, validate_gstin, validate_state_code


WEB_SETTINGS = get_web_settings()
HOST = WEB_SETTINGS.host
PORT = WEB_SETTINGS.port
WEB_ORIGINS = WEB_SETTINGS.allowed_origins
SESSION_TTL = timedelta(hours=WEB_SETTINGS.session_ttl_hours)
SETTINGS = get_app_settings()
DATABASE_SETTINGS = (
    DatabaseSettings.from_url(WEB_SETTINGS.database_url)
    if WEB_SETTINGS.database_url
    else SETTINGS.database
)
DB = DatabaseManager(DATABASE_SETTINGS)
DB.initialize(create_database=WEB_SETTINGS.create_database)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value or 0))


def _date(value: Any, *, required: bool = False) -> date | None:
    if value in (None, ""):
        if required:
            raise ValueError("A date is required.")
        return None
    return date.fromisoformat(str(value))


def _number(value: Any) -> float:
    return float(value or 0)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value else None


def _temporary_password() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#"
    return "".join(secrets.choice(alphabet) for _ in range(14))


def _serialize_tenant(tenant: Tenant, *, member_count: int = 0, company_name: str = "") -> dict[str, Any]:
    days_left = (tenant.expires_on - date.today()).days
    return {
        "id": tenant.id,
        "business_name": tenant.business_name,
        "contact_name": tenant.contact_name,
        "email": tenant.email,
        "phone": tenant.phone,
        "plan": tenant.plan,
        "status": tenant.status,
        "started_on": _iso(tenant.started_on),
        "expires_on": _iso(tenant.expires_on),
        "days_left": days_left,
        "member_limit": tenant.member_limit,
        "member_count": member_count,
        "paid_amount": _number(tenant.paid_amount),
        "billing_cycle": tenant.billing_cycle,
        "notes": tenant.notes,
        "active": tenant.active,
        "company_name": company_name or tenant.business_name,
    }

def _serialize_company(company: Company) -> dict[str, Any]:
    return {
        "id": company.id,
        "name": company.name,
        "logo_path": company.logo_path,
        "address_line1": company.address_line1,
        "address_line2": company.address_line2,
        "city": company.city,
        "state": company.state,
        "state_code": company.state_code,
        "pin_code": company.pin_code,
        "gstin": company.gstin or "",
        "pan": company.pan or "",
        "phone": company.phone,
        "email": company.email,
        "website": company.website,
        "bank_name": company.bank_name,
        "account_number": company.account_number,
        "ifsc": company.ifsc,
        "branch": company.branch,
        "upi_id": company.upi_id,
        "default_terms": company.default_terms,
        "qtn_prefix": company.qtn_prefix,
        "pi_prefix": company.pi_prefix,
        "inv_prefix": company.inv_prefix,
        "active": company.active,
    }


def _serialize_customer(customer: Customer) -> dict[str, Any]:
    return {
        "id": customer.id,
        "company_id": customer.company_id,
        "name": customer.name,
        "billing_address": customer.billing_address,
        "shipping_address": customer.shipping_address,
        "gstin": customer.gstin or "",
        "state": customer.state,
        "state_code": customer.state_code,
        "contact_person": customer.contact_person,
        "phone": customer.phone,
        "email": customer.email,
        "opening_balance": _number(customer.opening_balance),
        "active": customer.active,
    }


def _serialize_item(item: Item) -> dict[str, Any]:
    return {
        "id": item.id,
        "company_id": item.company_id,
        "name": item.name,
        "description": item.description,
        "hsn_sac": item.hsn_sac,
        "unit": item.unit,
        "default_rate": _number(item.default_rate),
        "gst_rate": _number(item.gst_rate),
        "active": item.active,
    }


def _serialize_vendor(vendor: Vendor) -> dict[str, Any]:
    return {
        "id": vendor.id,
        "company_id": vendor.company_id,
        "name": vendor.name,
        "address": vendor.address,
        "gstin": vendor.gstin or "",
        "state": vendor.state,
        "state_code": vendor.state_code,
        "contact_person": vendor.contact_person,
        "phone": vendor.phone,
        "email": vendor.email,
        "opening_balance": _number(vendor.opening_balance),
        "active": vendor.active,
    }


def _serialize_document(document: Document, *, detail: bool = False) -> dict[str, Any]:
    paid = sum((_decimal(payment.amount) for payment in document.payments), Decimal("0"))
    result: dict[str, Any] = {
        "id": document.id,
        "company_id": document.company_id,
        "customer_id": document.customer_id,
        "customer": document.customer.name,
        "customer_gstin": document.customer.gstin or "",
        "document_type": document.document_type,
        "tax_mode": document.tax_mode,
        "document_number": document.document_number,
        "document_date": _iso(document.document_date),
        "due_date": _iso(document.due_date),
        "reference_number": document.reference_number,
        "taxable_amount": _number(document.taxable_amount),
        "cgst": _number(document.cgst),
        "sgst": _number(document.sgst),
        "igst": _number(document.igst),
        "grand_total": _number(document.grand_total),
        "paid": _number(paid),
        "outstanding": _number(_decimal(document.grand_total) - paid),
        "payment_status": effective_payment_status(document, paid),
        "voided": document.voided,
        "converted_from_id": document.converted_from_id,
    }
    if detail:
        result.update(
            {
                "billing_address": document.billing_address,
                "shipping_address": document.shipping_address,
                "subtotal": _number(document.subtotal),
                "total_discount": _number(document.total_discount),
                "round_off": _number(document.round_off),
                "notes": document.notes,
                "terms": document.terms,
                "items": [
                    {
                        "id": line.id,
                        "item_id": line.item_id,
                        "description": line.description,
                        "hsn_sac": line.hsn_sac,
                        "quantity": _number(line.quantity),
                        "unit": line.unit,
                        "rate": _number(line.rate),
                        "discount_type": line.discount_type,
                        "discount_value": _number(line.discount_value),
                        "discount_amount": _number(line.discount_amount),
                        "taxable_value": _number(line.taxable_value),
                        "gst_rate": _number(line.gst_rate),
                        "cgst": _number(line.cgst),
                        "sgst": _number(line.sgst),
                        "igst": _number(line.igst),
                        "total": _number(line.total),
                    }
                    for line in document.items
                ],
                "payments": [
                    {
                        "id": payment.id,
                        "payment_date": _iso(payment.payment_date),
                        "amount": _number(payment.amount),
                        "mode": payment.mode,
                        "reference_number": payment.reference_number,
                        "notes": payment.notes,
                    }
                    for payment in document.payments
                ],
            }
        )
    return result


def _serialize_purchase(purchase: Purchase, *, detail: bool = False) -> dict[str, Any]:
    paid = sum((_decimal(payment.amount) for payment in purchase.payments), Decimal("0"))
    result: dict[str, Any] = {
        "id": purchase.id,
        "company_id": purchase.company_id,
        "vendor_id": purchase.vendor_id,
        "vendor": purchase.vendor.name,
        "vendor_bill_number": purchase.vendor_bill_number,
        "bill_date": _iso(purchase.bill_date),
        "due_date": _iso(purchase.due_date),
        "taxable_amount": _number(purchase.taxable_amount),
        "cgst": _number(purchase.cgst),
        "sgst": _number(purchase.sgst),
        "igst": _number(purchase.igst),
        "grand_total": _number(purchase.grand_total),
        "paid": _number(paid),
        "outstanding": _number(_decimal(purchase.grand_total) - paid),
        "payment_status": purchase.payment_status,
        "voided": purchase.voided,
    }
    if detail:
        result.update(
            {
                "subtotal": _number(purchase.subtotal),
                "total_discount": _number(purchase.total_discount),
                "round_off": _number(purchase.round_off),
                "notes": purchase.notes,
                "items": [
                    {
                        "id": line.id,
                        "item_id": line.item_id,
                        "description": line.description,
                        "hsn_sac": line.hsn_sac,
                        "quantity": _number(line.quantity),
                        "unit": line.unit,
                        "rate": _number(line.rate),
                        "discount_amount": _number(line.discount_amount),
                        "taxable_value": _number(line.taxable_value),
                        "gst_rate": _number(line.gst_rate),
                        "cgst": _number(line.cgst),
                        "sgst": _number(line.sgst),
                        "igst": _number(line.igst),
                        "total": _number(line.total),
                    }
                    for line in purchase.items
                ],
                "payments": [
                    {
                        "id": payment.id,
                        "payment_date": _iso(payment.payment_date),
                        "amount": _number(payment.amount),
                        "mode": payment.mode,
                        "reference_number": payment.reference_number,
                    }
                    for payment in purchase.payments
                ],
            }
        )
    return result


def _line_inputs(payload: dict[str, Any]) -> list[LineInput]:
    lines: list[LineInput] = []
    for raw in payload.get("lines", []):
        quantity = _decimal(raw.get("quantity"))
        rate = _decimal(raw.get("rate"))
        if quantity <= 0:
            raise ValueError("Line item quantity must be greater than zero.")
        if rate < 0:
            raise ValueError("Line item rate cannot be negative.")
        lines.append(
            LineInput(
                item_id=int(raw["item_id"]) if raw.get("item_id") else None,
                description=_text(raw.get("description")) or "Item / Service",
                hsn_sac=_text(raw.get("hsn_sac")),
                quantity=quantity,
                unit=_text(raw.get("unit")) or "Nos",
                rate=rate,
                gst_rate=_decimal(raw.get("gst_rate")),
                discount_type=_text(raw.get("discount_type")) or "percent",
                discount_value=_decimal(raw.get("discount_value")),
            )
        )
    if not lines:
        raise ValueError("Add at least one line item.")
    return lines


def _validate_party(payload: dict[str, Any]) -> None:
    if not _text(payload.get("name")):
        raise ValueError("Name is required.")
    state_code = _text(payload.get("state_code"))
    if not validate_state_code(state_code):
        raise ValueError("Enter a valid two-digit state code.")
    if not validate_gstin(_text(payload.get("gstin"))):
        raise ValueError("Enter a valid 15-character GSTIN.")
    if not validate_email(_text(payload.get("email"))):
        raise ValueError("Enter a valid email address.")


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "AasrithaLedger/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[web-api] {self.address_string()} - {format % args}")

    def _origin(self) -> str | None:
        origin = self.headers.get("Origin", "").rstrip("/")
        return origin if origin in WEB_ORIGINS else None

    def _headers(self, status: int, content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        origin = self._origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Device-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if WEB_SETTINGS.production:
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    def _json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._headers(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        self._json({"error": message}, status)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 2_000_000:
            raise ValueError("Request is too large.")
        raw = self.rfile.read(length) if length else b"{}"
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Request body must be an object.")
        return payload

    def _user(self) -> User | None:
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return None
        token_hash = _token_hash(header[7:].strip())
        now = datetime.now()
        with DB.session() as session:
            api_session = session.scalar(
                select(ApiSession).where(
                    ApiSession.token_hash == token_hash,
                    ApiSession.revoked_at.is_(None),
                    ApiSession.expires_at >= now,
                )
            )
            if api_session is None:
                return None
            api_session.last_seen_at = now
            self.current_session_hash = token_hash
            return session.get(User, api_session.user_id)

    def _authorized(self) -> User | None:
        user = self._user()
        if user is None or not user.active:
            self._error("Your session has expired. Please sign in again.", HTTPStatus.UNAUTHORIZED)
            return None
        return user

    @staticmethod
    def _is_super_admin(user: User | None) -> bool:
        return bool(user and user.role == "SuperAdmin")

    def _membership_for_company(self, session, company_id: int) -> tuple[Company, Tenant, TenantMember]:
        user = getattr(self, "current_user", None)
        if user is None or self._is_super_admin(user):
            raise PermissionError("Operational customer data is not available in the Super Admin portal.")
        row = session.execute(
            select(Company, Tenant, TenantMember)
            .join(Tenant, Tenant.id == Company.tenant_id)
            .join(
                TenantMember,
                (TenantMember.tenant_id == Tenant.id) & (TenantMember.user_id == user.id),
            )
            .where(
                Company.id == company_id,
                Company.active.is_(True),
                TenantMember.active.is_(True),
            )
        ).first()
        if row is None:
            raise PermissionError("You do not have access to this company.")
        company, tenant, membership = row
        if not tenant.active or tenant.status not in {"Active", "Trial"}:
            raise PermissionError("This subscription is suspended. Contact your administrator.")
        if tenant.expires_on < date.today():
            raise PermissionError("This subscription has expired. Contact your administrator.")
        return company, tenant, membership

    def _require_company_access(self, company_id: int, *, write: bool = False) -> tuple[Company, Tenant, TenantMember]:
        with DB.session() as session:
            company, tenant, membership = self._membership_for_company(session, int(company_id))
            if write and membership.role == "Viewer":
                raise PermissionError("Your Viewer role does not allow changes.")
            session.expunge(company)
            session.expunge(tenant)
            session.expunge(membership)
            return company, tenant, membership

    def _require_tenant_admin(self, company_id: int) -> tuple[Company, Tenant, TenantMember]:
        company, tenant, membership = self._require_company_access(company_id)
        if membership.role not in {"Owner", "Admin"}:
            raise PermissionError("Only workspace Owners and Admins can manage members.")
        return company, tenant, membership

    def _require_super_admin(self) -> User:
        user = getattr(self, "current_user", None)
        if not self._is_super_admin(user):
            raise PermissionError("Super Admin access is required.")
        return user
    def do_OPTIONS(self) -> None:
        self._headers(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = {key: values[-1] for key, values in parse_qs(parsed.query).items()}
            if method == "GET" and path == "/api/health":
                self._json({"status": "ok"})
                return
            if method == "POST" and path == "/api/login":
                self._login()
                return
            if method == "POST" and path == "/api/license/activate":
                self._activate_license()
                return
            if method == "POST" and path == "/api/license/verify":
                self._verify_license()
                return
            user = self._authorized()
            if user is None:
                return
            self.current_user = user
            if method == "POST" and path == "/api/logout":
                with DB.session() as session:
                    api_session = session.scalar(
                        select(ApiSession).where(
                            ApiSession.token_hash == getattr(self, "current_session_hash", "")
                        )
                    )
                    if api_session is not None:
                        api_session.revoked_at = datetime.now()
                self._json({"ok": True})
                return
            if method == "POST" and path == "/api/change-password":
                self._change_password(user)
                return
            if user.must_change_password:
                raise PermissionError("Change your temporary password before accessing the workspace.")
            if path == "/api/superadmin/overview":
                self._superadmin_overview(method)
            elif path == "/api/superadmin/tenants":
                self._superadmin_tenants(method)
            elif path.startswith("/api/superadmin/tenants/"):
                self._superadmin_tenant_action(method, path)
            elif path == "/api/team":
                self._team(method, query)
            elif path.startswith("/api/team/"):
                self._team_action(method, path, query)
            elif method == "GET" and path == "/api/bootstrap":
                self._bootstrap(query)
            elif method == "GET" and path == "/api/dashboard":
                self._dashboard(query)
            elif path == "/api/companies":
                self._companies(method)
            elif path.startswith("/api/companies/"):
                self._company_detail(method, int(path.rsplit("/", 1)[-1]))
            elif path == "/api/customers":
                self._master_collection(method, Customer, query)
            elif path.startswith("/api/customers/"):
                self._master_detail(method, Customer, int(path.rsplit("/", 1)[-1]))
            elif path == "/api/items":
                self._master_collection(method, Item, query)
            elif path.startswith("/api/items/"):
                self._master_detail(method, Item, int(path.rsplit("/", 1)[-1]))
            elif path == "/api/vendors":
                self._master_collection(method, Vendor, query)
            elif path.startswith("/api/vendors/"):
                self._master_detail(method, Vendor, int(path.rsplit("/", 1)[-1]))
            elif path == "/api/documents":
                self._documents(method, query)
            elif path.startswith("/api/documents/"):
                self._document_action(method, path)
            elif path == "/api/purchases":
                self._purchases(method, query)
            elif path.startswith("/api/purchases/"):
                self._purchase_action(method, path)
            elif method == "GET" and path == "/api/agents":
                self._agents_overview(query)
            elif method == "POST" and path == "/api/agents/payment-reminders/send":
                self._send_agent_reminders()
            elif method == "GET" and path == "/api/payments":
                self._payments(query)
            elif method == "GET" and path == "/api/ledger/overview":
                self._ledger_overview(query)
            elif method == "GET" and path == "/api/ledger/party":
                self._party_ledger(query)
            elif method == "POST" and path == "/api/ledger/manual-journal":
                self._manual_journal()
            elif method == "POST" and path == "/api/ledger/ai":
                self._ledger_ai()
            elif method == "GET" and path == "/api/reports":
                self._reports(query)
            elif method == "GET" and path == "/api/reports/export":
                self._report_export(query)
            else:
                self._error("Endpoint not found.", HTTPStatus.NOT_FOUND)
        except PermissionError as exc:
            self._error(str(exc), HTTPStatus.FORBIDDEN)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            self._error(str(exc) or "Invalid request.")
        except IntegrityError as exc:
            print(f"[web-api] integrity error: {exc}")
            self._error("That record already exists or conflicts with an existing entry.", HTTPStatus.CONFLICT)
        except Exception as exc:
            print(f"[web-api] unexpected error: {type(exc).__name__}: {exc}")
            self._error("The operation could not be completed.", HTTPStatus.INTERNAL_SERVER_ERROR)

    def _change_password(self, user: User) -> None:
        payload = self._body()
        current_password = str(payload.get("current_password") or "")
        new_password = str(payload.get("new_password") or "")
        if len(new_password) < 10:
            raise ValueError("New password must contain at least 10 characters.")
        if current_password == new_password:
            raise ValueError("Choose a different password.")
        with DB.session() as session:
            verified = authenticate(session, user.username, current_password)
            if verified is None:
                raise PermissionError("The current password is incorrect.")
            verified.password_hash = hash_password(new_password)
            verified.must_change_password = False
            session.commit()
        self._json({"ok": True})
    def _login(self) -> None:
        payload = self._body()
        with DB.session() as session:
            user = authenticate(session, _text(payload.get("username")), str(payload.get("password") or ""))
            if user is None:
                self._error("Incorrect username or password.", HTTPStatus.UNAUTHORIZED)
                return
            companies: list[Company] = []
            tenant_payload = None
            membership_role = user.role
            if not self._is_super_admin(user):
                access = session.execute(
                    select(Company, Tenant, TenantMember)
                    .join(Tenant, Tenant.id == Company.tenant_id)
                    .join(
                        TenantMember,
                        (TenantMember.tenant_id == Tenant.id) & (TenantMember.user_id == user.id),
                    )
                    .where(
                        Company.active.is_(True),
                        TenantMember.active.is_(True),
                        Tenant.active.is_(True),
                    )
                    .order_by(Company.name)
                ).all()
                valid = [row for row in access if row.Tenant.status in {"Active", "Trial"} and row.Tenant.expires_on >= date.today()]
                if not valid:
                    self._error("Your subscription is expired or suspended. Contact the account owner.", HTTPStatus.FORBIDDEN)
                    return
                licensed_tenant_ids = set(
                    session.scalars(
                        select(License.tenant_id).where(
                            License.tenant_id.in_({row.Tenant.id for row in valid})
                        )
                    )
                )
                if licensed_tenant_ids:
                    activation_token = self.headers.get("X-Device-Token", "").strip()
                    if not activation_token:
                        self._error("Activate this device with your licence key before signing in.", HTTPStatus.FORBIDDEN)
                        return
                    activation = verify_activation(session, activation_token, WEB_SETTINGS.license_secret)
                    activation_license = session.get(License, activation.license_id)
                    if activation_license is None or activation_license.tenant_id not in licensed_tenant_ids:
                        self._error("This device is activated for a different workspace.", HTTPStatus.FORBIDDEN)
                        return
                    valid = [row for row in valid if row.Tenant.id == activation_license.tenant_id]
                companies = [row.Company for row in valid]
                first_tenant = valid[0].Tenant
                membership_role = valid[0].TenantMember.role
                member_count = session.scalar(
                    select(func.count(TenantMember.id)).where(
                        TenantMember.tenant_id == first_tenant.id,
                        TenantMember.active.is_(True),
                    )
                ) or 0
                tenant_payload = _serialize_tenant(first_tenant, member_count=member_count)
            token = secrets.token_urlsafe(40)
            now = datetime.now()
            session.add(
                ApiSession(
                    token_hash=_token_hash(token),
                    user_id=user.id,
                    expires_at=now + SESSION_TTL,
                    last_seen_at=now,
                    ip_address=self.client_address[0][:64],
                    user_agent=self.headers.get("User-Agent", "")[:255],
                )
            )
            session.commit()
            self._json(
                {
                    "token": token,
                    "user": {
                        "id": user.id,
                        "username": user.username,
                        "role": membership_role,
                        "is_super_admin": self._is_super_admin(user),
                        "must_change_password": user.must_change_password,
                    },
                    "tenant": tenant_payload,
                    "companies": [_serialize_company(company) for company in companies],
                }
            )

    def _activate_license(self) -> None:
        payload = self._body()
        with DB.session() as session:
            result = activate_device(
                session,
                _text(payload.get("license_key")),
                _text(payload.get("device_id")),
                WEB_SETTINGS.license_secret,
                device_name=_text(payload.get("device_name")),
                app_version=_text(payload.get("app_version")),
            )
            self._json(
                {
                    "activation_token": result.activation_token,
                    "tenant_id": result.tenant_id,
                    "business_name": result.business_name,
                    "expires_on": result.expires_on.isoformat(),
                },
                HTTPStatus.CREATED,
            )

    def _verify_license(self) -> None:
        payload = self._body()
        activation_token = self.headers.get("X-Device-Token", "") or _text(
            payload.get("activation_token")
        )
        if not activation_token:
            raise PermissionError("A device activation token is required.")
        with DB.session() as session:
            activation = verify_activation(session, activation_token, WEB_SETTINGS.license_secret)
            license_row = session.get(License, activation.license_id)
            tenant = session.get(Tenant, license_row.tenant_id)
            self._json(
                {
                    "active": True,
                    "tenant_id": tenant.id,
                    "business_name": tenant.business_name,
                    "expires_on": min(license_row.expires_on, tenant.expires_on).isoformat(),
                }
            )

    def _company_id(self, query: dict[str, str], payload: dict[str, Any] | None = None) -> int:
        raw = (payload or {}).get("company_id") or query.get("company_id")
        if raw:
            company_id = int(raw)
            self._require_company_access(company_id)
            return company_id
        user = getattr(self, "current_user", None)
        if user is None or self._is_super_admin(user):
            raise PermissionError("Choose a customer workspace account.")
        with DB.session() as session:
            company_id = session.scalar(
                select(Company.id)
                .join(TenantMember, TenantMember.tenant_id == Company.tenant_id)
                .join(Tenant, Tenant.id == Company.tenant_id)
                .where(
                    TenantMember.user_id == user.id,
                    TenantMember.active.is_(True),
                    Tenant.active.is_(True),
                    Tenant.status.in_(["Active", "Trial"]),
                    Tenant.expires_on >= date.today(),
                    Company.active.is_(True),
                )
                .order_by(Company.name)
                .limit(1)
            )
        if company_id is None:
            raise PermissionError("No active company is available for this account.")
        return int(company_id)

    def _superadmin_overview(self, method: str) -> None:
        self._require_super_admin()
        if method != "GET":
            raise ValueError("Unsupported operation.")
        today = date.today()
        with DB.session() as session:
            tenants = list(session.scalars(select(Tenant).order_by(Tenant.created_at.desc())))
            members = session.scalar(
                select(func.count(TenantMember.id)).where(TenantMember.active.is_(True))
            ) or 0
            self._json(
                {
                    "total_customers": len(tenants),
                    "active_customers": sum(
                        1 for tenant in tenants
                        if tenant.active and tenant.status in {"Active", "Trial"} and tenant.expires_on >= today
                    ),
                    "expiring_soon": sum(1 for tenant in tenants if 0 <= (tenant.expires_on - today).days <= 30),
                    "total_revenue": _number(sum((_decimal(row.paid_amount) for row in tenants), Decimal("0"))),
                    "active_members": int(members),
                }
            )

    def _superadmin_tenants(self, method: str) -> None:
        self._require_super_admin()
        if method == "GET":
            with DB.session() as session:
                tenants = list(session.scalars(select(Tenant).order_by(Tenant.created_at.desc())))
                rows = []
                for tenant in tenants:
                    member_count = session.scalar(
                        select(func.count(TenantMember.id)).where(
                            TenantMember.tenant_id == tenant.id,
                            TenantMember.active.is_(True),
                        )
                    ) or 0
                    company = session.scalar(
                        select(Company).where(Company.tenant_id == tenant.id).order_by(Company.id).limit(1)
                    )
                    owner = session.scalar(
                        select(User.username)
                        .join(TenantMember, TenantMember.user_id == User.id)
                        .where(TenantMember.tenant_id == tenant.id, TenantMember.role == "Owner")
                        .order_by(TenantMember.id)
                        .limit(1)
                    ) or ""
                    row = _serialize_tenant(tenant, member_count=member_count, company_name=company.name if company else tenant.business_name)
                    row.update({
                        "owner_username": owner,
                        "company_id": company.id if company else None,
                        "gstin": (company.gstin or "") if company else "",
                        "state": company.state if company else "",
                        "city": company.city if company else "",
                        "address": company.address_line1 if company else "",
                    })
                    rows.append(row)
                self._json(rows)
            return
        if method != "POST":
            raise ValueError("Unsupported operation.")
        payload = self._body()
        business_name = _text(payload.get("business_name"))
        owner_username = _text(payload.get("owner_username"))
        customer_email = _text(payload.get("email"))
        if not business_name or not owner_username:
            raise ValueError("Business name and owner username are required.")
        if not validate_email(customer_email, optional=False):
            raise ValueError("A valid customer email is required for secure licence delivery.")
        started_on = _date(payload.get("started_on")) or date.today()
        expires_on = _date(payload.get("expires_on")) or (started_on + timedelta(days=365))
        if expires_on < started_on:
            raise ValueError("Subscription expiry cannot be before the start date.")
        member_limit = int(payload.get("member_limit") or 1)
        if member_limit < 1 or member_limit > 500:
            raise ValueError("Member limit must be between 1 and 500.")
        password = _temporary_password()
        with DB.session() as session:
            if session.scalar(select(User.id).where(func.lower(User.username) == owner_username.lower())):
                raise ValueError("That username is already in use.")
            tenant = Tenant(
                business_name=business_name,
                contact_name=_text(payload.get("contact_name")),
                email=customer_email,
                phone=_text(payload.get("phone")),
                plan=_text(payload.get("plan")) or "Professional",
                status="Active",
                started_on=started_on,
                expires_on=expires_on,
                member_limit=member_limit,
                paid_amount=_decimal(payload.get("paid_amount") if payload.get("paid_amount") not in (None, "") else 10000),
                billing_cycle=_text(payload.get("billing_cycle")) or "Annual",
                notes=_text(payload.get("notes")),
                active=True,
            )
            session.add(tenant)
            session.flush()
            company = Company(
                tenant_id=tenant.id,
                name=_text(payload.get("company_name")) or business_name,
                address_line1=_text(payload.get("address_line1")),
                city=_text(payload.get("city")),
                state=_text(payload.get("state")),
                state_code=_text(payload.get("state_code")) or "37",
                pin_code=_text(payload.get("pin_code")),
                gstin=_text(payload.get("gstin")) or None,
                phone=_text(payload.get("phone")),
                email=_text(payload.get("email")),
                default_terms="Payment due within 15 days.",
                active=True,
            )
            owner = User(
                username=owner_username,
                password_hash=hash_password(password),
                role="TenantUser",
                active=True,
                must_change_password=True,
            )
            session.add_all([company, owner])
            session.flush()
            session.add(TenantMember(tenant_id=tenant.id, user_id=owner.id, role="Owner", active=True))
            _license, raw_license_key = create_license(
                session,
                tenant,
                WEB_SETTINGS.license_secret,
                max_devices=int(payload.get("max_devices") or 1),
            )
            session.commit()
            try:
                delivery = send_purchase_credentials(
                    recipient=customer_email,
                    business_name=business_name,
                    username=owner.username,
                    temporary_password=password,
                    license_key=raw_license_key,
                    plan=tenant.plan,
                    expires_on=tenant.expires_on,
                )
            except Exception as exc:
                print(f"[web-api] credential email failed for tenant {tenant.id}: {type(exc).__name__}")
                delivery = {
                    "status": "failed",
                    "recipient": customer_email,
                    "message": "Email delivery failed. Share the one-time credentials securely.",
                }
            result = _serialize_tenant(tenant, member_count=1, company_name=company.name)
            result["delivery"] = delivery
            result["credentials"] = (
                {
                    "username": owner.username,
                    "temporary_password": "",
                    "license_key": "",
                    "delivered_to": customer_email,
                }
                if delivery["status"] == "sent"
                else {
                    "username": owner.username,
                    "temporary_password": password,
                    "license_key": raw_license_key,
                }
            )
            self._json(result, HTTPStatus.CREATED)

    def _superadmin_tenant_action(self, method: str, path: str) -> None:
        self._require_super_admin()
        parts = path.split("/")
        tenant_id = int(parts[4])
        action = parts[5] if len(parts) > 5 else ""
        with DB.session() as session:
            tenant = session.get(Tenant, tenant_id)
            if tenant is None:
                self._error("Customer account not found.", HTTPStatus.NOT_FOUND)
                return
            license_row = session.scalar(select(License).where(License.tenant_id == tenant.id))
            if method == "GET" and action == "license":
                devices = (
                    list(
                        session.scalars(
                            select(DeviceActivation)
                            .where(DeviceActivation.license_id == license_row.id)
                            .order_by(DeviceActivation.activated_at.desc())
                        )
                    )
                    if license_row is not None
                    else []
                )
                self._json(
                    {
                        "license": {
                            "status": license_row.status,
                            "key_hint": license_row.key_hint,
                            "starts_on": license_row.starts_on.isoformat(),
                            "expires_on": license_row.expires_on.isoformat(),
                            "max_devices": license_row.max_devices,
                        }
                        if license_row is not None
                        else None,
                        "devices": [
                            {
                                "id": row.id,
                                "device_name": row.device_name,
                                "app_version": row.app_version,
                                "activated_at": row.activated_at.isoformat(),
                                "last_seen_at": row.last_seen_at.isoformat(),
                                "active": row.revoked_at is None,
                            }
                            for row in devices
                        ],
                    }
                )
                return
            if (
                method == "POST"
                and action == "devices"
                and len(parts) > 7
                and parts[7] == "revoke"
            ):
                if license_row is None:
                    raise ValueError("This workspace does not have a licence.")
                device_id = int(parts[6])
                device = session.scalar(
                    select(DeviceActivation).where(
                        DeviceActivation.id == device_id,
                        DeviceActivation.license_id == license_row.id,
                    )
                )
                if device is None:
                    self._error("Device activation not found.", HTTPStatus.NOT_FOUND)
                    return
                device.revoked_at = datetime.now()
                self._json({"ok": True, "device_id": device.id})
                return
            if method == "PUT" and not action:
                payload = self._body()
                if "status" in payload:
                    status = _text(payload.get("status"))
                    if status not in {"Active", "Trial", "Suspended", "Expired"}:
                        raise ValueError("Choose a valid subscription status.")
                    tenant.status = status
                if "business_name" in payload:
                    tenant.business_name = _text(payload.get("business_name")) or tenant.business_name
                if "contact_name" in payload:
                    tenant.contact_name = _text(payload.get("contact_name"))
                if "email" in payload:
                    tenant.email = _text(payload.get("email"))
                if "phone" in payload:
                    tenant.phone = _text(payload.get("phone"))
                if "plan" in payload:
                    tenant.plan = _text(payload.get("plan")) or tenant.plan
                if "billing_cycle" in payload:
                    tenant.billing_cycle = _text(payload.get("billing_cycle")) or tenant.billing_cycle
                if "expires_on" in payload:
                    tenant.expires_on = _date(payload.get("expires_on"), required=True)
                if "member_limit" in payload:
                    limit = int(payload.get("member_limit") or 0)
                    active_members = session.scalar(
                        select(func.count(TenantMember.id)).where(
                            TenantMember.tenant_id == tenant.id,
                            TenantMember.active.is_(True),
                        )
                    ) or 0
                    if limit < active_members:
                        raise ValueError(f"Member limit cannot be below the {active_members} active members.")
                    tenant.member_limit = limit
                if "paid_amount" in payload:
                    tenant.paid_amount = _decimal(payload.get("paid_amount"))
                if "notes" in payload:
                    tenant.notes = _text(payload.get("notes"))
                tenant.active = tenant.status != "Suspended"
                if license_row is not None:
                    license_row.status = (
                        "Active" if tenant.active and tenant.status in {"Active", "Trial"} else "Suspended"
                    )
                    license_row.expires_on = tenant.expires_on
                session.commit()
                self._json(_serialize_tenant(tenant))
            elif method == "POST" and action == "extend":
                payload = self._body()
                days = int(payload.get("days") or 365)
                if days < 1 or days > 3650:
                    raise ValueError("Extension must be between 1 and 3650 days.")
                tenant.expires_on = max(tenant.expires_on, date.today()) + timedelta(days=days)
                tenant.status = "Active"
                tenant.active = True
                if "paid_amount" in payload:
                    tenant.paid_amount = _decimal(tenant.paid_amount) + _decimal(payload.get("paid_amount"))
                if license_row is not None:
                    license_row.expires_on = tenant.expires_on
                    license_row.status = "Active"
                session.commit()
                self._json(_serialize_tenant(tenant))
            elif method == "POST" and action == "reset-owner-password":
                owner = session.scalar(
                    select(User)
                    .join(TenantMember, TenantMember.user_id == User.id)
                    .where(TenantMember.tenant_id == tenant.id, TenantMember.role == "Owner")
                    .order_by(TenantMember.id)
                    .limit(1)
                )
                if owner is None:
                    raise ValueError("No owner account is available.")
                password = _temporary_password()
                owner.password_hash = hash_password(password)
                owner.must_change_password = True
                session.commit()
                self._json({"username": owner.username, "temporary_password": password})
            else:
                raise ValueError("Unsupported customer account operation.")

    def _team(self, method: str, query: dict[str, str]) -> None:
        company_id = self._company_id(query)
        _company, tenant, membership = self._require_company_access(company_id)
        if method == "GET":
            with DB.session() as session:
                rows = session.execute(
                    select(TenantMember, User)
                    .join(User, User.id == TenantMember.user_id)
                    .where(TenantMember.tenant_id == tenant.id)
                    .order_by(TenantMember.created_at)
                ).all()
                self._json(
                    {
                        "subscription": _serialize_tenant(
                            tenant,
                            member_count=sum(1 for row in rows if row.TenantMember.active),
                            company_name=_company.name,
                        ),
                        "can_manage": membership.role in {"Owner", "Admin"},
                        "members": [
                            {
                                "id": row.TenantMember.id,
                                "user_id": row.User.id,
                                "username": row.User.username,
                                "role": row.TenantMember.role,
                                "active": row.TenantMember.active,
                                "must_change_password": row.User.must_change_password,
                            }
                            for row in rows
                        ],
                    }
                )
            return
        if method != "POST":
            raise ValueError("Unsupported operation.")
        self._require_tenant_admin(company_id)
        payload = self._body()
        username = _text(payload.get("username"))
        role = _text(payload.get("role")) or "Staff"
        if len(username) < 3:
            raise ValueError("Username must contain at least 3 characters.")
        if role not in {"Admin", "Staff", "Viewer"}:
            raise ValueError("Choose Admin, Staff, or Viewer access.")
        password = _temporary_password()
        with DB.session() as session:
            active_count = session.scalar(
                select(func.count(TenantMember.id)).where(
                    TenantMember.tenant_id == tenant.id,
                    TenantMember.active.is_(True),
                )
            ) or 0
            if active_count >= tenant.member_limit:
                raise ValueError(f"This plan allows {tenant.member_limit} active members. Increase the limit first.")
            if session.scalar(select(User.id).where(func.lower(User.username) == username.lower())):
                raise ValueError("That username is already in use.")
            user = User(
                username=username,
                password_hash=hash_password(password),
                role="TenantUser",
                active=True,
                must_change_password=True,
            )
            session.add(user)
            session.flush()
            member = TenantMember(tenant_id=tenant.id, user_id=user.id, role=role, active=True)
            session.add(member)
            session.commit()
            self._json(
                {
                    "member": {"id": member.id, "username": user.username, "role": role, "active": True},
                    "credentials": {"username": user.username, "temporary_password": password},
                },
                HTTPStatus.CREATED,
            )

    def _team_action(self, method: str, path: str, query: dict[str, str]) -> None:
        company_id = self._company_id(query)
        _company, tenant, acting = self._require_tenant_admin(company_id)
        parts = path.split("/")
        member_id = int(parts[3])
        action = parts[4] if len(parts) > 4 else ""
        with DB.session() as session:
            member = session.scalar(
                select(TenantMember).where(TenantMember.id == member_id, TenantMember.tenant_id == tenant.id)
            )
            if member is None:
                self._error("Team member not found.", HTTPStatus.NOT_FOUND)
                return
            user = session.get(User, member.user_id)
            if method == "PUT" and not action:
                payload = self._body()
                if member.user_id == getattr(self.current_user, "id", None) and payload.get("active") is False:
                    raise ValueError("You cannot deactivate your own account.")
                if "role" in payload:
                    role = _text(payload.get("role"))
                    if role not in {"Owner", "Admin", "Staff", "Viewer"}:
                        raise ValueError("Choose a valid member role.")
                    if role == "Owner" and acting.role != "Owner":
                        raise PermissionError("Only an Owner can grant Owner access.")
                    member.role = role
                if "active" in payload:
                    member.active = bool(payload.get("active"))
                owners = session.scalar(
                    select(func.count(TenantMember.id)).where(
                        TenantMember.tenant_id == tenant.id,
                        TenantMember.role == "Owner",
                        TenantMember.active.is_(True),
                        TenantMember.id != member.id,
                    )
                ) or 0
                if member.role != "Owner" or not member.active:
                    if owners == 0:
                        raise ValueError("A workspace must keep at least one active Owner.")
                session.commit()
                self._json({"id": member.id, "username": user.username, "role": member.role, "active": member.active})
            elif method == "POST" and action == "reset-password":
                password = _temporary_password()
                user.password_hash = hash_password(password)
                user.must_change_password = True
                session.commit()
                self._json({"username": user.username, "temporary_password": password})
            else:
                raise ValueError("Unsupported team operation.")
    def _bootstrap(self, query: dict[str, str]) -> None:
        company_id = self._company_id(query)
        with DB.session() as session:
            company = session.get(Company, company_id)
            if company is None:
                raise ValueError("Company not found.")
            customers = list(session.scalars(select(Customer).where(Customer.company_id == company_id).order_by(Customer.name)))
            items = list(session.scalars(select(Item).where(Item.company_id == company_id).order_by(Item.name)))
            vendors = list(session.scalars(select(Vendor).where(Vendor.company_id == company_id).order_by(Vendor.name)))
            self._json(
                {
                    "company": _serialize_company(company),
                    "customers": [_serialize_customer(row) for row in customers],
                    "items": [_serialize_item(row) for row in items],
                    "vendors": [_serialize_vendor(row) for row in vendors],
                }
            )

    def _dashboard(self, query: dict[str, str]) -> None:
        company_id = self._company_id(query)
        month = _date(query.get("month")) or date.today()
        with DB.session() as session:
            data = dashboard(session, company_id, month)
            six_months: list[dict[str, Any]] = []
            cursor = month.replace(day=1)
            for offset in range(5, -1, -1):
                year = cursor.year
                mon = cursor.month - offset
                while mon <= 0:
                    mon += 12
                    year -= 1
                point = dashboard(session, company_id, date(year, mon, 1))
                six_months.append(
                    {
                        "month": date(year, mon, 1).strftime("%b"),
                        "revenue": _number(point["sales"]),
                        "expenses": _number(point["purchases"]),
                    }
                )
            docs = list(
                session.scalars(
                    select(Document)
                    .options(selectinload(Document.customer), selectinload(Document.payments))
                    .where(Document.company_id == company_id, Document.voided.is_(False))
                    .order_by(Document.document_date.desc(), Document.id.desc())
                    .limit(8)
                )
            )
            status_counts = {"Paid": 0, "Partially Paid": 0, "Unpaid": 0, "Overdue": 0}
            for doc in docs:
                if doc.document_type == "Invoice":
                    status_counts[_serialize_document(doc)["payment_status"]] += 1
            self._json(
                {
                    "sales": _number(data["sales"]),
                    "purchases": _number(data["purchases"]),
                    "outstanding": _number(data["outstanding"]),
                    "counts": data["counts"],
                    "recent": [_serialize_document(doc) for doc in docs],
                    "trend": six_months,
                    "status_counts": status_counts,
                }
            )

    def _companies(self, method: str) -> None:
        user = getattr(self, "current_user", None)
        if user is None or self._is_super_admin(user):
            raise PermissionError("Customer company data is private to each tenant.")
        if method == "GET":
            with DB.session() as session:
                rows = list(
                    session.scalars(
                        select(Company)
                        .join(TenantMember, TenantMember.tenant_id == Company.tenant_id)
                        .join(Tenant, Tenant.id == Company.tenant_id)
                        .where(
                            TenantMember.user_id == user.id,
                            TenantMember.active.is_(True),
                            Tenant.active.is_(True),
                            Tenant.status.in_(["Active", "Trial"]),
                            Tenant.expires_on >= date.today(),
                            Company.active.is_(True),
                        )
                        .order_by(Company.name)
                    )
                )
                self._json([_serialize_company(row) for row in rows])
            return
        if method != "POST":
            raise ValueError("Unsupported operation.")
        payload = self._body()
        source_id = int(payload.get("source_company_id") or self._company_id({}))
        _source, tenant, membership = self._require_tenant_admin(source_id)
        self._validate_company(payload)
        with DB.session() as session:
            row = Company(tenant_id=tenant.id)
            self._apply_company(row, payload)
            session.add(row)
            session.flush()
            session.commit()
            self._json(_serialize_company(row), HTTPStatus.CREATED)

    def _company_detail(self, method: str, row_id: int) -> None:
        with DB.session() as session:
            row = session.get(Company, row_id)
            if row is None:
                self._error("Company not found.", HTTPStatus.NOT_FOUND)
                return
            self._require_company_access(row.id, write=method != "GET")
            if method == "GET":
                session.commit()
                self._json(_serialize_company(row))
            elif method == "PUT":
                payload = self._body()
                self._validate_company(payload)
                self._apply_company(row, payload)
                session.commit()
                self._json(_serialize_company(row))
            elif method == "DELETE":
                row.active = False
                session.commit()
                self._json({"ok": True})
            else:
                raise ValueError("Unsupported operation.")

    @staticmethod
    def _validate_company(payload: dict[str, Any]) -> None:
        if not _text(payload.get("name")):
            raise ValueError("Company name is required.")
        if not validate_state_code(_text(payload.get("state_code"))):
            raise ValueError("Enter a valid two-digit company state code.")
        if not validate_gstin(_text(payload.get("gstin"))):
            raise ValueError("Enter a valid company GSTIN.")
        if not validate_email(_text(payload.get("email"))):
            raise ValueError("Enter a valid company email.")

    @staticmethod
    def _apply_company(row: Company, payload: dict[str, Any]) -> None:
        fields = (
            "name", "logo_path", "address_line1", "address_line2", "city", "state",
            "state_code", "pin_code", "gstin", "pan", "phone", "email", "website",
            "bank_name", "account_number", "ifsc", "branch", "upi_id", "default_terms",
            "qtn_prefix", "pi_prefix", "inv_prefix",
        )
        for field in fields:
            if field in payload:
                setattr(row, field, _text(payload[field]))
        if "active" in payload:
            row.active = bool(payload["active"])

    def _master_collection(self, method: str, model: type, query: dict[str, str]) -> None:
        company_id = self._company_id(query, self._body() if method == "POST" else None)
        if method == "GET":
            with DB.session() as session:
                rows = list(session.scalars(select(model).where(model.company_id == company_id).order_by(model.name)))
                serializer = {Customer: _serialize_customer, Item: _serialize_item, Vendor: _serialize_vendor}[model]
                self._json([serializer(row) for row in rows])
            return
        if method != "POST":
            raise ValueError("Unsupported operation.")
        payload = self._last_body

    @property
    def _last_body(self) -> dict[str, Any]:
        raise RuntimeError("Body cache is unavailable.")

    def _master_detail(self, method: str, model: type, row_id: int) -> None:
        with DB.session() as session:
            row = session.get(model, row_id)
            if row is None:
                self._error("Record not found.", HTTPStatus.NOT_FOUND)
                return
            self._require_company_access(row.company_id, write=method != "GET")
            serializer = {Customer: _serialize_customer, Item: _serialize_item, Vendor: _serialize_vendor}[model]
            if method == "GET":
                session.commit()
                self._json(serializer(row))
            elif method == "PUT":
                payload = self._body()
                self._apply_master(row, payload)
                session.commit()
                self._json(serializer(row))
            elif method == "DELETE":
                row.active = False
                session.commit()
                self._json({"ok": True})
            else:
                raise ValueError("Unsupported operation.")

    def _apply_master(self, row: Any, payload: dict[str, Any]) -> None:
        if isinstance(row, (Customer, Vendor)):
            _validate_party(payload)
            text_fields = (
                ("billing_address", "shipping_address") if isinstance(row, Customer) else ("address",)
            ) + ("name", "gstin", "state", "state_code", "contact_person", "phone", "email")
            for field in text_fields:
                if field in payload:
                    setattr(row, field, _text(payload[field]))
            if "opening_balance" in payload:
                row.opening_balance = _decimal(payload["opening_balance"])
        elif isinstance(row, Item):
            if not _text(payload.get("name")):
                raise ValueError("Item name is required.")
            for field in ("name", "description", "hsn_sac", "unit"):
                if field in payload:
                    setattr(row, field, _text(payload[field]))
            row.default_rate = _decimal(payload.get("default_rate"))
            row.gst_rate = _decimal(payload.get("gst_rate"))
        if "active" in payload:
            row.active = bool(payload["active"])

    def _documents(self, method: str, query: dict[str, str]) -> None:
        company_id = self._company_id(query)
        if method == "GET":
            with DB.session() as session:
                statement = (
                    select(Document)
                    .options(selectinload(Document.customer), selectinload(Document.payments))
                    .where(Document.company_id == company_id)
                    .order_by(Document.document_date.desc(), Document.id.desc())
                )
                rows = list(session.scalars(statement))
                self._json([_serialize_document(row) for row in rows])
            return
        if method != "POST":
            raise ValueError("Unsupported operation.")
        payload = self._body()
        company_id = self._company_id(query, payload)
        self._require_company_access(company_id, write=True)
        with DB.session() as session:
            company = session.get(Company, company_id)
            customer = session.get(Customer, int(payload["customer_id"]))
            if company is None or customer is None or customer.company_id != company_id:
                raise ValueError("Choose a valid company and customer.")
            document = create_document(
                session,
                company=company,
                customer=customer,
                document_type=_text(payload.get("document_type")) or "Invoice",
                document_date=_date(payload.get("document_date"), required=True),
                tax_mode=_text(payload.get("tax_mode")) or "GST",
                due_date=_date(payload.get("due_date")),
                reference_number=_text(payload.get("reference_number")),
                lines=_line_inputs(payload),
                overall_discount_type=_text(payload.get("overall_discount_type")) or "flat",
                overall_discount_value=_decimal(payload.get("overall_discount_value")),
                notes=_text(payload.get("notes")),
                terms=_text(payload.get("terms")),
            )
            session.refresh(document)
            document = session.scalar(
                select(Document)
                .options(selectinload(Document.customer), selectinload(Document.items), selectinload(Document.payments))
                .where(Document.id == document.id)
            )
            post_invoice(session, document)
            session.commit()
            self._json(_serialize_document(document, detail=True), HTTPStatus.CREATED)

    def _document_action(self, method: str, path: str) -> None:
        parts = path.split("/")
        document_id = int(parts[3])
        action = parts[4] if len(parts) > 4 else ""
        if method == "GET" and action == "pdf":
            self._document_pdf(document_id)
            return
        with DB.session() as session:
            document = session.scalar(
                select(Document)
                .options(
                    selectinload(Document.company),
                    selectinload(Document.customer),
                    selectinload(Document.items),
                    selectinload(Document.payments),
                )
                .where(Document.id == document_id)
            )
            if document is None:
                self._error("Document not found.", HTTPStatus.NOT_FOUND)
                return
            self._require_company_access(document.company_id, write=method != "GET")
            if method == "GET" and not action:
                self._json(_serialize_document(document, detail=True))
            elif method == "POST" and action in {"duplicate", "convert"}:
                payload = self._body()
                target = _text(payload.get("target_type")) if action == "convert" else None
                created = duplicate_or_convert(session, document.id, target or None)
                session.flush()
                created = session.scalar(
                    select(Document)
                    .options(selectinload(Document.customer), selectinload(Document.items), selectinload(Document.payments))
                    .where(Document.id == created.id)
                )
                post_invoice(session, created)
                session.commit()
                self._json(_serialize_document(created, detail=True), HTTPStatus.CREATED)
            elif method == "POST" and action == "payment":
                payload = self._body()
                payment = record_payment(
                    session,
                    document,
                    _date(payload.get("payment_date"), required=True),
                    _decimal(payload.get("amount")),
                    _text(payload.get("mode")) or "Bank",
                    _text(payload.get("reference_number")),
                    _text(payload.get("notes")),
                )
                post_customer_payment(session, payment, document)
                session.commit()
                self._json({"id": payment.id, "payment_status": document.payment_status}, HTTPStatus.CREATED)
            elif method == "POST" and action == "void":
                original = post_invoice(session, document)
                document.voided = True
                if original is not None:
                    reverse_entry(session, original, date.today())
                session.commit()
                self._json({"ok": True})
            else:
                raise ValueError("Unsupported document operation.")

    def _document_pdf(self, document_id: int) -> None:
        with DB.session() as session:
            document = session.scalar(
                select(Document)
                .options(selectinload(Document.company), selectinload(Document.customer), selectinload(Document.items))
                .where(Document.id == document_id)
            )
            if document is None:
                self._error("Document not found.", HTTPStatus.NOT_FOUND)
                return
            self._require_company_access(document.company_id)
            path = generate_invoice_pdf(document, SETTINGS.pdf_folder)
        self._file(path)

    def _purchases(self, method: str, query: dict[str, str]) -> None:
        company_id = self._company_id(query)
        if method == "GET":
            with DB.session() as session:
                rows = list(
                    session.scalars(
                        select(Purchase)
                        .options(selectinload(Purchase.vendor), selectinload(Purchase.payments))
                        .where(Purchase.company_id == company_id)
                        .order_by(Purchase.bill_date.desc(), Purchase.id.desc())
                    )
                )
                self._json([_serialize_purchase(row) for row in rows])
            return
        if method != "POST":
            raise ValueError("Unsupported operation.")
        payload = self._body()
        company_id = self._company_id(query, payload)
        self._require_company_access(company_id, write=True)
        with DB.session() as session:
            company = session.get(Company, company_id)
            vendor = session.get(Vendor, int(payload["vendor_id"]))
            if company is None or vendor is None or vendor.company_id != company_id:
                raise ValueError("Choose a valid company and vendor.")
            purchase = create_purchase(
                session,
                company=company,
                vendor=vendor,
                bill_number=_text(payload.get("vendor_bill_number")),
                bill_date=_date(payload.get("bill_date"), required=True),
                due_date=_date(payload.get("due_date")),
                lines=_line_inputs(payload),
                notes=_text(payload.get("notes")),
            )
            session.flush()
            purchase = session.scalar(
                select(Purchase)
                .options(selectinload(Purchase.vendor), selectinload(Purchase.items), selectinload(Purchase.payments))
                .where(Purchase.id == purchase.id)
            )
            post_purchase(session, purchase)
            session.commit()
            self._json(_serialize_purchase(purchase, detail=True), HTTPStatus.CREATED)

    def _purchase_action(self, method: str, path: str) -> None:
        parts = path.split("/")
        purchase_id = int(parts[3])
        action = parts[4] if len(parts) > 4 else ""
        with DB.session() as session:
            purchase = session.scalar(
                select(Purchase)
                .options(selectinload(Purchase.vendor), selectinload(Purchase.items), selectinload(Purchase.payments))
                .where(Purchase.id == purchase_id)
            )
            if purchase is None:
                self._error("Purchase not found.", HTTPStatus.NOT_FOUND)
                return
            self._require_company_access(purchase.company_id, write=method != "GET")
            if method == "GET" and not action:
                self._json(_serialize_purchase(purchase, detail=True))
            elif method == "POST" and action == "payment":
                payload = self._body()
                payment = record_vendor_payment(
                    session,
                    purchase,
                    _date(payload.get("payment_date"), required=True),
                    _decimal(payload.get("amount")),
                    _text(payload.get("mode")) or "Bank",
                    _text(payload.get("reference_number")),
                )
                post_vendor_payment(session, payment, purchase)
                session.commit()
                self._json({"id": payment.id, "payment_status": purchase.payment_status}, HTTPStatus.CREATED)
            elif method == "POST" and action == "void":
                original = post_purchase(session, purchase)
                purchase.voided = True
                reverse_entry(session, original, date.today())
                session.commit()
                self._json({"ok": True})
            else:
                raise ValueError("Unsupported purchase operation.")

    def _agents_overview(self, query: dict[str, str]) -> None:
        company_id = self._company_id(query)
        company, _tenant, membership = self._require_company_access(company_id)
        with DB.session() as session:
            managed_company = session.get(Company, company.id)
            reminders = payment_reminders(session, managed_company)
            gst_alerts = gst_billing_alerts(session, managed_company)
            history = recent_agent_actions(session, company_id)
            overdue = [row for row in reminders if (row["days_overdue"] or 0) > 0]
            self._json(
                {
                    "generated_at": datetime.now().isoformat(),
                    "email_configured": email_configuration()["configured"],
                    "can_send": membership.role in {"Owner", "Admin"},
                    "summary": {
                        "pending_invoices": len(reminders),
                        "overdue_invoices": len(overdue),
                        "overdue_amount": _number(sum((_decimal(row["outstanding"]) for row in overdue), Decimal("0"))),
                        "gst_alerts": len(gst_alerts),
                        "critical_gst_alerts": sum(1 for row in gst_alerts if row["severity"] == "Critical"),
                    },
                    "payment_reminders": reminders,
                    "gst_alerts": gst_alerts,
                    "history": history,
                }
            )

    def _send_agent_reminders(self) -> None:
        payload = self._body()
        company_id = self._company_id({}, payload)
        company, _tenant, _membership = self._require_tenant_admin(company_id)
        document_ids = payload.get("document_ids") or []
        if not isinstance(document_ids, list):
            raise ValueError("document_ids must be a list.")
        with DB.session() as session:
            managed_company = session.get(Company, company.id)
            results = send_approved_reminders(
                session,
                managed_company,
                self.current_user.id,
                [int(value) for value in document_ids],
            )
            sent = sum(1 for row in results if row["status"] == "Sent")
            self._json({"sent": sent, "results": results})
    def _payments(self, query: dict[str, str]) -> None:
        company_id = self._company_id(query)
        with DB.session() as session:
            customer_rows = session.execute(
                select(Payment, Document.document_number, Customer.name)
                .join(Document, Document.id == Payment.document_id)
                .join(Customer, Customer.id == Document.customer_id)
                .where(Document.company_id == company_id)
                .order_by(Payment.payment_date.desc(), Payment.id.desc())
            ).all()
            vendor_rows = session.execute(
                select(VendorPayment, Purchase.vendor_bill_number, Vendor.name)
                .join(Purchase, Purchase.id == VendorPayment.purchase_id)
                .join(Vendor, Vendor.id == Purchase.vendor_id)
                .where(Purchase.company_id == company_id)
                .order_by(VendorPayment.payment_date.desc(), VendorPayment.id.desc())
            ).all()
            result = [
                {
                    "id": payment.id,
                    "direction": "Incoming",
                    "document": number,
                    "party": party,
                    "payment_date": _iso(payment.payment_date),
                    "amount": _number(payment.amount),
                    "mode": payment.mode,
                    "reference_number": payment.reference_number,
                }
                for payment, number, party in customer_rows
            ] + [
                {
                    "id": payment.id,
                    "direction": "Outgoing",
                    "document": number,
                    "party": party,
                    "payment_date": _iso(payment.payment_date),
                    "amount": _number(payment.amount),
                    "mode": payment.mode,
                    "reference_number": payment.reference_number,
                }
                for payment, number, party in vendor_rows
            ]
            result.sort(key=lambda row: (row["payment_date"], row["id"]), reverse=True)
            self._json(result)

    def _report_data(self, query: dict[str, str]) -> tuple[str, Company, list[str], list[list]]:
        report_type = query.get("type", "sales")
        company_id = self._company_id(query)
        date_from = _date(query.get("date_from")) or date.today().replace(day=1)
        date_to = _date(query.get("date_to")) or date.today()
        if date_from > date_to:
            raise ValueError("From date cannot be after To date.")
        with DB.session() as session:
            company = session.get(Company, company_id)
            if company is None:
                raise ValueError("Company not found.")
            if report_type == "sales":
                title = "Sales Register"
                headers, rows = sales_register(session, company_id, date_from, date_to)
            elif report_type == "purchases":
                title = "Purchase Register"
                headers, rows = purchase_register(session, company_id, date_from, date_to)
            elif report_type == "gst":
                title = "Monthly GST Summary"
                data = monthly_gst(session, company_id, date_from)
                headers = ["Section", "GST Rate", "Taxable", "CGST", "SGST", "IGST"]
                rows = [["Output", *row] for row in data["output"]] + [["Input", *row] for row in data["input"]]
            elif report_type in {"trial_balance", "profit_loss", "balance_sheet", "cash_book", "bank_book", "journal"}:
                title, headers, rows = financial_report(session, company_id, report_type)
            else:
                raise ValueError("Unknown report type.")
            session.expunge(company)
        return title, company, headers, rows

    def _reports(self, query: dict[str, str]) -> None:
        title, _company, headers, rows = self._report_data(query)
        normalized = [
            [_iso(value) if isinstance(value, (date, datetime)) else _number(value) if isinstance(value, Decimal) else value for value in row]
            for row in rows
        ]
        self._json({"title": title, "headers": headers, "rows": normalized})

    def _report_export(self, query: dict[str, str]) -> None:
        title, company, headers, rows = self._report_data(query)
        date_from = _date(query.get("date_from")) or date.today().replace(day=1)
        date_to = _date(query.get("date_to")) or date.today()
        if query.get("format") == "xlsx":
            path = export_workbook(company, title, (date_from, date_to), {title: (headers, rows)}, SETTINGS.report_folder)
        else:
            path = generate_report_pdf(company, title, (date_from, date_to), headers, rows, SETTINGS.report_folder)
        self._file(path)

    def _ledger_overview(self, query: dict[str, str]) -> None:
        company_id = self._company_id(query)
        with DB.session() as session:
            self._json(ledger_snapshot(session, company_id))

    def _party_ledger(self, query: dict[str, str]) -> None:
        company_id = self._company_id(query)
        party_type = query.get("party_type", "customer")
        party_id = int(query["party_id"]) if query.get("party_id") else None
        with DB.session() as session:
            self._json(party_ledger(session, company_id, party_type, party_id))

    def _manual_journal(self) -> None:
        payload = self._body()
        company_id = self._company_id({}, payload)
        self._require_company_access(company_id, write=True)
        with DB.session() as session:
            sync_company_ledger(session, company_id)
            entry = create_manual_journal(session, company_id, payload)
            self._json({"id": entry.id, "voucher_number": entry.voucher_number}, HTTPStatus.CREATED)

    def _ledger_ai(self) -> None:
        payload = self._body()
        company_id = self._company_id({}, payload)
        question = _text(payload.get("question"))
        if not question:
            raise ValueError("Ask a question about your accounts.")
        with DB.session() as session:
            self._json(ai_ledger_answer(session, company_id, question))

    def _file(self, path: str | Path) -> None:
        file_path = Path(path)
        body = file_path.read_bytes()
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        self._headers(HTTPStatus.OK, content_type)
        self.send_header("Content-Disposition", f'inline; filename="{file_path.name}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _create_master_record(handler: ApiHandler, model: type, payload: dict[str, Any], company_id: int) -> None:
    with DB.session() as session:
        row = model(company_id=company_id)
        handler._apply_master(row, payload)
        session.add(row)
        session.flush()
        serializer = {Customer: _serialize_customer, Item: _serialize_item, Vendor: _serialize_vendor}[model]
        session.commit()
        handler._json(serializer(row), HTTPStatus.CREATED)


_original_master_collection = ApiHandler._master_collection


def _master_collection_fixed(self: ApiHandler, method: str, model: type, query: dict[str, str]) -> None:
    if method == "GET":
        return _original_master_collection(self, method, model, query)
    if method != "POST":
        raise ValueError("Unsupported operation.")
    payload = self._body()
    company_id = self._company_id(query, payload)
    self._require_company_access(company_id, write=True)
    _create_master_record(self, model, payload, company_id)


ApiHandler._master_collection = _master_collection_fixed


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), ApiHandler)
    print(f"Aasritha Ledger API ({WEB_SETTINGS.environment}) ready at http://{HOST}:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
