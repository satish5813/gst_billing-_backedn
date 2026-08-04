from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta
from typing import Iterator

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from config.settings import DatabaseSettings
from models import Base, Company, Tenant, TenantMember, User


class DatabaseManager:
    def __init__(self, settings: DatabaseSettings):
        self.settings = settings
        self.engine: Engine | None = None
        self._session_factory: sessionmaker[Session] | None = None

    def _connect_args(self) -> dict:
        if not self.settings.ssl_enabled:
            return {"connect_timeout": 8}
        ssl: dict[str, str] = {}
        if self.settings.ssl_ca:
            ssl["ca"] = self.settings.ssl_ca
        return {"connect_timeout": 8, "ssl": ssl}

    def test_connection(self, include_database: bool = True) -> tuple[bool, str]:
        try:
            engine = create_engine(
                self.settings.sqlalchemy_url(include_database),
                pool_pre_ping=True,
                connect_args=self._connect_args(),
            )
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            engine.dispose()
            return True, "Connection successful."
        except SQLAlchemyError as exc:
            return False, f"Unable to reach MySQL: {str(exc).splitlines()[0]}"

    def create_database(self) -> None:
        server_engine = create_engine(
            self.settings.sqlalchemy_url(False),
            pool_pre_ping=True,
            connect_args=self._connect_args(),
        )
        safe_name = self.settings.database.replace("`", "``")
        with server_engine.begin() as connection:
            connection.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{safe_name}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            )
        server_engine.dispose()

    def initialize(self, *, create_database: bool = True) -> None:
        if create_database:
            self.create_database()
        self.engine = create_engine(
            self.settings.sqlalchemy_url(),
            pool_pre_ping=True,
            pool_recycle=1800,
            connect_args=self._connect_args(),
        )
        Base.metadata.tables["tenants"].create(self.engine, checkfirst=True)
        Base.metadata.create_all(self.engine)
        self._ensure_saas_schema()
        self._repair_document_numbering()
        self._session_factory = sessionmaker(
            bind=self.engine, expire_on_commit=False, autoflush=False
        )
        self._migrate_legacy_workspace()

    def _ensure_saas_schema(self) -> None:
        """Add columns that create_all cannot add to an existing installation."""
        if self.engine is None:
            return
        with self.engine.begin() as connection:
            tenant_column = connection.scalar(
                text(
                    """SELECT COUNT(*) FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA = :schema AND TABLE_NAME = 'companies'
                      AND COLUMN_NAME = 'tenant_id'"""
                ),
                {"schema": self.settings.database},
            )
            if not tenant_column:
                connection.execute(text("ALTER TABLE companies ADD COLUMN tenant_id INT NULL AFTER id"))
            tenant_index = connection.scalar(
                text(
                    """SELECT COUNT(*) FROM information_schema.STATISTICS
                    WHERE TABLE_SCHEMA = :schema AND TABLE_NAME = 'companies'
                      AND INDEX_NAME = 'ix_companies_tenant_id'"""
                ),
                {"schema": self.settings.database},
            )
            if not tenant_index:
                connection.execute(text("CREATE INDEX ix_companies_tenant_id ON companies (tenant_id)"))
            tax_mode_column = connection.scalar(
                text(
                    """SELECT COUNT(*) FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA = :schema AND TABLE_NAME = 'documents'
                      AND COLUMN_NAME = 'tax_mode'"""
                ),
                {"schema": self.settings.database},
            )
            if not tax_mode_column:
                connection.execute(
                    text(
                        "ALTER TABLE documents ADD COLUMN tax_mode VARCHAR(12) "
                        "NOT NULL DEFAULT 'GST' AFTER document_type"
                    )
                )
                connection.execute(
                    text("CREATE INDEX ix_documents_tax_mode ON documents (tax_mode)")
                )

    def _migrate_legacy_workspace(self) -> None:
        """Keep existing installations usable by placing legacy data in one tenant."""
        if self._session_factory is None:
            return
        with self._session_factory() as session:
            unassigned = list(
                session.scalars(select(Company).where(Company.tenant_id.is_(None)).order_by(Company.id))
            )
            if not unassigned:
                return
            tenant = Tenant(
                business_name=unassigned[0].name,
                contact_name="Legacy account owner",
                plan="Legacy",
                status="Active",
                started_on=date.today(),
                expires_on=date.today() + timedelta(days=3650),
                member_limit=max(10, session.scalar(select(func.count(User.id))) or 1),
                billing_cycle="Annual",
                notes="Automatically migrated from the desktop installation.",
            )
            session.add(tenant)
            session.flush()
            for company in unassigned:
                company.tenant_id = tenant.id
            for user in session.scalars(select(User).where(User.active.is_(True))):
                session.add(
                    TenantMember(
                        tenant_id=tenant.id,
                        user_id=user.id,
                        role="Owner" if user.role == "Admin" else user.role,
                        active=True,
                    )
                )
            session.commit()

    def _repair_document_numbering(self) -> None:
        """Normalize blank prefixes created by older application versions."""
        if self.engine is None:
            return
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    """UPDATE companies
                    SET qtn_prefix = CASE WHEN TRIM(COALESCE(qtn_prefix, '')) = '' THEN 'QTN' ELSE UPPER(TRIM(qtn_prefix)) END,
                        pi_prefix = CASE WHEN TRIM(COALESCE(pi_prefix, '')) = '' THEN 'PI' ELSE UPPER(TRIM(pi_prefix)) END,
                        inv_prefix = CASE WHEN TRIM(COALESCE(inv_prefix, '')) = '' THEN 'INV' ELSE UPPER(TRIM(inv_prefix)) END"""
                )
            )
            connection.execute(
                text(
                    """UPDATE number_sequences ns
                    JOIN companies c ON c.id = ns.company_id
                    SET ns.prefix = CASE ns.document_type
                        WHEN 'Quotation' THEN c.qtn_prefix
                        WHEN 'Proforma' THEN c.pi_prefix
                        WHEN 'Invoice' THEN c.inv_prefix
                        ELSE ns.prefix END
                    WHERE TRIM(COALESCE(ns.prefix, '')) = ''"""
                )
            )
            for document_type, prefix_column in (
                ("Quotation", "qtn_prefix"),
                ("Proforma", "pi_prefix"),
                ("Invoice", "inv_prefix"),
            ):
                connection.execute(
                    text(
                        f"""UPDATE documents d
                        JOIN companies c ON c.id = d.company_id
                        LEFT JOIN documents clash
                          ON clash.company_id = d.company_id
                         AND clash.document_number = CONCAT(c.{prefix_column}, d.document_number)
                         AND clash.id <> d.id
                        SET d.document_number = CONCAT(c.{prefix_column}, d.document_number)
                        WHERE d.document_type = :document_type
                          AND d.document_number LIKE '/%'
                          AND clash.id IS NULL"""
                    ),
                    {"document_type": document_type},
                )

    @contextmanager
    def session(self) -> Iterator[Session]:
        if self._session_factory is None:
            raise RuntimeError("Database is not initialized.")
        db = self._session_factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
