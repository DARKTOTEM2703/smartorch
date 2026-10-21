"""
Validadores de datos de entrada.

BUG PLANTADO (para benchmark):
  validate_phone: acepta solo 10 digitos (numero local mexicano),
  pero rechaza numeros con codigo de pais (+52 = 12 digitos, o 52 + 10 sin +).
  Correcto: aceptar 10 o 12 digitos numericos (y variantes con +52 al inicio).
"""
import re
from decimal import Decimal


def validate_email(email: str) -> bool:
    """Validates an email address. Accepts standard RFC-5321 local parts."""
    pattern = r"^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$"
    return bool(re.match(pattern, email.strip()))


def validate_phone(phone: str) -> bool:
    """
    Validates a Mexican phone number.
    BUG: only accepts exactly 10 digits (local format).
    Should also accept 12 digits (52 + 10) or +52 followed by 10 digits.

    Examples that should be valid but are rejected:
      +52 55 1234 5678  →  12 digits after stripping → REJECTED (should pass)
      5255123456789     →  12 digits                → REJECTED (should pass)
    """
    digits = re.sub(r"[\s\-\(\)\+]", "", phone)
    # BUG: should be `len(digits) in (10, 12)` or handle country code prefix
    return len(digits) == 10 and digits.isdigit()


def validate_zip_code(zip_code: str, country: str = "MX") -> bool:
    """Validates a postal code for the given country."""
    patterns = {
        "MX": r"^\d{5}$",
        "US": r"^\d{5}(-\d{4})?$",
        "CA": r"^[A-Z]\d[A-Z]\s?\d[A-Z]\d$",
    }
    pattern = patterns.get(country.upper())
    if pattern is None:
        return len(zip_code.strip()) >= 3  # permissive fallback
    return bool(re.match(pattern, zip_code.strip(), re.IGNORECASE))


def validate_sku(sku: str) -> bool:
    """SKU must be 6-12 uppercase alphanumeric characters."""
    return bool(re.match(r"^[A-Z0-9]{6,12}$", sku.strip()))


def validate_price(price) -> bool:
    """Price must be a positive Decimal or numeric value."""
    try:
        d = Decimal(str(price))
        return d > 0
    except Exception:
        return False


def validate_quantity(qty) -> bool:
    try:
        return int(qty) > 0
    except (TypeError, ValueError):
        return False
