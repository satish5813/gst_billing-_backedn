from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from models import Base, DeviceActivation, License, Tenant
from services.licensing import activate_device, create_license, verify_activation


SECRET = "unit-test-license-secret-that-is-long-enough"


def licensing_session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def tenant() -> Tenant:
    return Tenant(
        business_name="Test Business",
        started_on=date.today() - timedelta(days=1),
        expires_on=date.today() + timedelta(days=365),
        status="Active",
        active=True,
        member_limit=3,
    )


def test_license_key_is_hashed_and_one_device_can_activate():
    session = licensing_session()
    customer = tenant()
    session.add(customer)
    session.flush()
    license_row, raw_key = create_license(session, customer, SECRET, max_devices=1)
    session.commit()

    assert raw_key.startswith("GST-")
    assert license_row.key_hash != raw_key
    assert raw_key not in session.scalar(select(License.key_hash))

    activated = activate_device(
        session,
        raw_key,
        "stable-device-id-0001",
        SECRET,
        device_name="Accounts PC",
        app_version="1.0.0",
    )
    session.commit()

    assert activated.tenant_id == customer.id
    assert activated.activation_token
    assert verify_activation(session, activated.activation_token, SECRET).revoked_at is None


def test_device_limit_blocks_a_different_installation_but_allows_same_device():
    session = licensing_session()
    customer = tenant()
    session.add(customer)
    session.flush()
    _license, raw_key = create_license(session, customer, SECRET, max_devices=1)
    session.commit()

    first = activate_device(session, raw_key, "stable-device-id-0001", SECRET)
    session.commit()
    repeated = activate_device(session, raw_key, "stable-device-id-0001", SECRET)
    session.commit()

    assert repeated.activation_token != first.activation_token
    assert session.query(DeviceActivation).count() == 1
    with pytest.raises(PermissionError, match="device limit"):
        activate_device(session, raw_key, "stable-device-id-0002", SECRET)
