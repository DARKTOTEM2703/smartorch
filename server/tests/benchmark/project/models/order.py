from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Optional
from datetime import datetime
import uuid


class OrderStatus(Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


@dataclass
class OrderItem:
    product_id: str
    product_name: str
    quantity: int
    unit_price: Decimal
    discount_pct: Decimal = Decimal("0")

    @property
    def subtotal(self) -> Decimal:
        discounted = self.unit_price * (1 - self.discount_pct / 100)
        return discounted * self.quantity

    def to_dict(self) -> dict:
        return {
            "product_id": self.product_id,
            "product_name": self.product_name,
            "quantity": self.quantity,
            "unit_price": str(self.unit_price),
            "discount_pct": str(self.discount_pct),
            "subtotal": str(self.subtotal),
        }


@dataclass
class Order:
    user_id: str
    items: list = field(default_factory=list)
    status: OrderStatus = OrderStatus.PENDING
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    shipping_address_id: Optional[str] = None
    payment_method_id: Optional[str] = None
    notes: str = ""
    coupon_code: Optional[str] = None
    discount_amount: Decimal = Decimal("0")

    @property
    def subtotal(self) -> Decimal:
        return sum(item.subtotal for item in self.items)

    @property
    def total(self) -> Decimal:
        return self.subtotal - self.discount_amount

    @property
    def item_count(self) -> int:
        return sum(item.quantity for item in self.items)

    def can_be_cancelled(self) -> bool:
        return self.status in (OrderStatus.PENDING, OrderStatus.CONFIRMED)

    def can_be_refunded(self) -> bool:
        return self.status in (OrderStatus.DELIVERED,)
