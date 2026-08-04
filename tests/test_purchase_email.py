from __future__ import annotations

from datetime import date

from services.agent_service import send_purchase_credentials


class FakeSmtp:
    last_message = None
    logged_in = None

    def __init__(self, host, port, timeout):
        assert host == "smtp.example.com"
        assert port == 587
        assert timeout == 20

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def starttls(self, context):
        assert context is not None

    def login(self, username, password):
        self.__class__.logged_in = (username, password)

    def send_message(self, message):
        self.__class__.last_message = message


def test_purchase_credentials_are_delivered_by_configured_smtp(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USERNAME", "billing@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "smtp-secret")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "billing@example.com")
    monkeypatch.setenv("SMTP_FROM_NAME", "Aasritha Ledger")
    monkeypatch.setenv("SMTP_USE_TLS", "true")
    monkeypatch.setenv("GST_PUBLIC_APP_URL", "https://billing.example.com")
    monkeypatch.setattr("services.agent_service.smtplib.SMTP", FakeSmtp)

    result = send_purchase_credentials(
        recipient="customer@example.com",
        business_name="Customer Private Limited",
        username="customer.admin",
        temporary_password="OneTime-Password-1",
        license_key="GST-ABCDE-FGHJK-MNPQR-STUVW",
        plan="Professional",
        expires_on=date(2027, 8, 3),
    )

    assert result["status"] == "sent"
    assert result["recipient"] == "customer@example.com"
    assert FakeSmtp.logged_in == ("billing@example.com", "smtp-secret")
    message = FakeSmtp.last_message
    assert message["To"] == "customer@example.com"
    content = message.get_content()
    assert "GST-ABCDE-FGHJK-MNPQR-STUVW" in content
    assert "OneTime-Password-1" in content
    assert "https://billing.example.com" in content
