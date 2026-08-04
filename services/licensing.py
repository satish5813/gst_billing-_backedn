from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models import DeviceActivation, License, Tenant


@dataclass(frozen=True, slots=True)
class ActivationResult:
    activation_token: str
    tenant_id: int
    business_name: str
    expires_on: date


def _digest(value: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()


def generate_license_key() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    groups = ["".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(4)]
    return "GST-" + "-".join(groups)


def create_license(
    session: Session,
    tenant: Tenant,
    secret: str,
    *,
    max_devices: int = 1,
) -> tuple[License, str]:
    if max_devices < 1 or max_devices > 100:
        raise ValueError("Device limit must be between 1 and 100.")
    raw_key = generate_license_key()
    license_row = License(
        tenant_id=tenant.id,
        key_hash=_digest(raw_key, secret),
        key_hint=raw_key[-8:],
        status="Active",
        starts_on=tenant.started_on,
        expires_on=tenant.expires_on,
        max_devices=max_devices,
    )
    session.add(license_row)
    session.flush()
    return license_row, raw_key


def activate_device(
    session: Session,
    raw_key: str,
    device_id: str,
    secret: str,
    *,
    device_name: str = "",
    app_version: str = "",
    today: date | None = None,
) -> ActivationResult:
    current_date = today or date.today()
    if len(device_id.strip()) < 12:
        raise ValueError("A stable device identifier is required.")
    license_row = session.scalar(
        select(License).where(License.key_hash == _digest(raw_key.strip(), secret))
    )
    if license_row is None:
        raise PermissionError("The licence key is invalid.")
    tenant = session.get(Tenant, license_row.tenant_id)
    if (
        tenant is None
        or not tenant.active
        or tenant.status not in {"Active", "Trial"}
        or license_row.status != "Active"
        or current_date < license_row.starts_on
        or current_date > min(license_row.expires_on, tenant.expires_on)
    ):
        raise PermissionError("This licence is inactive or expired.")

    now = datetime.now()
    device_hash = _digest(device_id.strip(), secret)
    activation = session.scalar(
        select(DeviceActivation).where(
            DeviceActivation.license_id == license_row.id,
            DeviceActivation.device_hash == device_hash,
        )
    )
    raw_token = secrets.token_urlsafe(40)
    if activation is None:
        active_count = session.scalar(
            select(func.count(DeviceActivation.id)).where(
                DeviceActivation.license_id == license_row.id,
                DeviceActivation.revoked_at.is_(None),
            )
        ) or 0
        if active_count >= license_row.max_devices:
            raise PermissionError("This licence has reached its device limit.")
        activation = DeviceActivation(
            license_id=license_row.id,
            device_hash=device_hash,
            activation_token_hash=_digest(raw_token, secret),
            device_name=device_name.strip()[:120],
            app_version=app_version.strip()[:40],
            activated_at=now,
            last_seen_at=now,
        )
        session.add(activation)
    else:
        if activation.revoked_at is not None:
            raise PermissionError("This device activation has been revoked.")
        activation.activation_token_hash = _digest(raw_token, secret)
        activation.device_name = device_name.strip()[:120] or activation.device_name
        activation.app_version = app_version.strip()[:40] or activation.app_version
        activation.last_seen_at = now
    license_row.last_verified_at = now
    session.flush()
    return ActivationResult(
        raw_token,
        tenant.id,
        tenant.business_name,
        min(license_row.expires_on, tenant.expires_on),
    )


def verify_activation(session: Session, activation_token: str, secret: str) -> DeviceActivation:
    activation = session.scalar(
        select(DeviceActivation).where(
            DeviceActivation.activation_token_hash == _digest(activation_token.strip(), secret),
            DeviceActivation.revoked_at.is_(None),
        )
    )
    if activation is None:
        raise PermissionError("The device activation is invalid or revoked.")
    license_row = session.get(License, activation.license_id)
    tenant = session.get(Tenant, license_row.tenant_id) if license_row else None
    if (
        license_row is None
        or tenant is None
        or not tenant.active
        or tenant.status not in {"Active", "Trial"}
        or license_row.status != "Active"
        or date.today() > min(license_row.expires_on, tenant.expires_on)
    ):
        raise PermissionError("This licence is inactive or expired.")
    activation.last_seen_at = datetime.now()
    license_row.last_verified_at = activation.last_seen_at
    return activation
