from dataclasses import dataclass
from decimal import Decimal


@dataclass
class Config:
    currency: str = "MXN"
    tax_rate: Decimal = Decimal("0.16")
    max_cart_items: int = 50
    low_stock_threshold: int = 5
    free_shipping_threshold: Decimal = Decimal("999.00")
    shipping_cost: Decimal = Decimal("99.00")


config = Config()
