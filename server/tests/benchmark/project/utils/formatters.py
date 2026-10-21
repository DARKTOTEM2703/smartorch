"""
Formatters para precios, porcentajes y referencias de ordenes.

REFACTOR PENDIENTE (para benchmark):
  format_price y format_price_with_symbol son casi identicos — duplicacion de logica.
  format_order_id y format_invoice_id tienen la misma estructura con prefijo distinto.
  Debe extraerse una funcion _format_amount(amount, currency, symbol, decimal_places)
  y _format_reference(value, prefix, length) para eliminar la repeticion.
"""
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional


def format_price(amount: Decimal, currency: str = "MXN",
                 decimal_places: int = 2) -> str:
    """Format a price as '$1,234.56 MXN'."""
    quantized = amount.quantize(Decimal(10) ** -decimal_places, rounding=ROUND_HALF_UP)
    formatted = f"{quantized:,.{decimal_places}f}"
    return f"${formatted} {currency}"


def format_price_with_symbol(amount: Decimal, currency: str = "MXN",
                              decimal_places: int = 2) -> str:
    """Format a price as 'MXN $1,234.56' (symbol before number)."""
    # DUPLICATE: same rounding/formatting logic as format_price, different order
    quantized = amount.quantize(Decimal(10) ** -decimal_places, rounding=ROUND_HALF_UP)
    formatted = f"{quantized:,.{decimal_places}f}"
    return f"{currency} ${formatted}"


def format_price_range(min_price: Decimal, max_price: Decimal,
                        currency: str = "MXN") -> str:
    """Format a price range as '$100.00 – $500.00 MXN'."""
    # DUPLICATE: yet again same rounding logic
    mn = min_price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    mx = max_price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"${mn:,.2f} – ${mx:,.2f} {currency}"


def format_percentage(value: Decimal, decimal_places: int = 1) -> str:
    """Format '15.0%'."""
    quantized = value.quantize(Decimal(10) ** -decimal_places, rounding=ROUND_HALF_UP)
    return f"{quantized}%"


def format_order_id(order_id: str, length: int = 8) -> str:
    """Short display ID for an order: 'ORD-A1B2C3D4'."""
    # DUPLICATE structure as format_invoice_id below
    short = order_id.replace("-", "").upper()[:length]
    return f"ORD-{short}"


def format_invoice_id(order_id: str, length: int = 8) -> str:
    """Short display ID for an invoice: 'INV-A1B2C3D4'."""
    # DUPLICATE: identical logic, different prefix
    short = order_id.replace("-", "").upper()[:length]
    return f"INV-{short}"


def format_loyalty_points(points: int) -> str:
    if points == 1:
        return "1 punto"
    return f"{points:,} puntos"
