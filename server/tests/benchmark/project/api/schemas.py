from pydantic import BaseModel, Field, field_validator
from decimal import Decimal
from typing import Optional
from enum import Enum


class CategoryEnum(str, Enum):
    electronics = "electronics"
    clothing = "clothing"
    food = "food"
    books = "books"
    other = "other"


class ProductCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    price: Decimal = Field(..., gt=0)
    category: CategoryEnum
    description: str = ""
    weight_kg: float = Field(default=0.0, ge=0)
    tags: list[str] = Field(default_factory=list)
    initial_stock: int = Field(default=0, ge=0)


class ProductResponse(BaseModel):
    id: str
    name: str
    price: Decimal
    category: str
    description: str
    sku: str
    weight_kg: float
    tags: list[str]


class CartItemRequest(BaseModel):
    product_id: str
    quantity: int = Field(..., gt=0)


class ApplyCouponRequest(BaseModel):
    code: str


class OrderItemRequest(BaseModel):
    product_id: str
    quantity: int = Field(..., gt=0)
    discount_pct: Decimal = Field(default=Decimal("0"), ge=0, le=100)


class CreateOrderRequest(BaseModel):
    user_id: str
    items: list[OrderItemRequest]
    shipping_address_id: Optional[str] = None
    payment_method_id: Optional[str] = None
    coupon_code: Optional[str] = None
    notes: str = ""


class OrderStatusEnum(str, Enum):
    pending = "pending"
    confirmed = "confirmed"
    shipped = "shipped"
    delivered = "delivered"
    cancelled = "cancelled"
    refunded = "refunded"


class RefundRequest(BaseModel):
    items: Optional[list[OrderItemRequest]] = None  # None = full refund


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    category: Optional[CategoryEnum] = None
    min_price: Optional[Decimal] = None
    max_price: Optional[Decimal] = None
    limit: int = Field(default=20, ge=1, le=100)
