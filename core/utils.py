import re

PHONE_RE = re.compile(r"^\+?\d{7,15}$")
PH_MOBILE_RE = re.compile(r"^09\d{9}$")
NAME_RE = re.compile(r"^[^\W\d_]+(?:[ '\-.][^\W\d_]+)*\.?$")


def normalize_phone(value: str) -> str:
    """Strip spaces, dashes and parentheses from a mobile number."""
    return re.sub(r"[\s\-()]", "", value or "")


def canonical_phone(value: str) -> str:
    """One stored form for Philippine mobiles: +639171234567 / 639171234567 / 0917 123 4567 -> 09171234567."""
    v = normalize_phone(value)
    if v.startswith("+63") and len(v) == 13:
        return "0" + v[3:]
    if v.startswith("63") and len(v) == 12:
        return "0" + v[2:]
    return v


def mask_target(value: str) -> str:
    """j***n@gmail.com / 09*******84 – shown on the OTP page without revealing the whole address."""
    if "@" in value:
        name, _, domain = value.partition("@")
        return f"{name[:1]}{'*' * max(len(name) - 2, 1)}{name[-1:] if len(name) > 1 else ''}@{domain}"
    return f"{value[:2]}{'*' * max(len(value) - 4, 1)}{value[-2:]}"
