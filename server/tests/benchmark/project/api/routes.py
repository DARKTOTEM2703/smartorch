"""
FastAPI routes para la app de e-commerce.

FEATURE INCOMPLETA (para benchmark):
  GET /products/search — retorna 501 Not Implemented.
  Debe buscar en InventoryService.search_products() y filtrar por precio.
"""
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, HTTPException, Depends

from .schemas import (
    ProductCreate, ProductResponse, CartItemRequest,
    ApplyCouponRequest, CreateOrderRequest, RefundRequest,
    SearchRequest, OrderStatusEnum,
)
from ..services import CartService, InventoryService, OrderService, PricingService
from ..models import Product, Category, User, OrderStatus
from ..services.cart import Coupon

router = APIRouter(prefix="/api/v1")

# In a real app these would be injected; here we use module-level singletons for simplicity
_inventory = InventoryService()
_order_service = OrderService(_inventory)
_carts: dict[str, CartService] = {}
_coupons: dict[str, Coupon] = {
    "SAVE10": Coupon("SAVE10", Decimal("10"), min_purchase=Decimal("200")),
    "SAVE20": Coupon("SAVE20", Decimal("20"), min_purchase=Decimal("500")),
    "WELCOME": Coupon("WELCOME", Decimal("5")),
}
_users: dict[str, User] = {}


def get_cart(user_id: str) -> CartService:
    if user_id not in _carts:
        _carts[user_id] = CartService(user_id)
    return _carts[user_id]


# ── Products ──────────────────────────────────────────────────────────────────

@router.post("/products", response_model=ProductResponse, status_code=201)
def create_product(data: ProductCreate):
    product = Product(
        name=data.name,
        price=data.price,
        category=Category(data.category.value),
        description=data.description,
        weight_kg=data.weight_kg,
        tags=data.tags,
    )
    _inventory.add_product(product, data.initial_stock)
    return ProductResponse(
        id=product.id, name=product.name, price=product.price,
        category=product.category.value, description=product.description,
        sku=product.sku, weight_kg=product.weight_kg, tags=product.tags,
    )


@router.get("/products/{product_id}", response_model=ProductResponse)
def get_product(product_id: str):
    product = _inventory.get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return ProductResponse(
        id=product.id, name=product.name, price=product.price,
        category=product.category.value, description=product.description,
        sku=product.sku, weight_kg=product.weight_kg, tags=product.tags,
    )


@router.get("/products/search")
def search_products(q: str, category: Optional[str] = None,
                    min_price: Optional[Decimal] = None,
                    max_price: Optional[Decimal] = None,
                    limit: int = 20):
    """
    Search products by name, description or tags.
    FEATURE NOT IMPLEMENTED — returns 501.

    Should call _inventory.search_products(q, category) and filter by price range.
    """
    raise HTTPException(status_code=501, detail="Search not implemented yet")


# ── Cart ──────────────────────────────────────────────────────────────────────

@router.post("/cart/{user_id}/items", status_code=204)
def add_to_cart(user_id: str, data: CartItemRequest):
    product = _inventory.get_product(data.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    inv = _inventory.get_stock(data.product_id)
    if not inv or inv.available < data.quantity:
        raise HTTPException(status_code=409, detail="Insufficient stock")
    cart = get_cart(user_id)
    cart.add_item(data.product_id, product.name, product.price, data.quantity,
                  product.category.value)


@router.delete("/cart/{user_id}/items/{product_id}", status_code=204)
def remove_from_cart(user_id: str, product_id: str, quantity: int = 1):
    cart = get_cart(user_id)
    if not cart.remove_item(product_id, quantity):
        raise HTTPException(status_code=404, detail="Item not in cart")


@router.post("/cart/{user_id}/coupon", status_code=204)
def apply_coupon(user_id: str, data: ApplyCouponRequest):
    coupon = _coupons.get(data.code.upper())
    if not coupon:
        raise HTTPException(status_code=404, detail="Coupon not found")
    cart = get_cart(user_id)
    if not cart.apply_coupon(coupon):
        raise HTTPException(status_code=400, detail="Coupon not applicable")


@router.get("/cart/{user_id}")
def get_cart_summary(user_id: str):
    return get_cart(user_id).summary()


# ── Orders ────────────────────────────────────────────────────────────────────

@router.post("/orders", status_code=201)
def create_order(data: CreateOrderRequest):
    user = _users.get(data.user_id)
    if not user:
        user = User(email=f"{data.user_id}@example.com", name=data.user_id, id=data.user_id)
        _users[data.user_id] = user

    coupon_discount = Decimal("0")
    if data.coupon_code:
        coupon = _coupons.get(data.coupon_code.upper())
        if coupon:
            subtotal = sum(
                Decimal(str(i.quantity)) * _inventory.get_product(i.product_id).price
                for i in data.items
                if _inventory.get_product(i.product_id)
            )
            if coupon.is_valid(subtotal):
                coupon_discount = (subtotal * coupon.discount_pct / 100).quantize(Decimal("0.01"))

    items = [{"product_id": i.product_id, "quantity": i.quantity,
              "unit_price": _inventory.get_product(i.product_id).price,
              "discount_pct": i.discount_pct} for i in data.items]
    try:
        order = _order_service.create_order(
            user, items, data.shipping_address_id, data.payment_method_id,
            coupon_discount, data.notes,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"order_id": order.id, "total": str(order.total), "status": order.status.value}


@router.get("/orders/{order_id}")
def get_order(order_id: str):
    order = _order_service.get_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return {
        "id": order.id, "user_id": order.user_id, "status": order.status.value,
        "total": str(order.total), "item_count": order.item_count,
        "items": [i.to_dict() for i in order.items],
    }


@router.post("/orders/{order_id}/refund")
def refund_order(order_id: str, data: RefundRequest):
    order = _order_service.get_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if not order.can_be_refunded():
        raise HTTPException(status_code=400, detail=f"Order in status '{order.status.value}' cannot be refunded")
    items = [{"product_id": i.product_id, "quantity": i.quantity} for i in data.items] if data.items else None
    try:
        _order_service.process_refund(order_id, items)
    except NotImplementedError as e:
        raise HTTPException(status_code=501, detail=str(e))
    return {"status": "refunded", "order_id": order_id}
