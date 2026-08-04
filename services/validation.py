from __future__ import annotations

import re

GSTIN_PATTERN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PAN_PATTERN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
IFSC_PATTERN = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_gstin(value: str, *, optional: bool = True) -> bool:
    value = value.strip().upper()
    return (optional and not value) or bool(GSTIN_PATTERN.fullmatch(value))


def validate_state_code(value: str) -> bool:
    return value.isdigit() and 1 <= int(value) <= 38 and len(value) == 2


def validate_email(value: str, *, optional: bool = True) -> bool:
    value = value.strip()
    return (optional and not value) or bool(EMAIL_PATTERN.fullmatch(value))
