"""
PricingService — calculo de precios, descuentos y promociones.

BUG PLANTADO (para benchmark):
  apply_percentage_discount: retorna el MONTO del descuento en lugar del precio descontado.
  Correcto:  price * (1 - pct/100)
  Bug:       price * pct / 100         <- esto es el ahorro, no el precio final
"""
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from ..models.product import Product, Category


class PricingService:

    BULK_THRESHOLDS = [
        (50, Decimal("15")),  # 50+ units → 15% off
        (20, Decimal("10")),  # 20+ units → 10% off
        (10, Decimal("5")),   # 10+ units → 5% off
    ]

    CATEGORY_TAX_RATES = {
        Category.FOOD: Decimal("0.0"),        # alimentos exentos
        Category.BOOKS: Decimal("0.0"),       # libros exentos
        Category.ELECTRONICS: Decimal("0.16"),
        Category.CLOTHING: Decimal("0.16"),
        Category.OTHER: Decimal("0.16"),
    }

    @staticmethod
    def apply_percentage_discount(price: Decimal, discount_pct: Decimal) -> Decimal:
        """Returns the price after applying a percentage discount.

        BUG: returns the discount amount (price * pct/100) instead of
             the discounted price (price * (1 - pct/100)).
        """
        # WRONG — should be: return price * (1 - discount_pct / 100)
        return (price * discount_pct / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @staticmethod
    def calculate_bulk_discount(quantity: int) -> Decimal:
        """Returns the discount percentage for a given quantity."""
        for threshold, pct in PricingService.BULK_THRESHOLDS:
            if quantity >= threshold:
                return pct
        return Decimal("0")

    @staticmethod
    def get_category_tax_rate(category: Category) -> Decimal:
        return PricingService.CATEGORY_TAX_RATES.get(category, Decimal("0.16"))

    @staticmethod
    def calculate_final_price(
        product: Product,
        quantity: int,
        extra_discount_pct: Decimal = Decimal("0"),
    ) -> Decimal:
        """
        Precio final por unidad considerando descuento por volumen y descuento extra.
        El descuento por volumen y el extra son aditivos (no compuestos).
        """
        bulk_pct = PricingService.calculate_bulk_discount(quantity)
        total_pct = min(bulk_pct + extra_discount_pct, Decimal("50"))  # tope 50%
        if total_pct > 0:
            return PricingService.apply_percentage_discount(product.price, total_pct)
        return product.price

    @staticmethod
    def calculate_loyalty_points(total: Decimal) -> int:
        """1 punto por cada 10 MXN gastados."""
        return int(total / 10)

    @staticmethod
    def format_price(amount: Decimal, currency: str = "MXN") -> str:
        return f"${amount:,.2f} {currency}"
