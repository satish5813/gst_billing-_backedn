from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, TimestampMixin


MONEY = Numeric(14, 2)


class Tenant(TimestampMixin, Base):
    __tablename__ = "tenants"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_name: Mapped[str] = mapped_column(String(180), nullable=False)
    contact_name: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[str] = mapped_column(String(180), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    plan: Mapped[str] = mapped_column(String(30), default="Professional")
    status: Mapped[str] = mapped_column(String(20), default="Active", index=True)
    started_on: Mapped[date] = mapped_column(Date, nullable=False)
    expires_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    member_limit: Mapped[int] = mapped_column(Integer, default=3)
    paid_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    billing_cycle: Mapped[str] = mapped_column(String(20), default="Annual")
    notes: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class Company(TimestampMixin, Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    logo_path: Mapped[str | None] = mapped_column(String(500))
    address_line1: Mapped[str] = mapped_column(String(255), default="")
    address_line2: Mapped[str] = mapped_column(String(255), default="")
    city: Mapped[str] = mapped_column(String(100), default="")
    state: Mapped[str] = mapped_column(String(100), default="")
    state_code: Mapped[str] = mapped_column(String(2), nullable=False)
    pin_code: Mapped[str] = mapped_column(String(6), default="")
    gstin: Mapped[str | None] = mapped_column(String(15), unique=True)
    pan: Mapped[str | None] = mapped_column(String(10))
    phone: Mapped[str] = mapped_column(String(30), default="")
    email: Mapped[str] = mapped_column(String(180), default="")
    website: Mapped[str] = mapped_column(String(180), default="")
    bank_name: Mapped[str] = mapped_column(String(150), default="")
    account_number: Mapped[str] = mapped_column(String(50), default="")
    ifsc: Mapped[str] = mapped_column(String(11), default="")
    branch: Mapped[str] = mapped_column(String(120), default="")
    upi_id: Mapped[str] = mapped_column(String(120), default="")
    default_terms: Mapped[str] = mapped_column(Text, default="")
    qtn_prefix: Mapped[str] = mapped_column(String(20), default="QTN")
    pi_prefix: Mapped[str] = mapped_column(String(20), default="PI")
    inv_prefix: Mapped[str] = mapped_column(String(20), default="INV")
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class Customer(TimestampMixin, Base):
    __tablename__ = "customers"
    __table_args__ = (Index("ix_customers_company_name", "company_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    billing_address: Mapped[str] = mapped_column(Text, default="")
    shipping_address: Mapped[str] = mapped_column(Text, default="")
    gstin: Mapped[str | None] = mapped_column(String(15))
    state: Mapped[str] = mapped_column(String(100), default="")
    state_code: Mapped[str] = mapped_column(String(2), nullable=False)
    contact_person: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    email: Mapped[str] = mapped_column(String(180), default="")
    opening_balance: Mapped[Decimal] = mapped_column(MONEY, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    company: Mapped[Company] = relationship()


class Item(TimestampMixin, Base):
    __tablename__ = "items"
    __table_args__ = (Index("ix_items_company_name", "company_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    hsn_sac: Mapped[str] = mapped_column(String(20), default="")
    unit: Mapped[str] = mapped_column(String(20), default="Nos")
    default_rate: Mapped[Decimal] = mapped_column(MONEY, default=0)
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=18)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class Vendor(TimestampMixin, Base):
    __tablename__ = "vendors"
    __table_args__ = (Index("ix_vendors_company_name", "company_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    address: Mapped[str] = mapped_column(Text, default="")
    gstin: Mapped[str | None] = mapped_column(String(15))
    state: Mapped[str] = mapped_column(String(100), default="")
    state_code: Mapped[str] = mapped_column(String(2), nullable=False)
    contact_person: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    email: Mapped[str] = mapped_column(String(180), default="")
    opening_balance: Mapped[Decimal] = mapped_column(MONEY, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class Document(TimestampMixin, Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("company_id", "document_number", name="uq_document_number"),
        Index("ix_documents_company_date", "company_id", "document_date"),
        Index("ix_documents_customer_status", "customer_id", "payment_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), nullable=False)
    document_type: Mapped[str] = mapped_column(String(20), nullable=False)
    tax_mode: Mapped[str] = mapped_column(String(12), default="GST", nullable=False, index=True)
    document_number: Mapped[str] = mapped_column(String(60), nullable=False)
    document_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date)
    reference_number: Mapped[str] = mapped_column(String(100), default="")
    place_of_supply_code: Mapped[str] = mapped_column(String(2), nullable=False)
    billing_address: Mapped[str] = mapped_column(Text, default="")
    shipping_address: Mapped[str] = mapped_column(Text, default="")
    subtotal: Mapped[Decimal] = mapped_column(MONEY, default=0)
    total_discount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    taxable_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    cgst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    sgst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    igst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    round_off: Mapped[Decimal] = mapped_column(MONEY, default=0)
    grand_total: Mapped[Decimal] = mapped_column(MONEY, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    terms: Mapped[str] = mapped_column(Text, default="")
    payment_status: Mapped[str] = mapped_column(String(20), default="Unpaid", index=True)
    voided: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    converted_from_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"))

    company: Mapped[Company] = relationship()
    customer: Mapped[Customer] = relationship()
    items: Mapped[list[DocumentItem]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    payments: Mapped[list[Payment]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class DocumentItem(TimestampMixin, Base):
    __tablename__ = "document_items"
    __table_args__ = (Index("ix_document_items_document", "document_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), nullable=False)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("items.id"))
    description: Mapped[str] = mapped_column(Text, default="")
    hsn_sac: Mapped[str] = mapped_column(String(20), default="")
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=1)
    unit: Mapped[str] = mapped_column(String(20), default="Nos")
    rate: Mapped[Decimal] = mapped_column(MONEY, default=0)
    discount_type: Mapped[str] = mapped_column(String(10), default="percent")
    discount_value: Mapped[Decimal] = mapped_column(MONEY, default=0)
    discount_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    taxable_value: Mapped[Decimal] = mapped_column(MONEY, default=0)
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0)
    cgst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    sgst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    igst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    total: Mapped[Decimal] = mapped_column(MONEY, default=0)

    document: Mapped[Document] = relationship(back_populates="items")
    item: Mapped[Item | None] = relationship()


class Payment(TimestampMixin, Base):
    __tablename__ = "payments"
    __table_args__ = (Index("ix_payments_document_date", "document_id", "payment_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), nullable=False)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    reference_number: Mapped[str] = mapped_column(String(100), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    document: Mapped[Document] = relationship(back_populates="payments")


class Purchase(TimestampMixin, Base):
    __tablename__ = "purchases"
    __table_args__ = (
        UniqueConstraint("company_id", "vendor_id", "vendor_bill_number", name="uq_vendor_bill"),
        Index("ix_purchases_company_date", "company_id", "bill_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("vendors.id"), nullable=False)
    vendor_bill_number: Mapped[str] = mapped_column(String(100), nullable=False)
    bill_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date)
    subtotal: Mapped[Decimal] = mapped_column(MONEY, default=0)
    total_discount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    taxable_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    cgst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    sgst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    igst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    round_off: Mapped[Decimal] = mapped_column(MONEY, default=0)
    grand_total: Mapped[Decimal] = mapped_column(MONEY, default=0)
    payment_status: Mapped[str] = mapped_column(String(20), default="Unpaid")
    notes: Mapped[str] = mapped_column(Text, default="")
    voided: Mapped[bool] = mapped_column(Boolean, default=False)
    vendor: Mapped[Vendor] = relationship()
    company: Mapped[Company] = relationship()
    items: Mapped[list[PurchaseItem]] = relationship(
        back_populates="purchase", cascade="all, delete-orphan"
    )
    payments: Mapped[list[VendorPayment]] = relationship(
        back_populates="purchase", cascade="all, delete-orphan"
    )


class PurchaseItem(TimestampMixin, Base):
    __tablename__ = "purchase_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_id: Mapped[int] = mapped_column(ForeignKey("purchases.id"), nullable=False)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("items.id"))
    description: Mapped[str] = mapped_column(Text, default="")
    hsn_sac: Mapped[str] = mapped_column(String(20), default="")
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=1)
    unit: Mapped[str] = mapped_column(String(20), default="Nos")
    rate: Mapped[Decimal] = mapped_column(MONEY, default=0)
    discount_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    taxable_value: Mapped[Decimal] = mapped_column(MONEY, default=0)
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0)
    cgst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    sgst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    igst: Mapped[Decimal] = mapped_column(MONEY, default=0)
    total: Mapped[Decimal] = mapped_column(MONEY, default=0)
    purchase: Mapped[Purchase] = relationship(back_populates="items")
    item: Mapped[Item | None] = relationship()


class VendorPayment(TimestampMixin, Base):
    __tablename__ = "vendor_payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_id: Mapped[int] = mapped_column(ForeignKey("purchases.id"), nullable=False)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    mode: Mapped[str] = mapped_column(String(20), nullable=False)
    reference_number: Mapped[str] = mapped_column(String(100), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    purchase: Mapped[Purchase] = relationship(back_populates="payments")


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(100), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="Staff")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)


class TenantMember(TimestampMixin, Base):
    __tablename__ = "tenant_members"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_tenant_member"),
        Index("ix_tenant_members_tenant_active", "tenant_id", "active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="Staff")
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    tenant: Mapped[Tenant] = relationship()
    user: Mapped[User] = relationship()


class ApiSession(TimestampMixin, Base):
    """Server-side session; only a SHA-256 token digest is persisted."""
    __tablename__ = "api_sessions"
    __table_args__ = (
        Index("ix_api_sessions_user_expiry", "user_id", "expires_at"),
        Index("ix_api_sessions_expiry_revoked", "expires_at", "revoked_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    ip_address: Mapped[str] = mapped_column(String(64), default="")
    user_agent: Mapped[str] = mapped_column(String(255), default="")


class License(TimestampMixin, Base):
    """Commercial entitlement for one tenant workspace."""
    __tablename__ = "licenses"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), unique=True, nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    key_hint: Mapped[str] = mapped_column(String(12), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="Active", index=True)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    expires_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    max_devices: Mapped[int] = mapped_column(Integer, default=1)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime)


class DeviceActivation(TimestampMixin, Base):
    """A revocable installation bound to a tenant licence."""
    __tablename__ = "device_activations"
    __table_args__ = (
        UniqueConstraint("license_id", "device_hash", name="uq_license_device"),
        Index("ix_device_activations_license_active", "license_id", "revoked_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    license_id: Mapped[int] = mapped_column(ForeignKey("licenses.id"), nullable=False)
    device_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    activation_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    device_name: Mapped[str] = mapped_column(String(120), default="")
    app_version: Mapped[str] = mapped_column(String(40), default="")
    activated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class AgentAction(TimestampMixin, Base):
    __tablename__ = "agent_actions"
    __table_args__ = (
        Index("ix_agent_actions_company_created", "company_id", "created_at"),
        Index("ix_agent_actions_document", "document_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"))
    agent_type: Mapped[str] = mapped_column(String(40), nullable=False)
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    recipient: Mapped[str] = mapped_column(String(180), default="")
    subject: Mapped[str] = mapped_column(String(255), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)

class Account(TimestampMixin, Base):
    """A company-scoped chart-of-accounts record."""
    __tablename__ = "accounts"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_account_code"), Index("ix_accounts_company_type", "company_id", "account_type"))
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    account_type: Mapped[str] = mapped_column(String(20), nullable=False)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    system_key: Mapped[str | None] = mapped_column(String(40))
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class JournalEntry(TimestampMixin, Base):
    """An immutable posted accounting voucher."""
    __tablename__ = "journal_entries"
    __table_args__ = (
        UniqueConstraint("company_id", "source_type", "source_id", "source_event", name="uq_journal_source_event"),
        Index("ix_journal_entries_company_date", "company_id", "entry_date"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    voucher_number: Mapped[str] = mapped_column(String(60), nullable=False)
    voucher_type: Mapped[str] = mapped_column(String(30), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    reference_number: Mapped[str] = mapped_column(String(100), default="")
    narration: Mapped[str] = mapped_column(Text, default="")
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    source_id: Mapped[int] = mapped_column(Integer, nullable=False)
    source_event: Mapped[str] = mapped_column(String(20), default="Posted")
    status: Mapped[str] = mapped_column(String(20), default="Posted", index=True)
    reversed_entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"))
    lines: Mapped[list["JournalLine"]] = relationship(back_populates="entry", cascade="all, delete-orphan")


class JournalLine(TimestampMixin, Base):
    __tablename__ = "journal_lines"
    __table_args__ = (
        Index("ix_journal_lines_account", "account_id"),
        Index("ix_journal_lines_customer", "customer_id"),
        Index("ix_journal_lines_vendor", "vendor_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    journal_entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id"), nullable=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"))
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendors.id"))
    debit: Mapped[Decimal] = mapped_column(MONEY, default=0)
    credit: Mapped[Decimal] = mapped_column(MONEY, default=0)
    narration: Mapped[str] = mapped_column(String(255), default="")
    entry: Mapped[JournalEntry] = relationship(back_populates="lines")
    account: Mapped[Account] = relationship()
    customer: Mapped[Customer | None] = relationship()
    vendor: Mapped[Vendor | None] = relationship()

class NumberSequence(TimestampMixin, Base):
    __tablename__ = "number_sequences"
    __table_args__ = (
        UniqueConstraint("company_id", "document_type", "financial_year", name="uq_sequence"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), nullable=False)
    document_type: Mapped[str] = mapped_column(String(20), nullable=False)
    financial_year: Mapped[str] = mapped_column(String(7), nullable=False)
    prefix: Mapped[str] = mapped_column(String(20), nullable=False)
    last_number: Mapped[int] = mapped_column(Integer, default=0)


class Setting(TimestampMixin, Base):
    __tablename__ = "settings"
    __table_args__ = (UniqueConstraint("company_id", "key", name="uq_company_setting"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"))
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[str] = mapped_column(Text, default="")
