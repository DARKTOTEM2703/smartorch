from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Optional
import uuid


class Category(Enum):
    ELECTRONICS = "electronics"
    CLOTHING = "clothing"
    FOOD = "food"
    BOOKS = "books"
    OTHER = "other"


@dataclass
class Product:
    name: str
    price: Decimal
    category: Category
    sku: str = field(default_factory=lambda: str(uuid.uuid4())[:8].upper())
    description: str = ""
    weight_kg: float = 0.0
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    tags: list = field(default_factory=list)

    def __post_init__(self):
        if self.price < 0:
            raise ValueError(f"Price cannot be negative: {self.price}")
        if isinstance(self.price, (int, float)):
            self.price = Decimal(str(self.price))

    def matches_search(self, query: str) -> bool:
        q = query.lower()
        return (
            q in self.name.lower()
            or q in self.description.lower()
            or any(q in tag.lower() for tag in self.tags)
        )


@dataclass
class Inventory:
    product_id: str
    stock: int
    reserved: int = 0

    @property
    def available(self) -> int:
        return self.stock - self.reserved

    def is_low_stock(self, threshold: int = 5) -> bool:
        return self.available <= threshold
