"""
CartService — gestión del carrito de compras.

BUGS PLANTADOS (para benchmark):
  1. remove_item: no elimina el item cuando quantity llega a 0 o negativo.
     Deja items con qty<=0 en el carrito, corrompiendo item_count y get_items().
  2. get_total: aplica el descuento del cupon sobre (subtotal + shipping),
     en lugar de aplicarlo solo sobre el subtotal antes de agregar el envio.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from ..config import config


@dataclass
class Coupon:
    code: str
    discount_pct: Decimal
    min_purchase: Decimal = Decimal("0")
    max_uses: int = 100
    uses: int = 0
    is_active: bool = True

    def is_valid(self, subtotal: Decimal) -> bool:
        return self.is_active and self.uses < self.max_uses and subtotal >= self.min_purchase


@dataclass
class CartItem:
    product_id: str
    product_name: str
    unit_price: Decimal
    quantity: int
    category: str = ""

    @property
    def subtotal(self) -> Decimal:
        return self.unit_price * self.quantity


class CartService:
    def __init__(self, user_id: str):
        self.user_id = user_id
        self._items: list[CartItem] = []
        self._coupon: Optional[Coupon] = None
        self._tax_rate: Decimal = config.tax_rate

    # ── Items ─────────────────────────────────────────────────────────────

    def add_item(self, product_id: str, product_name: str,
                 unit_price: Decimal, quantity: int = 1, category: str = "") -> None:
        if quantity <= 0:
            raise ValueError("Quantity must be positive")
        existing = self._find_item(product_id)
        if existing:
            existing.quantity += quantity
        else:
            if len(self._items) >= config.max_cart_items:
                raise ValueError(f"Cart cannot exceed {config.max_cart_items} items")
            self._items.append(CartItem(product_id, product_name, unit_price, quantity, category))

    def remove_item(self, product_id: str, quantity: int = 1) -> bool:
        """Remove `quantity` units of a product. Returns True if found."""
        item = self._find_item(product_id)
        if item is None:
            return False
        item.quantity -= quantity
        # BUG: missing cleanup — should remove item when quantity <= 0:
        # if item.quantity <= 0:
        #     self._items.remove(item)
        return True

    def update_quantity(self, product_id: str, quantity: int) -> bool:
        item = self._find_item(product_id)
        if item is None:
            return False
        if quantity <= 0:
            self._items.remove(item)
        else:
            item.quantity = quantity
        return True

    def clear(self) -> None:
        self._items.clear()
        self._coupon = None

    def get_items(self) -> list[CartItem]:
        return list(self._items)

    def _find_item(self, product_id: str) -> Optional[CartItem]:
        return next((i for i in self._items if i.product_id == product_id), None)

    # ── Coupon ────────────────────────────────────────────────────────────

    def apply_coupon(self, coupon: Coupon) -> bool:
        if not coupon.is_valid(self.get_subtotal()):
            return False
        self._coupon = coupon
        return True

    def remove_coupon(self) -> None:
        self._coupon = None

    # ── Totals ────────────────────────────────────────────────────────────

    def get_subtotal(self) -> Decimal:
        return sum(item.subtotal for item in self._items)

    def get_shipping(self) -> Decimal:
        subtotal = self.get_subtotal()
        if subtotal >= config.free_shipping_threshold:
            return Decimal("0")
        return config.shipping_cost

    def get_coupon_discount(self) -> Decimal:
        if self._coupon is None:
            return Decimal("0")
        # BUG: discount is applied on (subtotal + shipping) instead of subtotal only
        base = self.get_subtotal() + self.get_shipping()
        return (base * self._coupon.discount_pct / 100).quantize(Decimal("0.01"))

    def get_tax(self) -> Decimal:
        taxable = self.get_subtotal() - self.get_coupon_discount()
        return (taxable * self._tax_rate).quantize(Decimal("0.01"))

    def get_total(self) -> Decimal:
        return (
            self.get_subtotal()
            + self.get_shipping()
            - self.get_coupon_discount()
            + self.get_tax()
        )

    @property
    def item_count(self) -> int:
        return sum(item.quantity for item in self._items)

    def summary(self) -> dict:
        return {
            "user_id": self.user_id,
            "items": [
                {
                    "product_id": i.product_id,
                    "product_name": i.product_name,
                    "unit_price": str(i.unit_price),
                    "quantity": i.quantity,
                    "subtotal": str(i.subtotal),
                }
                for i in self._items
            ],
            "subtotal": str(self.get_subtotal()),
            "shipping": str(self.get_shipping()),
            "coupon_discount": str(self.get_coupon_discount()),
            "tax": str(self.get_tax()),
            "total": str(self.get_total()),
            "coupon": self._coupon.code if self._coupon else None,
        }
