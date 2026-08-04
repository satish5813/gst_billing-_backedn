from __future__ import annotations

import pytest

from config.settings import DatabaseSettings, WebSettings


def test_database_url_parsing_handles_encoded_credentials_and_ssl():
    settings = DatabaseSettings.from_url(
        "mysql://gst_user:p%40ssword@db.example.com:3307/accounts?ssl=true"
    )

    assert settings.host == "db.example.com"
    assert settings.port == 3307
    assert settings.database == "accounts"
    assert settings.username == "gst_user"
    assert settings.password == "p@ssword"
    assert settings.ssl_enabled is True
    assert "p%40ssword" in settings.sqlalchemy_url()


def test_production_settings_require_database_and_strong_license_secret(monkeypatch):
    monkeypatch.setenv("GST_ENV", "production")
    monkeypatch.delenv("GST_DATABASE_URL", raising=False)
    monkeypatch.setenv("GST_LICENSE_SECRET", "short")

    with pytest.raises(RuntimeError, match="GST_LICENSE_SECRET"):
        WebSettings.from_environment()


def test_production_settings_accept_explicit_secure_values(monkeypatch):
    monkeypatch.setenv("GST_ENV", "production")
    monkeypatch.setenv("GST_DATABASE_URL", "mysql://app:secret@db.example.com/gst")
    monkeypatch.setenv("GST_LICENSE_SECRET", "a-unique-production-secret-value-123456")
    monkeypatch.setenv("GST_ALLOWED_ORIGINS", "https://billing.example.com/")
    monkeypatch.setenv("GST_CREATE_DATABASE", "false")

    settings = WebSettings.from_environment()

    assert settings.production is True
    assert settings.allowed_origins == frozenset({"https://billing.example.com"})
    assert settings.create_database is False


def test_production_settings_reject_documented_placeholder_secret(monkeypatch):
    monkeypatch.setenv("GST_ENV", "production")
    monkeypatch.setenv("GST_DATABASE_URL", "mysql://app:secret@db.example.com/gst")
    monkeypatch.setenv("GST_ALLOWED_ORIGINS", "https://billing.example.com")
    monkeypatch.setenv(
        "GST_LICENSE_SECRET", "replace-with-at-least-32-random-characters"
    )

    with pytest.raises(RuntimeError, match="GST_LICENSE_SECRET"):
        WebSettings.from_environment()
