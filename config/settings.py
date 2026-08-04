from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from cryptography.fernet import Fernet


APP_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent.parent
)
CONFIG_DIR = APP_ROOT / "config"
SECURE_FILE = CONFIG_DIR / "connection.secure"
KEY_FILE = CONFIG_DIR / ".connection.key"


@dataclass(slots=True)
class DatabaseSettings:
    host: str = "127.0.0.1"
    port: int = 3306
    database: str = "gst_accounts"
    username: str = "root"
    password: str = ""
    ssl_ca: str = ""
    ssl_enabled: bool = False

    @classmethod
    def from_url(cls, value: str) -> "DatabaseSettings":
        """Parse a MySQL URL without retaining the original secret-bearing string."""
        normalized = value.strip()
        if normalized.startswith("mysql+pymysql://"):
            normalized = "mysql://" + normalized[len("mysql+pymysql://"):]
        parsed = urlsplit(normalized)
        if parsed.scheme != "mysql" or not parsed.hostname or not parsed.path.strip("/"):
            raise ValueError("GST_DATABASE_URL must be a complete mysql:// URL with a database name.")
        query = parse_qs(parsed.query)
        ssl_ca = (query.get("ssl_ca") or query.get("ssl-ca") or [""])[-1]
        ssl_requested = (query.get("ssl") or query.get("ssl_enabled") or [""])[-1]
        return cls(
            host=parsed.hostname,
            port=parsed.port or 3306,
            database=unquote(parsed.path.lstrip("/")),
            username=unquote(parsed.username or ""),
            password=unquote(parsed.password or ""),
            ssl_ca=unquote(ssl_ca),
            ssl_enabled=bool(ssl_ca) or ssl_requested.lower() in {"1", "true", "required", "yes"},
        )

    def sqlalchemy_url(self, include_database: bool = True) -> str:
        from urllib.parse import quote_plus

        database = f"/{self.database}" if include_database else ""
        return (
            f"mysql+pymysql://{quote_plus(self.username)}:"
            f"{quote_plus(self.password)}@{self.host}:{self.port}{database}"
            "?charset=utf8mb4"
        )


@dataclass(slots=True)
class AppSettings:
    database: DatabaseSettings
    pdf_folder: str = str(APP_ROOT / "output" / "pdf")
    report_folder: str = str(APP_ROOT / "output" / "reports")


@dataclass(frozen=True, slots=True)
class WebSettings:
    environment: str
    host: str
    port: int
    allowed_origins: frozenset[str]
    session_ttl_hours: int
    database_url: str
    create_database: bool
    license_secret: str

    @property
    def production(self) -> bool:
        return self.environment == "production"

    @classmethod
    def from_environment(cls) -> "WebSettings":
        environment = os.getenv("GST_ENV", "development").strip().lower()
        origins = frozenset(
            origin.strip().rstrip("/")
            for origin in os.getenv(
                "GST_ALLOWED_ORIGINS",
                "http://127.0.0.1:5173,http://localhost:5173",
            ).split(",")
            if origin.strip()
        )
        settings = cls(
            environment=environment,
            host=os.getenv("GST_API_HOST", "127.0.0.1").strip(),
            port=int(os.getenv("GST_API_PORT", "8010")),
            allowed_origins=origins,
            session_ttl_hours=max(1, min(int(os.getenv("GST_SESSION_TTL_HOURS", "10")), 168)),
            database_url=os.getenv("GST_DATABASE_URL", "").strip(),
            create_database=os.getenv(
                "GST_CREATE_DATABASE", "false" if environment == "production" else "true"
            ).strip().lower() in {"1", "true", "yes"},
            license_secret=os.getenv("GST_LICENSE_SECRET", "development-only-change-me").strip(),
        )
        if settings.production:
            normalized_secret = settings.license_secret.lower()
            placeholder_secret = any(
                marker in normalized_secret
                for marker in ("development-only", "change_me", "replace-with", "placeholder")
            )
            if len(settings.license_secret) < 32 or placeholder_secret:
                raise RuntimeError("GST_LICENSE_SECRET must be a unique value of at least 32 characters in production.")
            if not settings.database_url:
                raise RuntimeError("GST_DATABASE_URL is required in production.")
            if not settings.allowed_origins:
                raise RuntimeError("GST_ALLOWED_ORIGINS must contain the public web application URL.")
        return settings


class SecureConfigStore:
    """Encrypts the local connection profile.

    Windows uses DPAPI, which binds ciphertext to the current OS account.
    Other platforms use a local Fernet key with owner-only permissions.
    """

    entropy = b"GST Accounts Desktop v1"

    @staticmethod
    def _dpapi(operation: str, data: bytes) -> bytes:
        import ctypes
        from ctypes import wintypes

        class DataBlob(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

        def blob(value: bytes) -> tuple[DataBlob, object]:
            buffer = ctypes.create_string_buffer(value)
            return DataBlob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer

        source, source_buffer = blob(data)
        entropy, entropy_buffer = blob(SecureConfigStore.entropy)
        output = DataBlob()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        if operation == "protect":
            ok = crypt32.CryptProtectData(
                ctypes.byref(source), None, ctypes.byref(entropy), None, None, 0,
                ctypes.byref(output),
            )
        else:
            ok = crypt32.CryptUnprotectData(
                ctypes.byref(source), None, ctypes.byref(entropy), None, None, 0,
                ctypes.byref(output),
            )
        _ = (source_buffer, entropy_buffer)
        if not ok:
            raise OSError("Windows could not protect the database settings.")
        try:
            return ctypes.string_at(output.pbData, output.cbData)
        finally:
            kernel32.LocalFree(output.pbData)

    @staticmethod
    def _fernet() -> Fernet:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if not KEY_FILE.exists():
            KEY_FILE.write_bytes(Fernet.generate_key())
            try:
                os.chmod(KEY_FILE, 0o600)
            except OSError:
                pass
        return Fernet(KEY_FILE.read_bytes())

    def save(self, settings: AppSettings) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "database": asdict(settings.database),
                "pdf_folder": settings.pdf_folder,
                "report_folder": settings.report_folder,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        encrypted = (
            self._dpapi("protect", payload)
            if os.name == "nt"
            else self._fernet().encrypt(payload)
        )
        SECURE_FILE.write_bytes(encrypted)

    def load(self) -> AppSettings:
        if not SECURE_FILE.exists():
            return AppSettings(database=DatabaseSettings())
        encrypted = SECURE_FILE.read_bytes()
        payload = (
            self._dpapi("unprotect", encrypted)
            if os.name == "nt"
            else self._fernet().decrypt(encrypted)
        )
        data = json.loads(payload.decode("utf-8"))
        return AppSettings(
            database=DatabaseSettings(**data["database"]),
            pdf_folder=data.get("pdf_folder", str(APP_ROOT / "output" / "pdf")),
            report_folder=data.get("report_folder", str(APP_ROOT / "output" / "reports")),
        )


@lru_cache(maxsize=1)
def get_app_settings() -> AppSettings:
    return SecureConfigStore().load()


def save_app_settings(settings: AppSettings) -> None:
    SecureConfigStore().save(settings)
    get_app_settings.cache_clear()


@lru_cache(maxsize=1)
def get_web_settings() -> WebSettings:
    return WebSettings.from_environment()
